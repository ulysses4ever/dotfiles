"""One backup run onto one drive, and what the server remembers about it."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import pwd
import shutil
import subprocess
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Collection, Iterator, Mapping, Sequence

import manifest as manifest_module
import vault
from alert import AlertConfig, send_alert
from cloud import CloudConfig
from dbdump import DbConfig, DumpFailed, make_dump
from drive import Drive, DriveError, DriveInUse
from manifest import BadName, Manifest, ManifestDamaged, dangling_links, walk
from mirror import (RUN_NAME, Changes, RsyncFailed, empty_out, guard, prune_history,
                    run_rsync)
from restoretest import RestoreConfig
from vault import Vault, VaultFailed

log = logging.getLogger("photo-backup")

BACKUP_DIR = "um690-backup"
INITIALIZED = ".initialized"
IN_PROGRESS = ".run-in-progress"
HISTORY = ".history"
SUMS = "SHA256SUMS"
MANIFEST = "manifest.tsv"
LAST_BACKUP = "last-backup.txt"
ADOPTED = "adopted.tsv"
GUIDE = "HOW-TO-RESTORE.md"
FRESH = "immich/db/fresh"
CLOUD = "cloud"  # stands where a drive's name does, in the state and in the locks
RESERVED = (SUMS, MANIFEST, LAST_BACKUP, ADOPTED, GUIDE)

FULL_REREAD_DAYS = 90
REMINDER_DAYS = 90
CLOUD_REMINDER_DAYS = 7  # it needs no hands, so a week without it means something is wrong
SPACE_MARGIN = 1 << 30
MTIME_SLACK_NS = 1_000  # NTFS keeps times to 100 ns
STALE_LIMIT = 100       # more copies than this with other dates: something is wrong, stop
DAMAGED_LIMIT = 20      # more bad copies than this at once: suspect the hardware, replace nothing

Notify = Callable[[str, str, bool], None]


class RunSkipped(Exception):
    """The drive is in use; nothing was written to it."""


class RunFailed(Exception):
    pass


@dataclass(frozen=True)
class Section:
    name: str                        # where it goes under um690-backup/
    source: Path
    excludes: tuple[str, ...] = ()   # names at the top of source
    require: tuple[str, ...] = ()    # relative paths that must exist in source
    optional: bool = False           # a missing source is skipped and its copy kept
    drives: tuple[str, ...] | None = None  # the drives that take it; None: every drive
    # Names at the top of source that only the drives listed for them take. A
    # name that is not here goes to every drive that takes the section.
    only_on: Mapping[str, tuple[str, ...]] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class Config:
    sections: tuple[Section, ...]
    drives: dict[str, str]           # name -> file system UUID
    state_dir: Path
    mount_root: Path
    db: DbConfig | None
    notify_user: str | None
    space_margin: int = SPACE_MARGIN  # bytes that must stay free on the drive
    restore: RestoreConfig | None = None  # how to try a database dump out
    guide: Path | None = None        # how to restore, for whoever holds the drive: copied onto it
    vaults: tuple[Vault, ...] = ()   # folders that go onto the drives encrypted
    alert: AlertConfig | None = None  # failures also become an issue there, and so an email
    cloud: CloudConfig | None = None  # takes every section, whoever's drives take it

    def __post_init__(self):
        if CLOUD in self.drives:
            raise ValueError(f"a drive may not be called {CLOUD!r}")
        names = ([s.name for s in self.sections] + ([FRESH] if self.db else [])
                 + [v.name for v in self.vaults])
        for name in names:
            parts = name.split("/")
            if not name or any(p in ("", ".", "..") or p.startswith(".") for p in parts) \
                    or parts[0] in RESERVED:
                raise ValueError(f"bad section name: {name!r}")
        for i, a in enumerate(names):
            if any(i != j and (b + "/").startswith(a + "/") for j, b in enumerate(names)):
                raise ValueError(f"section {a!r} overlaps another section")
        asked = [(item.name, item.drives) for item in self.sections + self.vaults
                 if item.drives is not None]
        for s in self.sections:
            for part, drives in s.only_on.items():
                if part in ("", ".", "..") or "/" in part:
                    raise ValueError(f"section {s.name!r}: {part!r} is not a name at the top "
                                     "of its folder")
                asked.append((f"{s.name}/{part}", drives))
        for name, drives in asked:
            if not drives:
                raise ValueError(f"{name!r} would go to no drive")
            for drive in drives:
                if drive not in self.drives:
                    raise ValueError(f"{name!r} names the drive {drive!r}; there are: "
                                     f"{', '.join(self.drives)}")

    @property
    def fresh_section(self) -> Section:
        """Where the dumps made by the runs are kept on the server."""
        return Section(FRESH, self.state_dir / "fresh", optional=True)

    def vault_section(self, v: Vault) -> Section:
        """The encrypted copy on the server, which is what the drives get."""
        return Section(v.name, self.state_dir / "encrypted" / v.name,
                       excludes=(vault.LOCKS,), optional=True, drives=v.drives)

    @property
    def all_sections(self) -> tuple[Section, ...]:
        return (self.sections + ((self.fresh_section,) if self.db else ())
                + tuple(self.vault_section(v) for v in self.vaults))

    def takes(self, drive: str, item: Section | Vault) -> bool:
        return item.drives is None or drive in item.drives

    def sections_for(self, drive: str) -> tuple[Section, ...]:
        """The folders DRIVE takes (a run adds the dumps and the encrypted copies)."""
        return tuple(s for s in self.sections if self.takes(drive, s))

    def vaults_for(self, drive: str) -> tuple[Vault, ...]:
        return tuple(v for v in self.vaults if self.takes(drive, v))

    def skipped(self, drive: str, s: Section) -> tuple[str, ...]:
        """The names at the top of S's folder that DRIVE leaves to other drives."""
        if drive == CLOUD:
            return ()
        return tuple(sorted(part for part, drives in s.only_on.items() if drive not in drives))

    @classmethod
    def from_json(cls, path: Path) -> "Config":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        known = {"name", "source", "excludes", "require", "optional", "drives", "only_on"}

        def drives(item: dict) -> tuple[str, ...] | None:
            return tuple(item["drives"]) if item.get("drives") is not None else None
        sections = []
        for s in raw["sections"]:
            if set(s) - known:
                raise ValueError(f"section {s.get('name')!r} has unknown settings: "
                                 f"{', '.join(sorted(set(s) - known))}")
            sections.append(Section(
                name=s["name"], source=Path(s["source"]),
                excludes=tuple(s.get("excludes", ())),
                require=tuple(s.get("require", ())), optional=s.get("optional", False),
                drives=drives(s),
                only_on={part: tuple(d) for part, d in (s.get("only_on") or {}).items()}))
        db = raw.get("db")
        rt = raw.get("restore_test")
        up = raw.get("cloud")
        return cls(
            sections=tuple(sections),
            drives=dict(raw["drives"]),
            state_dir=Path(raw["state_dir"]),
            mount_root=Path(raw["mount_root"]),
            db=db and DbConfig(
                dump_command=tuple(db["dump_command"]),
                version_command=tuple(db["version_command"]) if db.get("version_command") else None,
                immich_version_url=db.get("immich_version_url"),
                nightly_dir=Path(db["nightly_dir"]) if db.get("nightly_dir") else None,
                keep=db.get("keep", 3),
            ),
            notify_user=raw.get("notify_user"),
            space_margin=raw.get("space_margin", SPACE_MARGIN),
            guide=Path(raw["guide"]) if raw.get("guide") else None,
            vaults=tuple(Vault(
                name=v["name"], source=Path(v["source"]), password_file=Path(v["password_file"]),
                excludes=tuple(v.get("excludes", ())), require=tuple(v.get("require", ())),
                keep_days=v.get("keep_days", 90), drives=drives(v))
                for v in raw.get("encrypted", ())),
            alert=AlertConfig(raw["alert_repo"], raw.get("notify_user"))
            if raw.get("alert_repo") else None,
            cloud=up and CloudConfig(
                bucket=up["bucket"], password_file=Path(up["password_file"]),
                env=dict(up.get("env", {})), storage_class=up.get("storage_class"),
                bandwidth=up.get("bandwidth")),
            restore=rt and RestoreConfig(
                as_user=rt.get("as_user"), role=rt["role"], live_db=rt.get("live_db"),
                tables=tuple(rt["tables"]), preload=rt.get("preload", ""),
                tolerate=tuple(rt.get("tolerate", ())),
                max_age_days=rt.get("max_age_days", 3),
                work_root=Path(rt.get("work_root", "/var/tmp"))),
        )


@dataclass
class Report:
    copied: list[str] = field(default_factory=list)
    copied_bytes: int = 0
    history_files: int = 0
    skipped_links: list[str] = field(default_factory=list)
    changed_during_run: list[str] = field(default_factory=list)
    repaired: list[str] = field(default_factory=list)
    full_reread: bool = False
    message: str = ""
    # Not in the plan's interface: what else the callers need to know.
    cut_off: bool = False
    total_files: int = 0
    total_bytes: int = 0
    free_bytes: int | None = None
    problems: list[str] = field(default_factory=list)
    server_changed: list[str] = field(default_factory=list)  # read these again next time
    smart: dict | None = None    # the drive's own error counters, for the next run to compare


# ---------------------------------------------------------------- words

def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def human_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "kB", "MB", "GB"):
        if value < 1000:
            return f"{value:.0f} {unit}" if unit in ("B", "kB") else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.2f} TB"


def some(names: list[str], limit: int = 5) -> str:
    shown = ", ".join(names[:limit])
    return shown + (f" and {len(names) - limit:,} more" if len(names) > limit else "")


def title(name: str) -> str:
    return name.replace("-", " ").capitalize()


# ---------------------------------------------------------------- state

def state_path(cfg: Config, name: str) -> Path:
    return cfg.state_dir / f"{name}.json"


def load_state(cfg: Config, name: str) -> dict:
    try:
        return json.loads(state_path(cfg, name).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def write_public(path: Path, text: str) -> None:
    """Write a file anyone on the server may read (status needs no root)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def save_state(cfg: Config, name: str, state: dict) -> None:
    write_public(state_path(cfg, name), json.dumps(state, indent=1) + "\n")


def stale_drives(cfg: Config, now: datetime) -> dict[str, int | None]:
    """Drives with no successful run in REMINDER_DAYS: name -> days, None for never."""
    stale: dict[str, int | None] = {}
    for name in cfg.drives:
        last = load_state(cfg, name).get("last_success")
        if not last:
            stale[name] = None
            continue
        days = (now - datetime.fromisoformat(last)).days
        if days > REMINDER_DAYS:
            stale[name] = days
    return stale


class Held:
    """A lock that is held, and can be let go of for a while."""

    def __init__(self, file, waiting_for: str):
        self._file, self._waiting_for = file, waiting_for

    def take(self) -> None:
        try:
            fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log.info("waiting for %s to finish", self._waiting_for)
            fcntl.flock(self._file, fcntl.LOCK_EX)

    @contextmanager
    def let_go(self) -> Iterator[None]:
        """Others may take the lock meanwhile. It is taken again only when the
        body ends well: a run that is being stopped must not wait for it."""
        fcntl.flock(self._file, fcntl.LOCK_UN)
        yield
        self.take()


@contextmanager
def _flock(path: Path, waiting_for: str) -> Iterator[Held]:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(path, "w") as f:
        held = Held(f, waiting_for)
        held.take()
        yield held


def lock(cfg: Config):
    """One at a time: the drives share the server's list of checksums, its
    database dumps and the encrypted copies. A run lets go of it while it
    reads its drive back, which takes hours and uses none of these."""
    return _flock(cfg.mount_root / "lock", "another run")


def drive_lock(cfg: Config, name: str):
    """One at a time on a drive, for as long as it is mounted: whoever comes
    second would take the mount for one left behind and remove it. Taken
    before `lock`, never after it."""
    return _flock(cfg.mount_root / f"{name}.lock", f"the other work on the {name} drive")


# ---------------------------------------------------------------- notices

def desktop_notifier(user: str | None) -> Notify:
    """Show a notice on USER's desktop; no session there is not an error."""

    def send(heading: str, body: str, critical: bool) -> None:
        log.info("notice: %s: %s", heading, body.replace("\n", " "))
        if not user:
            return
        try:
            uid = pwd.getpwnam(user).pw_uid
        except KeyError:
            return
        bus = f"/run/user/{uid}/bus"
        if not os.path.exists(bus):
            return
        cmd = ["env", f"DBUS_SESSION_BUS_ADDRESS=unix:path={bus}",
               "notify-send", "-t", "0", "-a", "photo-backup"]
        if critical:
            cmd += ["-u", "critical"]
        if os.geteuid() == 0:
            cmd = ["runuser", "-u", user, "--"] + cmd
        try:
            subprocess.run(cmd + [heading, body], timeout=30, capture_output=True)
        except (OSError, subprocess.TimeoutExpired):
            pass

    return send


def notifier(cfg: Config) -> Notify:
    """The desktop hears everything at once. No email goes out from here: many a
    failure is mended within the hour, so `photo-backup reminder` sends out, once
    a day, those that still stand."""
    return desktop_notifier(cfg.notify_user)


# ---------------------------------------------------------------- a run

@dataclass
class _Prepared:
    section: Section
    files: int
    excludes: tuple[str, ...]   # for rsync: the section's, plus links that point nowhere
    skip: tuple[str, ...] = ()  # names at the top that this drive leaves to other drives

    @property
    def left_out(self) -> tuple[str, ...]:
        return self.section.excludes + self.skip


def check_source(s: Section, skip: Sequence[str] = ()) -> tuple[int, list[str]] | None:
    """Is S's folder the real one? (its files, its links to nowhere), or None to skip it.

    SKIP: names at the top that the drive in question does not take.
    """
    if not s.source.is_dir():
        if s.optional:
            return None
        raise RunFailed(f"{s.name}: the folder {s.source} is missing")
    for needed in s.require:
        if not (s.source / needed).exists():
            raise RunFailed(f"{s.name}: {s.source / needed} is missing, so {s.source} "
                            "does not look like the real folder")
    left_out = s.excludes + tuple(skip)
    try:
        files = sum(1 for _ in walk(s.source, left_out))
        dangling = dangling_links(s.source, left_out)
    except BadName as e:
        raise RunFailed(f"{s.name}: {e}. Rename or remove it and run again") from None
    if files == 0 and not s.optional:
        raise RunFailed(f"{s.name}: the folder {s.source} is empty")
    return files, dangling


def _prepare(cfg: Config, drive: str, sections: Sequence[Section],
             report: Report) -> list[_Prepared]:
    """Look at every source before the drive is touched."""
    prepared = []
    for s in sections:
        skip = cfg.skipped(drive, s)
        found = check_source(s, skip)
        if found is None:
            log.info("%s: %s is not there, skipped", s.name, s.source)
            continue
        files, dangling = found
        report.skipped_links += [f"{s.name}/{rel}" for rel in dangling]
        prepared.append(_Prepared(s, files, s.excludes + tuple(dangling), skip))
    return prepared


def load_manifest(cfg: Config, base: Path) -> Manifest:
    """The server's list of checksums; if the server has lost it, the copy kept on the drive.

    Without that a rebuilt server would take its own files, rotted or not, for
    the truth and replace the drive's good copies.
    """
    server = cfg.state_dir / MANIFEST
    try:
        if not server.exists() and (base / MANIFEST).is_file():
            log.info("the server has no list of checksums; taking the one kept on the drive")
            return Manifest.load(base / MANIFEST)
        return Manifest.load(server)
    except ManifestDamaged as e:
        raise RunFailed(
            f"{e}. Move that file away and run again: the run then takes the copy kept on "
            "the drive, or reads every file anew if there is none") from None


@dataclass
class _Check:
    damaged: list[str] = field(default_factory=list)   # the server's size and date, other contents
    stale: list[str] = field(default_factory=list)     # another size or date than the server's file
    missing: list[str] = field(default_factory=list)   # on the server, not on the drive
    changed: list[str] = field(default_factory=list)   # the server's file changed after its checksum was taken
    orphaned: list[str] = field(default_factory=list)  # damaged, and the original is gone from the server
    present: set[str] = field(default_factory=set)     # has the server's size and date


def _check(manifest: Manifest, base: Path, sources: dict[str, Path],
           read: set[str] | None) -> _Check:
    """Compare every copy's size and date with the server's; read those in READ (None: all) in full.

    rsync takes a file for unchanged when its size and its date to the second
    are; the dates here are compared to the microsecond, so an edit rsync
    passed by still shows up, as stale.
    """
    out = _Check()
    to_read = []
    for key, entry in manifest.entries.items():
        source = sources.get(key)  # None: its section was skipped in this run
        try:
            st = (base / key).stat()
        except OSError:
            st = None
        if st is not None and st.st_size == entry.size \
                and abs(st.st_mtime_ns - entry.mtime_ns) <= MTIME_SLACK_NS:
            out.present.add(key)
            if read is None or key in read:
                to_read.append(key)
        elif source is None:
            pass  # this drive never had it, or has an older one; there is nothing to copy from
        elif not manifest.matches_source(key, source):
            out.changed.append(key)
        elif st is None:
            out.missing.append(key)  # it arrived on the server after the copy step passed
        else:
            out.stale.append(key)
    for key in manifest.verify_tree(base, to_read):
        source = sources.get(key)
        if source is None:
            out.orphaned.append(key)
        elif manifest.matches_source(key, source):
            out.damaged.append(key)
        else:
            out.changed.append(key)
    for found in (out.damaged, out.stale, out.missing, out.changed, out.orphaned):
        found.sort()
    return out


def _source_of(prepared: list[_Prepared]) -> dict[str, Path]:
    sources = {}
    for p in prepared:
        prefix = p.section.name + "/"
        for rel, path in walk(p.section.source, p.left_out):
            sources[prefix + rel] = path
    return sources


def _copy(p: _Prepared, base: Path, run_name: str, dry_run: bool) -> Changes:
    s = p.section
    return run_rsync(s.source, base / s.name, base / HISTORY / run_name / s.name,
                     p.excludes, dry_run, skip=p.skip)


def _clear(s: Section, base: Path, run_name: str, dry_run: bool) -> Changes:
    """What the drive holds of a section that is no longer its own goes to the history."""
    return empty_out(base / s.name, base / HISTORY / run_name / s.name, dry_run)


def _remount(drive: Drive, read_only: bool) -> None:
    drive.unmount()  # writes everything out, so what is read next comes from the disk
    try:
        drive.mount(read_only=read_only)
    except DriveInUse as e:  # not a skipped run any more: files were written
        raise RunFailed(f"{e}: it was opened before the backup was done") from e


def _run(cfg: Config, drive: Drive, force: Collection[str], now: datetime, state: dict,
         held: Held | None = None) -> Report:
    report = Report()
    run_name = now.strftime(RUN_NAME)
    base = drive.root / BACKUP_DIR
    names = [s.name for s in cfg.all_sections]
    unknown = [name for name in force if name not in names]
    if unknown:
        raise RunFailed(f"--force {unknown[0]}: there is no such section; "
                        f"there are: {', '.join(names)}")

    prepared = _prepare(cfg, drive.name, cfg.sections_for(drive.name), report)
    leaving = [s for s in cfg.all_sections if not cfg.takes(drive.name, s)]
    if not drive.present():
        raise RunFailed(f"the {drive.name} drive is not attached")

    # Is this a drive the job may write to? Find out without writing.
    drive.mount(read_only=True)
    ready = (base / INITIALIZED).is_file()
    manifest = load_manifest(cfg, base) if ready else None
    drive.unmount()
    if not ready:
        raise RunFailed(
            f"this drive has no {BACKUP_DIR}/{INITIALIZED}: the files already on it have not "
            f"been taken over yet (photo-backup adopt {drive.name}). Nothing was written to it")

    if cfg.db:
        try:
            dump = make_dump(cfg.db, cfg.fresh_section.source, now)
            log.info("database dumped to %s", dump.name)
            prepared += _prepare(cfg, drive.name, [cfg.fresh_section], report)
        except DumpFailed as e:
            # The drive keeps the dumps it has: the section is left out of this run.
            report.problems.append(f"the database dump failed ({e})")
    for v in cfg.vaults_for(drive.name):
        section = cfg.vault_section(v)
        try:
            vault.update(v, section.source)
            prepared += _prepare(cfg, drive.name, [section], report)
        except VaultFailed as e:  # likewise
            report.problems.append(str(e))

    drive.mount()
    report.cut_off = (base / IN_PROGRESS).exists()

    # What would change? Nothing is written until every section has passed.
    over = []
    need = 0
    for p in prepared:
        changes = _copy(p, base, run_name, dry_run=True)
        log.info("%s: %s to copy, %s to replace, %s to remove", p.section.name,
                 plural(len(changes.new), "file"), len(changes.overwritten), len(changes.deleted))
        problem = guard(changes, p.files)
        if problem and p.section.name not in force:
            gone = [rel.split("/", 1)[0] for rel in changes.deleted]
            parts = [part for part in p.skip if part in gone]
            if parts:
                problem += (f"; this drive no longer takes {some(parts)} "
                            f"({plural(sum(g in parts for g in gone), 'file')})")
            over.append((p.section.name, problem))
        for rel in changes.new + changes.overwritten:
            try:
                need += (p.section.source / rel).stat().st_size
            except OSError:
                pass
    for s in leaving:
        changes = _clear(s, base, run_name, dry_run=True)
        if changes.deleted:
            log.info("%s: no longer this drive's, %s to move to the history", s.name,
                     plural(len(changes.deleted), "file"))
        if guard(changes, 0) and s.name not in force:
            over.append((s.name, "this drive no longer takes it, and the "
                                 f"{plural(len(changes.deleted), 'file')} it holds of it would "
                                 "move to the history"))
    if over:
        raise RunFailed(
            "; ".join(f"{name}: {problem}" for name, problem in over)
            + ". Nothing on the drive was changed. Look at the server's folders first; if that "
            f"is what you meant: sudo photo-backup run {drive.name} "
            + " ".join(f"--force {name}" for name, _ in over))

    with open(base / IN_PROGRESS, "w") as mark:
        mark.write(run_name + "\n")
        mark.flush()
        os.fsync(mark.fileno())
    prune_history(base / HISTORY, now)
    free = drive.free_bytes()
    if need + cfg.space_margin > free:
        if not report.cut_off:
            (base / IN_PROGRESS).unlink()
        raise RunFailed(f"the drive has {human_size(free)} free and this run needs "
                        f"{human_size(need)}. Nothing was copied")

    copied: list[str] = []
    for p in prepared:
        changes = _copy(p, base, run_name, dry_run=False)
        copied += [f"{p.section.name}/{rel}" for rel in changes.new + changes.overwritten]
        report.history_files += len(changes.overwritten) + len(changes.deleted)
    for s in leaving:
        report.history_files += len(_clear(s, base, run_name, dry_run=False).deleted)

    for p in prepared:
        manifest.update(p.section.name, p.section.source, p.section.excludes)
    manifest.save(cfg.state_dir / MANIFEST)
    sources = _source_of(prepared)

    # Read back from the disk itself, not from memory.
    _remount(drive, read_only=True)
    last_full = state.get("last_full_verify")
    report.full_reread = (
        report.cut_off or not last_full
        or now - datetime.fromisoformat(last_full) > timedelta(days=FULL_REREAD_DAYS))
    log.info("reading back %s", "every file on the drive" if report.full_reread
             else plural(len(copied), "copied file"))
    again_too = set(state.get("reread", ()))  # left unsettled by an earlier run
    # The long part. Other drives' runs go on meanwhile: from here on this run
    # goes by the list of checksums as it has it in memory and does not save it
    # again, so what another run adds to the list on the server is kept.
    with held.let_go() if held else nullcontext():
        check = _check(manifest, base, sources,
                       None if report.full_reread else set(copied) | again_too)
    changed = set(check.changed) | {k for k in copied if k not in manifest.entries}

    # A copy that differs from its checksum: is it the copy, or did the
    # server's file change without its date changing?
    hashes = manifest_module._hash_all([sources[k] for k in check.damaged])
    damaged = []
    for key, sha in zip(check.damaged, hashes):
        if sha == manifest.entries[key].sha256:
            damaged.append(key)
        elif sha is None:
            changed.add(key)
        else:
            report.server_changed.append(key)
    just_copied = set(copied)
    broken_now = [k for k in damaged if k in just_copied]
    if broken_now:
        raise RunFailed(
            f"{plural(len(broken_now), 'file')} just copied to the drive "
            f"{'does' if len(broken_now) == 1 else 'do'} not read back the same: {some(broken_now)}. "
            "The drive, its cable or the USB port may be failing")
    if len(damaged) > max(DAMAGED_LIMIT, len(manifest.entries) // 1000):
        raise RunFailed(
            f"{len(damaged):,} copies on the drive do not read back as they were written "
            f"({some(damaged)}). Nothing was replaced: so many at once points at the drive, its "
            "cable, the USB port or the server's memory rather than at the files")
    if len(check.stale) > max(STALE_LIMIT, len(manifest.entries) // 100):
        raise RunFailed(
            f"{len(check.stale):,} copies on the drive have other dates or sizes than the files "
            f"on the server, and the copy step saw no change in them ({some(check.stale)}). "
            "Nothing was replaced; something is wrong with how the drive keeps dates")
    present = check.present

    _remount(drive, read_only=False)
    redo = damaged + check.stale + check.missing
    if redo:
        # Copies that went bad, versions the copy step passed by, files that
        # arrived meanwhile: put the old copy aside, copy again, read again.
        for key in damaged + check.stale:
            if not os.path.lexists(base / key):
                continue
            kind = "damaged" if key in damaged else "superseded"
            aside = base / HISTORY / run_name / kind / key
            aside.parent.mkdir(parents=True, exist_ok=True)
            os.replace(base / key, aside)
        for p in prepared:
            if any(k.startswith(p.section.name + "/") for k in redo):
                _copy(p, base, run_name, dry_run=False)
        _remount(drive, read_only=True)
        again = _check(manifest, base, sources, set(redo))
        still = [k for k in redo if k in again.damaged or k in again.stale or k in again.missing]
        if still:
            raise RunFailed(f"{plural(len(still), 'copy', 'copies')} could not be replaced: "
                            f"{some(still)}")
        changed |= set(again.changed)
        present = again.present
        report.repaired = damaged
        copied += check.stale + check.missing
        _remount(drive, read_only=False)
    if check.orphaned:
        report.problems.append(
            f"{plural(len(check.orphaned), 'copy', 'copies')} on the drive "
            f"{'is' if len(check.orphaned) == 1 else 'are'} damaged and the original is no "
            f"longer on the server: {some(check.orphaned)}")
    if report.server_changed:
        n = len(report.server_changed)
        report.problems.append(
            f"{plural(n, 'file')} on the server changed in contents while "
            f"{'its' if n == 1 else 'their'} date did not: {some(report.server_changed)}. "
            "Nothing was replaced on the drive. If you changed them yourself, run touch on "
            "them and back up again. If you did not, the server's copies are damaged and a "
            "drive that was backed up earlier holds the good ones")

    told, report.smart = drive.health(state.get("smart"))
    if told:
        report.problems.append("; ".join(told) + ": it may be wearing out, think of replacing it")

    listed = sorted(present - changed - set(report.server_changed))  # what this drive holds, as the server has it
    sums = cfg.state_dir / f"{drive.name}.{SUMS}"
    manifest.write_sums(sums, listed)
    shutil.copyfile(sums, base / SUMS)
    shutil.copyfile(cfg.state_dir / MANIFEST, base / MANIFEST)
    if cfg.guide and cfg.guide.is_file():
        shutil.copyfile(cfg.guide, base / GUIDE)
    report.changed_during_run = sorted(changed)
    report.copied = sorted(set(copied) - changed - set(report.server_changed))
    report.copied_bytes = sum(manifest.entries[k].size for k in report.copied)
    report.total_files = len(listed)
    report.total_bytes = sum(manifest.entries[k].size for k in listed)
    report.message = _message(report)
    (base / LAST_BACKUP).write_text(_last_backup_text(drive.name, now, report), encoding="utf-8")
    (base / IN_PROGRESS).unlink()
    report.free_bytes = drive.free_bytes()

    _remount(drive, read_only=True)
    for name, written in ((SUMS, sums), (MANIFEST, cfg.state_dir / MANIFEST)):
        if (base / name).read_bytes() != written.read_bytes():
            raise RunFailed(f"{name} on the drive does not read back as it was written")
    drive.unmount()
    return report


def _message(report: Report) -> str:
    first = f"{plural(len(report.copied), 'new file')}, {human_size(report.copied_bytes)}"
    if report.history_files:
        first += f"; {plural(report.history_files, 'old file')} kept in history"
    lines = [first + "."]
    if report.cut_off:
        lines.append("The last run on this drive was cut off, so every file of the backup was "
                     "read again. The other files on the drive were not checked: only chkdsk "
                     "on Windows checks the whole drive.")
    elif report.full_reread:
        lines.append("Every file of the backup was read back.")
    if report.repaired:
        lines.append(f"{plural(len(report.repaired), 'damaged copy', 'damaged copies')} "
                     f"replaced: {some(report.repaired, 3)}.")
    if report.changed_during_run:
        lines.append(f"{plural(len(report.changed_during_run), 'file')} changed during the run; "
                     "the next run takes them.")
    lines.append("Safe to unplug.")
    return "\n".join(lines)


def _last_backup_text(name: str, now: datetime, report: Report) -> str:
    lines = [
        f"um690 backup, the \"{name}\" drive",
        f"Last run: {now:%Y-%m-%d %H:%M}",
        f"In this folder: {plural(report.total_files, 'file')}, {human_size(report.total_bytes)}.",
        "",
        report.message.replace("Safe to unplug.", "").strip(),
    ]
    if report.problems:
        lines += ["", "PROBLEM: " + "; ".join(report.problems)]
    if report.skipped_links:
        lines += ["", "Links that point nowhere and were skipped: " + ", ".join(report.skipped_links)]
    lines += [
        "",
        "Files changed or deleted on the server stay in .history for 90 days.",
        f"To check every file by hand: cd {BACKUP_DIR} && sha256sum --check --quiet {SUMS}",
        "",
    ]
    return "\n".join(lines)


def run(cfg: Config, drive: Drive, *, force: Collection[str] = (), now: datetime | None = None,
        notify: Notify | None = None) -> Report:
    """Back up to DRIVE. FORCE names the sections that may change by more than the guard allows."""
    notify = notify or notifier(cfg)
    with drive_lock(cfg, drive.name), lock(cfg) as held:
        # The time is taken once the lock is held: a run that waited for another
        # must not name its dump and its history folder after the wait's start.
        return _locked_run(cfg, drive, tuple(force), now or datetime.now(), notify, held)


def _locked_run(cfg: Config, drive: Drive, force: tuple[str, ...], now: datetime,
                notify: Notify, held: Held | None = None) -> Report:
    state = load_state(cfg, drive.name)

    def failed(reason: str, report: Report | None = None) -> RunFailed:
        unmounted = True
        if drive.mounted:
            try:
                drive.unmount()
            except Exception as e:  # the report matters more than how unmounting failed
                log.error("unmounting failed: %s", e)
                unmounted = False
        notify(f"{title(drive.name)}: backup FAILED",
               f"{reason}\n" + ("The drive is unmounted." if unmounted
                                else "The drive may still be mounted."), True)
        new = dict(state, last_attempt=now.isoformat(), result="failed", message=reason)
        new.setdefault("last_success", None)
        if report:
            new["reread"] = report.server_changed
            if report.smart is not None:
                new["smart"] = report.smart
            if report.full_reread:
                new["last_full_verify"] = now.isoformat()
            if report.free_bytes is not None:
                new["free_bytes"] = report.free_bytes
        try:
            save_state(cfg, drive.name, new)
        except OSError as e:  # a full disk must not swallow the failure itself
            log.error("could not record the failure: %s", e)
            send_alert(cfg.alert, f"{title(drive.name)}: backup FAILED")  # the reminder will not know
        return RunFailed(reason)

    try:
        report = _run(cfg, drive, force, now, state, held)
    except DriveInUse as e:  # before anything was written; the reminder watches the drive's age
        notify(f"{title(drive.name)}: backup skipped",
               f"The drive is open at {e.where}. Eject it when you are done with it: it is backed up "
               "when it is plugged in again, or tonight if it stays plugged in.", False)
        raise RunSkipped(str(e)) from e
    except RunFailed as e:
        raise failed(str(e)) from None
    except (RsyncFailed, DriveError, BadName, ManifestDamaged, OSError) as e:
        raise failed(str(e)) from e
    except BaseException as e:
        raise failed(f"the run was stopped ({type(e).__name__})") from e
    if report.problems:
        raise failed("; ".join(report.problems) + ". The other files were copied and read back.",
                     report)

    new = dict(
        state, last_success=now.isoformat(), last_attempt=now.isoformat(), result="ok",
        message=report.message, copied_files=len(report.copied), copied_bytes=report.copied_bytes,
        free_bytes=report.free_bytes, reread=[],
        smart=report.smart if report.smart is not None else state.get("smart"),
        last_full_verify=now.isoformat() if report.full_reread else state.get("last_full_verify"),
    )
    save_state(cfg, drive.name, new)
    notify(f"{title(drive.name)}: backup done", report.message, False)
    return report
