"""A fresh dump of Immich's database, named the way Immich names its own."""

from __future__ import annotations

import gzip
import json
import re
import subprocess
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_NAME = re.compile(r"^immich-db-backup-\d{8}T\d{6}-v(?P<immich>.+)-pg(?P<pg>.+)\.sql\.gz$")


class DumpFailed(Exception):
    pass


@dataclass(frozen=True)
class DbConfig:
    dump_command: tuple[str, ...]            # writes the SQL to its standard output
    version_command: tuple[str, ...] | None  # prints the PostgreSQL version
    immich_version_url: str | None
    nightly_dir: Path | None                 # Immich's own dumps: where versions come from if it is down
    keep: int = 3


def dumps_in(folder: Path) -> list[Path]:
    if not Path(folder).is_dir():
        return []
    return sorted(p for p in Path(folder).iterdir() if _NAME.match(p.name))


def _versions(db: DbConfig) -> tuple[str, str]:
    immich = pg = None
    if db.immich_version_url:
        try:
            with urllib.request.urlopen(db.immich_version_url, timeout=10) as answer:
                v = json.load(answer)
            immich = f"{v['major']}.{v['minor']}.{v['patch']}"
        except Exception:
            pass
    if db.version_command:
        try:
            out = subprocess.run(db.version_command, capture_output=True, text=True, timeout=30)
            if out.returncode == 0 and re.fullmatch(r"[\w.]+", out.stdout.strip()):
                pg = out.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    nightly = dumps_in(db.nightly_dir) if db.nightly_dir else []
    if nightly and (immich is None or pg is None):
        found = _NAME.match(nightly[-1].name)
        immich = immich or found["immich"]
        pg = pg or found["pg"]
    return immich or "unknown", pg or "unknown"


def make_dump(db: DbConfig, folder: Path, now: datetime) -> Path:
    """Dump into FOLDER, check the result, keep the newest db.keep dumps there."""
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for leftover in folder.glob(".tmp-*"):
        leftover.unlink()
    immich, pg = _versions(db)
    name = f"immich-db-backup-{now:%Y%m%dT%H%M%S}-v{immich}-pg{pg}.sql.gz"
    tmp = folder / f".tmp-{name}"
    try:
        with open(tmp, "wb") as out:
            try:
                dump = subprocess.Popen(db.dump_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as e:
                raise DumpFailed(f"could not start {db.dump_command[0]}: {e}") from None
            pack = subprocess.Popen(["gzip", "--rsyncable"], stdin=dump.stdout, stdout=out)
            dump.stdout.close()
            with dump.stderr:
                errors = dump.stderr.read().decode("utf-8", "replace")
            pack_code = pack.wait()
            dump_code = dump.wait()
        if dump_code != 0:
            tail = " ".join(errors.strip().splitlines()[-3:])
            raise DumpFailed(f"{db.dump_command[0]} ended with code {dump_code}: {tail}")
        if pack_code != 0:
            raise DumpFailed(f"gzip ended with code {pack_code}")
        try:
            with gzip.open(tmp, "rb") as packed:
                empty = not packed.read(1)
                while packed.read(1 << 20):
                    pass
        except (OSError, EOFError) as e:
            raise DumpFailed(f"the dump does not read back: {e}") from None
        if empty:
            raise DumpFailed("the dump is empty")
        tmp.replace(folder / name)
    finally:
        tmp.unlink(missing_ok=True)
    for old in dumps_in(folder)[:-db.keep]:
        old.unlink()
    return folder / name
