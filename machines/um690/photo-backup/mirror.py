"""rsync as the copier: the command, what it reports, the guard, old history."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Sequence

GUARD_FILES = 1000
GUARD_FRACTION = 0.05
RUN_NAME = "%Y-%m-%d_%H%M%S"
_RUN_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
# 24: files vanished while rsync ran (an upload in flight, Syncthing at work).
_OK_CODES = (0, 24)


class RsyncFailed(Exception):
    def __init__(self, returncode: int, stderr: str):
        tail = "\n".join(stderr.strip().splitlines()[-5:])
        super().__init__(f"rsync failed with code {returncode}: {tail}")
        self.returncode = returncode
        self.stderr = stderr


@dataclass
class Changes:
    """What a copy did, or a dry run would do, to files (folders are not listed)."""

    new: list[str] = field(default_factory=list)
    overwritten: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)


def _at_the_top(name: str) -> str:
    # rsync takes a backslash as an escape only in a pattern that has a wildcard.
    if re.search(r"[*?\[]", name):
        name = re.sub(r"([*?\[\\])", r"\\\1", name)
    return "/" + name


def rsync_command(src: Path, dst: Path, backup_dir: Path | None,
                  excludes: Sequence[str], dry_run: bool, skip: Sequence[str] = ()) -> list[str]:
    """EXCLUDES are not copied, and a copy the drive has of one stays as it is.
    SKIP is not copied either, but is this drive's no longer: --delete takes its copy away."""
    cmd = ["rsync", "-rtl", "--copy-unsafe-links", "--delete",
           "--8-bit-output", "--out-format=%i|%n"]
    if backup_dir is not None:
        cmd += ["--backup", f"--backup-dir={backup_dir}"]
    cmd += ["--exclude=" + _at_the_top(name) for name in excludes]
    # "hide" keeps a name from the sender's list only; an exclude also protects it on the drive.
    cmd += ["--filter=hide " + _at_the_top(name) for name in skip]
    if dry_run:
        cmd.append("--dry-run")
    return cmd + [f"{src}/", f"{dst}/"]


def _unescape(text: str) -> str:
    raw = text.encode("utf-8", "surrogateescape")
    raw = re.sub(rb"\\#(\d{3})", lambda m: bytes([int(m.group(1), 8)]), raw)
    return raw.decode("utf-8", "surrogateescape")


def parse_itemized(output: str) -> Changes:
    changes = Changes()
    for line in output.split("\n"):  # not splitlines(): names may hold U+2028 and the like
        item, sep, name = line.partition("|")
        if not sep:
            continue
        name = _unescape(name)
        if item.startswith("*deleting"):
            if not name.endswith("/"):
                changes.deleted.append(name)
        elif item.startswith(">f"):
            (changes.new if item[2:].startswith("+") else changes.overwritten).append(name)
    return changes


def run_rsync(src: Path, dst: Path, backup_dir: Path | None,
              excludes: Sequence[str], dry_run: bool, skip: Sequence[str] = ()) -> Changes:
    src, dst = Path(src), Path(dst)
    if not src.is_dir():
        raise RsyncFailed(-1, f"source folder is missing: {src}")
    with tempfile.TemporaryDirectory() as empty:
        if dry_run and not dst.exists():
            target = Path(empty)  # a first run: everything would be new
        else:
            dst.mkdir(parents=True, exist_ok=True)
            target = dst
        done = subprocess.run(
            rsync_command(src, target, backup_dir, excludes, dry_run, skip),
            capture_output=True,
        )
    stdout = done.stdout.decode("utf-8", "surrogateescape")
    if done.returncode not in _OK_CODES:
        raise RsyncFailed(done.returncode, done.stderr.decode("utf-8", "replace"))
    return parse_itemized(stdout)


def empty_out(dst: Path, backup_dir: Path | None, dry_run: bool) -> Changes:
    """Move all that DST holds into BACKUP_DIR and remove DST; a dry run says what would go."""
    dst = Path(dst)
    if not dst.is_dir():
        return Changes()
    with tempfile.TemporaryDirectory() as empty:
        changes = run_rsync(Path(empty), dst, backup_dir, (), dry_run)
    if not dry_run:
        try:
            dst.rmdir()
        except OSError:
            pass  # something rsync could not move stays, and so does its folder
    return changes


def guard(changes: Changes, source_files: int) -> str | None:
    """None when the copy may go ahead; otherwise why it should not."""
    limit = max(GUARD_FILES, int(GUARD_FRACTION * source_files))
    touched = len(changes.deleted) + len(changes.overwritten)
    if touched <= limit:
        return None
    return (f"would delete {len(changes.deleted):,} and overwrite {len(changes.overwritten):,} "
            f"of {source_files:,} files (the limit is {limit:,})")


def prune_history(history: Path, now: datetime, keep_days: int = 90) -> list[Path]:
    """Remove run folders older than KEEP_DAYS; anything not named like a run stays."""
    removed = []
    if not Path(history).is_dir():
        return removed
    for folder in sorted(Path(history).iterdir()):
        if not folder.is_dir() or not _RUN_NAME_RE.match(folder.name):
            continue
        try:
            made = datetime.strptime(folder.name, RUN_NAME)
        except ValueError:
            continue
        if now - made > timedelta(days=keep_days):
            shutil.rmtree(folder)
            removed.append(folder)
    return removed
