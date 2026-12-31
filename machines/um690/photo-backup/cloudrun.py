"""A backup to the cloud: what goes up, what is deleted there, and the record of it.

The cloud holds every section, whoever's drives take it. The record
(cloud.tsv, a list like the server's list of checksums) says which contents of
which file are up there, because the cold class cannot be read to find out. It
grows line by line as files arrive, so a run that is cut off, and the first
one takes days, goes on where it stopped.
"""

from __future__ import annotations

import gzip
import logging
import os
import random
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Collection

import cloud
import mirror
import vault
from alert import send_alert
from cloud import CloudFailed
from manifest import BadName, Entry, Manifest, ManifestDamaged, sha256_file
from run import (CLOUD, FRESH, GUIDE, MANIFEST, Config, Notify, Report, RunFailed, _flock,
                 _prepare, _source_of, human_size, load_state, lock, notifier, plural, save_state,
                 some)
from vault import VaultFailed

log = logging.getLogger("photo-backup")

RECORD = "cloud.tsv"
RECORD_THERE = "manifest.tsv.gz"  # the record's copy in the cloud, readable without a thaw
WAITS = (60, 600, 1800)           # seconds before trying again what did not go up
TICK = 60                         # seconds between notes of how far the upload is
CHECK_DAYS = 30
# Once a year a few files of every section are thawed, brought back and compared.
SAMPLE_DAYS = 365
SAMPLE_FILES = 3           # of each section
SAMPLE_BYTES = 10**9       # of all together
THAW_DAYS = 2              # what the cheapest thaw takes
SAMPLE_PATIENCE_DAYS = 7   # after this, a sample that cannot be had is a failure
_sleep = time.sleep


@dataclass
class CloudReport:
    uploaded: list[str] = field(default_factory=list)
    uploaded_bytes: int = 0
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)   # edited or gone before their turn came
    problems: list[str] = field(default_factory=list)
    checked: bool = False
    files: int = 0
    bytes: int = 0
    message: str = ""


class _Record:
    """What is in the cloud: a list of checksums that is added to as files arrive."""

    def __init__(self, path: Path, entries: dict[str, Entry]):
        self.path, self.entries = path, entries
        self._file = None
        self.save()

    @classmethod
    def load(cls, cfg: Config) -> "_Record":
        path = cfg.state_dir / RECORD
        if not path.exists():
            kept = cloud.get(cfg.cloud, RECORD_THERE)
            if kept is None:
                return cls(path, {})
            log.info("the server has no record of what is in the cloud; taking the one kept there")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(gzip.decompress(kept))
            os.replace(tmp, path)
        data = path.read_bytes()
        whole = data.rfind(b"\n") + 1
        if whole < len(data):  # cut off while a line was being written
            os.truncate(path, whole)
        try:
            return cls(path, Manifest.load(path).entries)
        except ManifestDamaged as e:
            raise RunFailed(f"{e}. Move that file away and run again: the run then takes the "
                            "copy that is kept in the cloud") from None

    def add(self, key: str, entry: Entry) -> None:
        self.entries[key] = entry
        self._file.write(f"{key}\t{entry.size}\t{entry.mtime_ns}\t{entry.sha256}\n")
        self._file.flush()

    def forget(self, keys: Collection[str]) -> None:
        for key in keys:
            self.entries.pop(key, None)
        self.save()

    def save(self) -> None:
        """Write it anew. That makes a new file, so what is added next must go to that one."""
        self.close()
        Manifest(self.entries).save(self.path)
        self._file = open(self.path, "a", encoding="utf-8")

    def close(self) -> None:
        if self._file:
            self._file.close()


def _same(a: Entry | None, b: Entry) -> bool:
    return a is not None and (a.size, a.sha256) == (b.size, b.sha256)


@dataclass
class _Plan:
    name: str
    root: Path | None
    upload: list[str]    # relative to root
    remove: list[str]
    bytes: int


def _look(cfg: Config, report: CloudReport):
    """Bring the encrypted copies and the list of checksums up to date.

    Returns the list, the path of every file in it that is here now, the
    prepared sections and the names of those whose copy in the cloud stays as
    it is. The drives' runs share all this, so the lock is held meanwhile.
    """
    with lock(cfg):
        if not (cfg.state_dir / MANIFEST).exists() and (cfg.state_dir / RECORD).exists():
            raise RunFailed("the server has lost its list of checksums, so it cannot tell whether "
                            "its files are still good. Back up to a drive first: that run takes "
                            "the list kept on the drive")
        manifest = Manifest.load(cfg.state_dir / MANIFEST)
        found = Report()
        prepared = _prepare(cfg, CLOUD, cfg.sections, found)
        for v in cfg.vaults:
            section = cfg.vault_section(v)
            try:
                vault.update(v, section.source)
                prepared += _prepare(cfg, CLOUD, [section], found)
            except VaultFailed as e:
                report.problems.append(str(e))
        for p in prepared:
            manifest.update(p.section.name, p.section.source, p.section.excludes)
        manifest.save(cfg.state_dir / MANIFEST)
        sources = _source_of(prepared)
    here = {p.section.name for p in prepared}
    # The dumps the drives' runs make stay out: Immich's own nightly ones are here.
    stays = {s.name for s in cfg.all_sections} - here - {FRESH}
    return manifest, sources, prepared, stays


def _plan(manifest: Manifest, sources: dict[str, Path], prepared, stays: set[str],
          record: _Record) -> list[_Plan]:
    plans = []
    known = set(stays)
    for p in prepared:
        name = p.section.name
        known.add(name)
        prefix = name + "/"
        want = {k: manifest.entries[k] for k in manifest.section_keys(name) if k in sources}
        upload = sorted(k for k, e in want.items() if not _same(record.entries.get(k), e))
        remove = sorted(k for k in record.entries if k.startswith(prefix) and k not in want)
        plans.append(_Plan(name, p.section.source, [k[len(prefix):] for k in upload],
                           [k[len(prefix):] for k in remove], sum(want[k].size for k in upload)))
    orphans: dict[str, list[str]] = {}
    for key in record.entries:
        if not any(key.startswith(name + "/") for name in known):
            top, _, rel = key.partition("/")
            orphans.setdefault(top, []).append(rel)
    plans += [_Plan(top, None, [], sorted(rels), 0) for top, rels in orphans.items()]
    # The dumps and the small folders first: the first run takes days.
    return sorted(plans, key=lambda plan: (plan.bytes, plan.name))


def _guard(cfg: Config, plans: list[_Plan], prepared, record: _Record, force: Collection[str]) -> None:
    files = {p.section.name: p.files for p in prepared}
    over = []
    for plan in plans:
        old = [rel for rel in plan.upload if f"{plan.name}/{rel}" in record.entries]
        problem = mirror.guard(mirror.Changes([], old, plan.remove), files.get(plan.name, 0))
        if problem and plan.name not in force:
            over.append((plan.name, problem))
    if over:
        raise RunFailed(
            "; ".join(f"{name}: {problem}" for name, problem in over)
            + ". Nothing in the cloud was changed. Look at the server's folders first; if that "
            "is what you meant: sudo photo-backup cloud "
            + " ".join(f"--force {name}" for name, _ in over))


def _send(cfg: Config, plan: _Plan, manifest: Manifest, sources: dict[str, Path],
          record: _Record, report: CloudReport, tick) -> str | None:
    """Upload one section; None, or why some of it is not up."""
    prefix = plan.name + "/"

    def matches(rel: str) -> bool:
        return manifest.matches_source(prefix + rel, sources[prefix + rel])

    def up(rel: str) -> None:
        key = prefix + rel
        if key in sources and matches(rel):  # else what went up is not what has this checksum
            record.add(key, manifest.entries[key])
            report.uploaded.append(key)
            report.uploaded_bytes += manifest.entries[key].size
        tick()

    todo = plan.upload
    waits = list(WAITS)
    while todo:
        before = len(todo)
        why = "rclone did not say why"
        try:
            cloud.upload(cfg.cloud, plan.root, plan.name, todo, up)
        except CloudFailed as e:
            why = str(e)
        todo = [rel for rel in todo
                if not _same(record.entries.get(prefix + rel), manifest.entries[prefix + rel])]
        report.changed += [prefix + rel for rel in todo if not matches(rel)]
        todo = [rel for rel in todo if matches(rel)]
        if not todo:
            break
        if len(todo) < before:
            waits = list(WAITS)  # it is moving
        if not waits:
            return f"{plan.name}: {plural(len(todo), 'file')} did not go up: {why}"
        log.info("%s: %s did not go up (%s); trying again in %d s", plan.name,
                 plural(len(todo), "file"), why, waits[0])
        _sleep(waits.pop(0))
    return None


def _publish(cfg: Config, record: _Record) -> None:
    """The record and the guide go along, in the class that can be read at once."""
    record.save()
    with tempfile.NamedTemporaryFile(prefix="photo-backup-") as f:
        f.write(gzip.compress(record.path.read_bytes(), mtime=0))
        f.flush()
        cloud.put(cfg.cloud, Path(f.name), RECORD_THERE)
    if cfg.guide and cfg.guide.is_file():
        cloud.put_readable(cfg.cloud, cfg.guide, GUIDE)


def _check(cfg: Config, record: _Record) -> str | None:
    """Is every file of the record in the cloud, in its size? Those that are not go up again."""
    there = cloud.listing(cfg.cloud)
    bad = sorted(k for k, e in record.entries.items() if there.get(k) != e.size)
    if not bad:
        return None
    record.forget(bad)
    return (f"{plural(len(bad), 'file')} in the cloud "
            f"{'is' if len(bad) == 1 else 'are'} missing or of another size: {some(bad)}. "
            "The next run uploads them again")


def _pick(record: _Record, names: list[str]) -> list[str]:
    picked: list[str] = []
    room = SAMPLE_BYTES
    for name in names:
        keys = [k for k in record.entries if k.startswith(name + "/")]
        random.shuffle(keys)
        taken = 0
        for key in keys:
            if taken < SAMPLE_FILES and record.entries[key].size <= room:
                picked.append(key)
                room -= record.entries[key].size
                taken += 1
    return picked


def _sample(cfg: Config, record: _Record, names: list[str], now: datetime, state: dict) -> str | None:
    """Take the yearly sample one step further: ask for it, or compare it. What is wrong, or None.

    STATE says where it is: "sample" while one is under way, then "last_sample".
    """
    def days_since(when: str) -> float:
        return (now - datetime.fromisoformat(when)) / timedelta(days=1)

    asked = state.get("sample")
    if not asked:
        last = state.get("last_sample")
        if last and days_since(last) < SAMPLE_DAYS:
            return None
        keys = _pick(record, names)
        if not keys:
            return None
        if cfg.cloud.storage_class:
            try:
                cloud.thaw(cfg.cloud, keys)
            except CloudFailed as e:
                return f"no sample could be asked for: {e}"
        log.info("asked for %s to be thawed, to compare", plural(len(keys), "file"))
        state["sample"] = {"asked": now.isoformat(),
                           "files": {k: record.entries[k].sha256 for k in keys}}
        return None
    if cfg.cloud.storage_class and days_since(asked["asked"]) < THAW_DAYS:
        return None
    # Those that were edited or deleted since are other files by now.
    keys = [k for k, sha in asked["files"].items()
            if k in record.entries and record.entries[k].sha256 == sha]
    bad = []
    if keys:
        with tempfile.TemporaryDirectory(prefix="sample-", dir=cfg.state_dir) as folder:
            try:
                cloud.fetch(cfg.cloud, keys, Path(folder))
            except CloudFailed as e:
                if days_since(asked["asked"]) < SAMPLE_PATIENCE_DAYS:
                    log.info("the sample is not to be had yet: %s", e)
                    return None
                del state["sample"]
                return f"a sample of {plural(len(keys), 'file')} could not be brought back: {e}"
            for key in keys:
                path = Path(folder) / key
                if not path.is_file() or sha256_file(path) != asked["files"][key]:
                    bad.append(key)
    del state["sample"]
    if bad:
        return (f"{len(bad)} of {plural(len(keys), 'sampled file')} did not come back from the "
                f"cloud or came back different: {some(bad)}")
    if keys:
        log.info("%s brought back from the cloud, all intact", plural(len(keys), "file"))
        state["last_sample"] = now.isoformat()
    return None


def _run(cfg: Config, force: Collection[str], now: datetime, state: dict) -> CloudReport:
    report = CloudReport()
    manifest, sources, prepared, stays = _look(cfg, report)
    record = _Record.load(cfg)
    try:
        plans = _plan(manifest, sources, prepared, stays, record)
        names = [s.name for s in cfg.all_sections]
        for name in force:
            if name not in names and name not in [plan.name for plan in plans]:
                raise RunFailed(f"--force {name}: there is no such section; "
                                f"there are: {', '.join(names)}")
        _guard(cfg, plans, prepared, record, force)

        total = sum(e.size for k, e in manifest.entries.items() if k in sources)
        left = sum(plan.bytes for plan in plans)
        noted = [float("-inf")]

        def tick() -> None:
            if time.monotonic() - noted[0] >= TICK:
                noted[0] = time.monotonic()
                save_state(cfg, CLOUD, dict(state, progress={
                    "when": datetime.now().isoformat(timespec="seconds"), "total": total,
                    "done": total - left + report.uploaded_bytes}))

        for plan in plans:
            if plan.upload:
                log.info("%s: %s to upload, %s", plan.name, plural(len(plan.upload), "file"),
                         human_size(plan.bytes))
                tick()
                problem = _send(cfg, plan, manifest, sources, record, report, tick)
                if problem:
                    report.problems.append(problem)
            if plan.remove:
                log.info("%s: %s to delete", plan.name, plural(len(plan.remove), "file"))
                cloud.delete(cfg.cloud, plan.name, plan.remove)
                gone = [f"{plan.name}/{rel}" for rel in plan.remove]
                record.forget(gone)
                report.removed += gone
        last = state.get("last_check")
        if not last or now - datetime.fromisoformat(last) >= timedelta(days=CHECK_DAYS):
            problem = _check(cfg, record)
            report.checked = problem is None
            if problem:
                report.problems.append(problem)
        problem = _sample(cfg, record, names, now, state)
        if problem:
            report.problems.append(problem)
        if report.uploaded or report.removed or report.checked:
            _publish(cfg, record)
        report.files = len(record.entries)
        report.bytes = sum(e.size for e in record.entries.values())
    finally:
        record.close()
    report.message = (f"{plural(len(report.uploaded), 'file')} uploaded, "
                      f"{human_size(report.uploaded_bytes)}"
                      + (f"; {len(report.removed):,} deleted" if report.removed else "")
                      + (f"; {len(report.changed):,} changed before their turn and go up next time"
                         if report.changed else "")
                      + f". In the cloud: {plural(report.files, 'file')}, {human_size(report.bytes)}.")
    return report


def cloud_run(cfg: Config, *, force: Collection[str] = (), now: datetime | None = None,
              notify: Notify | None = None) -> CloudReport:
    """Back up to the cloud. FORCE names the sections that may change by more than the guard allows."""
    notify = notify or notifier(cfg)
    with _flock(cfg.mount_root / f"{CLOUD}.lock", "the other upload"):
        now = now or datetime.now()
        state = load_state(cfg, CLOUD)
        state.pop("progress", None)
        state.setdefault("last_success", None)
        state.setdefault("first_attempt", now.isoformat())
        state["last_attempt"] = now.isoformat()

        def ended(result: str, reason: str, report: CloudReport | None = None) -> RunFailed:
            new = dict(state, result=result, message=reason)
            if report and report.checked:
                new["last_check"] = now.isoformat()
            try:
                save_state(cfg, CLOUD, new)
            except OSError as e:
                log.error("could not record the failure: %s", e)
                if result == "failed":
                    send_alert(cfg.alert, "Cloud: backup FAILED")  # the reminder will not know
            if result == "failed":
                notify("Cloud: backup FAILED", reason, True)
            return RunFailed(reason)

        try:
            report = _run(cfg, force, now, state)
        except (RunFailed, CloudFailed, BadName, ManifestDamaged, OSError) as e:
            raise ended("failed", str(e)) from e
        except (SystemExit, KeyboardInterrupt) as e:  # a reboot: the next run goes on from here
            raise ended("stopped", "the run was stopped; the next one goes on from there") from e
        except BaseException as e:
            raise ended("failed", f"the run was stopped ({type(e).__name__})") from e
        if report.problems:
            raise ended("failed", "; ".join(report.problems) + ". The rest is up.", report)

        first = not state["last_success"]
        new = dict(state, last_success=now.isoformat(), result="ok", message=report.message,
                   files=report.files, bytes=report.bytes)
        if report.checked:
            new["last_check"] = now.isoformat()
        save_state(cfg, CLOUD, new)
        log.info("%s", report.message)
        if first:
            notify("Cloud: first backup done", report.message, False)
        return report
