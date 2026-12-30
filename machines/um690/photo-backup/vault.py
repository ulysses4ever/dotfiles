"""An encrypted copy of a folder: a restic repository on the server, mirrored to the drives.

The drives are plain NTFS, so a folder that must not be readable on them goes
through here first. The repository's files never change once written, so the
rest of the job copies, checks and keeps them like any others.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

HOST = "um690"
LOCKS = "locks"  # restic's own, meaningless in a copy


class VaultFailed(Exception):
    pass


@dataclass(frozen=True)
class Vault:
    name: str                        # where it goes under um690-backup/
    source: Path
    password_file: Path
    excludes: tuple[str, ...] = ()   # names left out, anywhere in source
    require: tuple[str, ...] = ()    # relative paths that must exist in source
    keep_days: int = 90              # how long an earlier version stays in the repository
    drives: tuple[str, ...] | None = None  # the drives that take it; None: every drive


def _restic(v: Vault, repo: Path, *args: str, cwd: Path | None = None) -> None:
    env = dict(os.environ, RESTIC_REPOSITORY=str(repo), RESTIC_PASSWORD_FILE=str(v.password_file))
    try:
        done = subprocess.run(["restic", "--no-cache", "--quiet", *args], env=env, cwd=cwd,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace")
    except OSError as e:
        raise VaultFailed(f"{v.name}: could not start restic: {e}") from None
    if done.returncode != 0:
        tail = " ".join((done.stderr.strip() or done.stdout.strip()).splitlines()[-3:])
        raise VaultFailed(f"{v.name}: restic {args[0]} ended with code {done.returncode}: {tail}")


def _look(v: Vault) -> None:
    """Is there a password, and is this the real folder?"""
    try:
        password = v.password_file.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise VaultFailed(f"{v.name}: no encryption password: {e}") from None
    if not password:
        raise VaultFailed(f"{v.name}: the password file {v.password_file} is empty")
    if not v.source.is_dir():
        raise VaultFailed(f"{v.name}: the folder {v.source} is missing")
    for needed in v.require:
        if not (v.source / needed).exists():
            raise VaultFailed(f"{v.name}: {v.source / needed} is missing, so {v.source} "
                              "does not look like the real folder")


def update(v: Vault, repo: Path) -> None:
    """Bring the repository up to date with the folder; make it on the first call."""
    _look(v)
    repo = Path(repo)
    if not (repo / "config").exists():
        repo.mkdir(mode=0o700, parents=True, exist_ok=True)
        _restic(v, repo, "init")
    _restic(v, repo, "unlock")  # only locks whose process is gone
    # From the parent, so that a restore gives Dropbox/..., not /home/artem/Dropbox/...
    _restic(v, repo, "backup", "--skip-if-unchanged", "--host", HOST,
            *(f"--exclude={name}" for name in v.excludes), "--", v.source.name, cwd=v.source.parent)
    _restic(v, repo, "forget", "--keep-last", "1", "--keep-within", f"{v.keep_days}d", "--prune")


def check(v: Vault, repo: Path) -> str | None:
    """Read and decrypt everything in the repository: what is wrong with it, or None."""
    if not (Path(repo) / "config").exists():
        return f"{v.name}: there is no encrypted copy yet"
    try:
        _restic(v, repo, "check", "--read-data")
    except VaultFailed as e:
        return str(e)
    return None
