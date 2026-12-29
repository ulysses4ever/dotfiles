"""The backup drive: found by its file system's UUID, mounted only while a run needs it."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Protocol

SYS_BLOCK = Path("/sys/class/block")


class DriveError(Exception):
    pass


class DriveInUse(DriveError):
    """The drive is mounted somewhere else: someone is using it."""

    def __init__(self, device: str, where: str):
        super().__init__(f"{device} is mounted at {where}")
        self.where = where


class Drive(Protocol):
    name: str
    root: Path  # where the drive's files are once it is mounted
    mounted: bool

    def present(self) -> bool: ...
    def mount(self, read_only: bool = False) -> None: ...
    def unmount(self) -> None: ...
    def free_bytes(self) -> int: ...
    def health(self, before: dict | None) -> tuple[list[str], dict | None]: ...


def _mounts() -> list[tuple[str, str, list[str]]]:
    """(source, target, options) of every mount."""
    found = []
    with open("/proc/self/mounts", encoding="utf-8", errors="surrogateescape") as f:
        for line in f:
            source, target, _fstype, options = line.split()[:4]
            found.append((source, target.replace("\\040", " "), options.split(",")))
    return found


def _holders(device: str) -> list[int]:
    """Processes that have DEVICE open."""
    pids = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try:
                    if os.readlink(f"/proc/{pid}/fd/{fd}") == device:
                        pids.append(int(pid))
                        break
                except OSError:
                    pass
        except OSError:
            pass
    return pids


def _written(device: str) -> int:
    """Sectors written to DEVICE since it was attached."""
    try:
        return int((SYS_BLOCK / os.path.basename(device) / "stat").read_text().split()[6])
    except (OSError, ValueError, IndexError):
        return 0


def smart_report(text: str, before: dict | None) -> tuple[list[str], dict | None]:
    """What `smartctl --json -H -A` says is wrong with a disk.

    Returns the problems and the counters to remember for next time; (no
    problems, None) when the disk tells nothing, as behind some USB adapters.
    """
    try:
        report = json.loads(text)
        status = report["smart_status"]["passed"]
    except (ValueError, KeyError, TypeError):
        return [], None
    raw = {}
    try:
        for row in report["ata_smart_attributes"]["table"]:
            if row["id"] in (5, 197, 198):
                raw[str(row["id"])] = int(row["raw"]["value"])
    except (KeyError, TypeError, ValueError):
        raw = {}
    problems = []
    if status is False:
        problems.append("the drive's own health check says it is failing")
    for key, what in (("197", "it cannot read"), ("198", "it could not correct")):
        n = raw.get(key, 0)
        if n:
            problems.append(f"the drive has {n:,} sector{'' if n == 1 else 's'} {what}")
    # Sectors swapped out long ago are history; more of them since last time is news.
    if before and raw.get("5", 0) > before.get("5", 0):
        problems.append(f"the drive has swapped out {raw['5'] - before['5']:,} more bad sectors "
                        f"since the last backup ({raw['5']:,} in all)")
    return problems, raw


class NtfsDrive:
    """An NTFS partition, mounted with ntfs-3g."""

    def __init__(self, name: str, device: Path, root: Path, settle_seconds: int = 60):
        self.name = name
        self.device = Path(device)
        self.root = Path(root)
        self.mounted = False
        self.settle_seconds = settle_seconds

    @classmethod
    def by_uuid(cls, name: str, uuid: str, mount_root: Path) -> "NtfsDrive":
        return cls(name, Path("/dev/disk/by-uuid") / uuid, Path(mount_root) / name)

    def present(self) -> bool:
        return self.device.exists()

    def _real(self) -> str:
        return os.path.realpath(self.device)

    def mount(self, read_only: bool = False) -> None:
        if not self.present():
            raise DriveError(f"the {self.name} drive is not attached")
        device = self._real()
        for source, target, _ in _mounts():
            if source != device:
                continue
            if target == str(self.root):
                self.mounted = True
                self.unmount()  # left behind by a run that died
            else:
                raise DriveInUse(device, target)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        options = "noatime,umask=077" + (",ro" if read_only else "")
        done = subprocess.run(["ntfs-3g", device, str(self.root), "-o", options],
                              capture_output=True, text=True)
        if done.returncode != 0:
            tail = " ".join((done.stderr or done.stdout).strip().splitlines()[-3:])
            raise DriveError(f"could not mount the {self.name} drive: {tail}")
        self.mounted = True
        if not read_only:
            options_now = [o for s, t, o in _mounts() if t == str(self.root)]
            if not options_now or "rw" not in options_now[-1]:
                self.unmount()
                raise DriveError(
                    f"the {self.name} drive could only be mounted read-only "
                    "(Windows left it hibernated, or its file system needs a check)")

    def unmount(self) -> None:
        device = self._real()
        deadline = time.monotonic() + self.settle_seconds
        while True:
            done = subprocess.run(["umount", str(self.root)], capture_output=True, text=True)
            if done.returncode == 0 or not any(t == str(self.root) for _, t, _ in _mounts()):
                break
            if time.monotonic() > deadline:  # busy: a stopped rsync may take a moment to go
                raise DriveError(f"could not unmount the {self.name} drive: {done.stderr.strip()}")
            time.sleep(1)
        # ntfs-3g goes on writing what is still in memory: gigabytes, minutes on
        # a slow disk. Only a wait in which nothing is written has a limit.
        written = _written(device)
        while _holders(device):
            if (now_written := _written(device)) != written:
                written, deadline = now_written, time.monotonic() + self.settle_seconds
            if time.monotonic() > deadline:
                raise DriveError(f"{device} is still in use after unmounting")
            time.sleep(0.2)
        self.mounted = False
        # Drop what the kernel remembers of the device, so the next read is from the disk.
        flush = subprocess.run(["blockdev", "--flushbufs", device], capture_output=True, text=True)
        if flush.returncode != 0 and os.path.exists(device):
            raise DriveError(f"could not flush {device}: {flush.stderr.strip()}")

    def free_bytes(self) -> int:
        return shutil.disk_usage(self.root).free

    def health(self, before: dict | None) -> tuple[list[str], dict | None]:
        """Ask the disk itself how it is (SMART); a disk that cannot be asked is no problem."""
        try:
            disk = subprocess.run(["lsblk", "-ndo", "PKNAME", self._real()],
                                  capture_output=True, text=True, timeout=30).stdout.strip()
            if not disk:
                return [], None
            asked = subprocess.run(["smartctl", "--json", "-H", "-A", f"/dev/{disk}"],
                                   capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return [], None
        return smart_report(asked.stdout, before)


class DirDrive:
    """A folder standing in for a drive: for tests."""

    def __init__(self, name: str, root: Path):
        self.name = name
        self.root = Path(root)
        self.mounted = False
        self.calls: list[str] = []
        self.health_result: tuple[list[str], dict | None] = ([], None)
        self.health_asked: list[dict | None] = []

    def present(self) -> bool:
        return True

    def health(self, before: dict | None) -> tuple[list[str], dict | None]:
        self.health_asked.append(before)
        return self.health_result

    def mount(self, read_only: bool = False) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.calls.append("mount-ro" if read_only else "mount")
        self.mounted = True

    def unmount(self) -> None:
        self.calls.append("unmount")
        self.mounted = False

    def free_bytes(self) -> int:
        return shutil.disk_usage(self.root).free
