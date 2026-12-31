"""The cloud copy: files encrypted here and put into a bucket, by way of rclone.

rclone's "crypt" encrypts contents and names with nothing but the password, so
the bucket, the password and rclone are enough to get everything back. Files
in the bucket's cold class cannot be read without paying and waiting for a
thaw; only `thaw` and then `fetch` do that, for a small sample.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, Sequence

FOLDER = "um690-backup"  # in the bucket; all that is encrypted lies in it
NAMES_AT_ONCE = 10       # as many as rclone's cryptdecode takes
THAWED_FOR = 7           # days a thawed file can be read
TRANSFERS = 8
NOTHING_THERE = (3, 4)   # rclone's exit codes for a folder and a file that do not exist


class CloudFailed(Exception):
    pass


@dataclass(frozen=True)
class CloudConfig:
    bucket: str                       # as rclone names it: "s3:<bucket>"
    password_file: Path
    env: Mapping[str, str] = field(default_factory=dict, hash=False)  # tells rclone what "s3" is
    storage_class: str | None = None  # for the backed-up files; the two small lists stay readable
    bandwidth: str | None = None      # rclone's --bwlimit


def _environment(c: CloudConfig) -> dict[str, str]:
    try:
        password = c.password_file.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise CloudFailed(f"no encryption password: {e}") from None
    if not password:
        raise CloudFailed(f"the encryption password file {c.password_file} is empty")
    env = dict(os.environ, RCLONE_CONFIG="/dev/null", **c.env)
    try:
        obscured = subprocess.run(["rclone", "obscure", "-"], input=password, env=env, text=True,
                                  capture_output=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:
        raise CloudFailed(f"could not start rclone: {e}") from None
    return dict(env, RCLONE_CONFIG_CLOUD_TYPE="crypt",
                RCLONE_CONFIG_CLOUD_REMOTE=f"{c.bucket}/{FOLDER}",
                RCLONE_CONFIG_CLOUD_PASSWORD=obscured)


def _said(line: str) -> dict:
    try:
        said = json.loads(line)
    except ValueError:
        return {"level": "error", "msg": line.strip()}
    return said if isinstance(said, dict) else {}


def _follow(c: CloudConfig, args: Sequence[str]) -> Iterator[dict]:
    """Run rclone and yield what it says as it says it. Raises CloudFailed at the end if it failed."""
    errors: list[str] = []
    try:
        proc = subprocess.Popen(
            ["rclone", *args, "--use-json-log", "--log-level", "INFO", "--stats", "0"],
            env=_environment(c), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        raise CloudFailed(f"could not start rclone: {e}") from None
    try:
        for line in proc.stderr:
            if not line.strip():
                continue
            said = _said(line)
            if said.get("level") in ("error", "critical", "fatal"):
                name = f"{said['object']}: " if said.get("object") else ""
                errors = errors[-4:] + [name + str(said.get("msg", "")).strip()]
            yield said
        code = proc.wait()
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
        proc.stderr.close()
    if code != 0:
        raise CloudFailed("; ".join(dict.fromkeys(errors)) or f"rclone ended with code {code}")


def _output(c: CloudConfig, *args: str) -> bytes | None:
    """What rclone prints; None if what it was asked for does not exist."""
    try:
        done = subprocess.run(["rclone", *args], env=_environment(c), stdin=subprocess.DEVNULL,
                              capture_output=True)
    except OSError as e:
        raise CloudFailed(f"could not start rclone: {e}") from None
    if done.returncode in NOTHING_THERE:
        return None
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise CloudFailed(" ".join(tail) or f"rclone ended with code {done.returncode}")
    return done.stdout


def _names(rels: Iterable[str]):
    f = tempfile.NamedTemporaryFile("w", encoding="utf-8", prefix="photo-backup-")
    f.writelines(rel + "\n" for rel in rels)
    f.flush()
    return f


def upload(c: CloudConfig, source: Path, section: str, rels: Sequence[str],
           on_done: Callable[[str], None]) -> None:
    """Put the files RELS of SOURCE into SECTION, replacing what is there.

    ON_DONE hears of each once it is up. Files that are no longer there are
    passed over in silence; the others go up even if some cannot.
    """
    with _names(rels) as names:
        # The caller knows what is up there: rclone need not ask about each file,
        # and by itself it would upload everything again on a retry.
        args = ["copy", str(source), f"CLOUD:{section}", "--files-from-raw", names.name,
                "--no-traverse", "--no-check-dest", "--copy-links", "--retries", "1",
                "--transfers", str(TRANSFERS)]
        if c.storage_class:
            args += ["--s3-storage-class", c.storage_class]
        if c.bandwidth:
            args += ["--bwlimit", c.bandwidth]
        steps = _follow(c, args)
        try:
            for said in steps:
                if "Copied (" in str(said.get("msg", "")) and said.get("object"):
                    on_done(said["object"])
        finally:
            steps.close()


def delete(c: CloudConfig, section: str, rels: Sequence[str]) -> None:
    """The bucket keeps what is deleted for as long as its own rules say."""
    with _names(rels) as names:
        for _ in _follow(c, ["delete", f"CLOUD:{section}", "--files-from-raw", names.name]):
            pass


def listing(c: CloudConfig) -> dict[str, int]:
    """Every file in the cloud: its name and its size before encryption."""
    out = _output(c, "lsf", "-R", "--files-only", "--fast-list", "--format", "sp",
                  "--separator", "\t", "CLOUD:") or b""
    files = {}
    for line in out.decode("utf-8", "replace").split("\n"):
        if line:
            size, _, name = line.partition("\t")
            files[name] = int(size)
    return files


def put(c: CloudConfig, path: Path, name: str) -> None:
    """One file, encrypted, in the bucket's ordinary class: readable at once."""
    _output(c, "copyto", str(path), f"CLOUD:{name}", "--no-check-dest")


def put_readable(c: CloudConfig, path: Path, name: str) -> None:
    """One file as it is, at the top of the bucket."""
    _output(c, "copyto", str(path), f"{c.bucket}/{name}", "--no-check-dest")


def get(c: CloudConfig, name: str) -> bytes | None:
    """A file that `put` made, or None."""
    there = _output(c, "lsf", "--files-only", "CLOUD:") or b""
    if name not in there.decode("utf-8", "replace").split("\n"):
        return None
    return _output(c, "cat", f"CLOUD:{name}")


def thaw(c: CloudConfig, names: Sequence[str]) -> None:
    """Ask for files of the cold class to be made readable; it takes up to two days."""
    listed = b"".join(
        _output(c, "cryptdecode", "--reverse", "CLOUD:", *names[i:i + NAMES_AT_ONCE]) or b""
        for i in range(0, len(names), NAMES_AT_ONCE))
    # Each line: the name, a tab, the encrypted name, which has neither tab nor space.
    encrypted = [line.rpartition("\t")[2].strip()
                 for line in listed.decode("utf-8", "replace").split("\n") if "\t" in line]
    if len(encrypted) != len(names):
        raise CloudFailed(f"rclone gave {len(encrypted)} encrypted names for {len(names)} files")
    with _names(encrypted) as f:
        said = _output(c, "backend", "restore", f"{c.bucket}/{FOLDER}", "--files-from-raw", f.name,
                       "-o", "priority=Bulk", "-o", f"lifetime={THAWED_FOR}") or b"[]"
    refused = [item["Status"] for item in json.loads(said)
               if item["Status"] != "OK" and "RestoreAlreadyInProgress" not in item["Status"]]
    if refused:
        raise CloudFailed(f"the thaw of {len(refused)} files was refused: {refused[0]}")


def fetch(c: CloudConfig, names: Sequence[str], target: Path) -> None:
    """Download and decrypt files, by their names in the cloud, into TARGET."""
    with _names(names) as f:
        for _ in _follow(c, ["copy", "CLOUD:", str(target), "--files-from-raw", f.name,
                             "--no-traverse", "--retries", "1"]):
            pass
