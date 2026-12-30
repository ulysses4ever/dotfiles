"""Once per drive: take over the files it already holds instead of copying them again.

A file is moved into the backup folder only when its contents equal a file on
the server. Everything else on the drive stays exactly where it is. Every move
is written down, old place and old date, before it is made.
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from drive import Drive, DriveError
from manifest import BadName, sha256_file, walk
from run import (ADOPTED, BACKUP_DIR, INITIALIZED, MANIFEST, Config, RunFailed, check_source,
                 drive_lock, human_size, load_manifest, lock, plural)

OnMove = Callable[[str, str, int], None]  # old path on the drive, new path in the section, old mtime


@dataclass(frozen=True)
class Left:
    """What a searched folder still holds afterwards."""
    root: str             # relative to the drive's top
    files: int
    bytes: int
    only_here: int        # of those: no file of that name and size in the server's folder
    only_here_bytes: int


@dataclass
class Adoption:
    moved: list[tuple[str, str]] = field(default_factory=list)  # (old path on the drive, new path in the section)
    different: list[str] = field(default_factory=list)   # same name and size, other contents: left alone
    already: int = 0
    missing: int = 0
    emptied_dirs: list[str] = field(default_factory=list)
    moved_bytes: int = 0
    missing_bytes: int = 0
    unreadable: list[str] = field(default_factory=list)
    log: list[tuple[str, str, int]] = field(default_factory=list)  # moves made, with the old mtime (ns)
    left: list[Left] = field(default_factory=list)
    left_paths: list[tuple[str, bool]] = field(default_factory=list)  # (path on the drive, only here)


def _drive_root(mirror_root: Path) -> Path:
    for folder in (mirror_root, *mirror_root.parents):
        if folder.name == BACKUP_DIR:
            return folder.parent
    raise ValueError(f"{mirror_root} is not inside {BACKUP_DIR}")


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def _files(root: Path, backup: Path) -> list[tuple[Path, int]]:
    """Regular files under ROOT with their sizes. Links are not followed."""
    found = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if Path(folder, d) != backup
                         and not os.path.islink(os.path.join(folder, d)))
        for name in sorted(files):
            path = Path(folder, name)
            try:
                st = path.lstat()
            except OSError:
                continue
            if os.path.isfile(path) and not os.path.islink(path):
                found.append((path, st.st_size))
    return found


def adopt(server_root: Path, mirror_root: Path, search_roots: Sequence[Path], *, dry_run: bool,
          excludes: Sequence[str] = (),
          sha_of: Callable[[str, Path], str] | None = None,
          on_move: OnMove | None = None) -> Adoption:
    """Move drive files that equal a server file into MIRROR_ROOT, at the server's path.

    ON_MOVE is called before each move, so that a record of it exists first.
    """
    server_root, mirror_root = Path(server_root), Path(mirror_root)
    drive_root = _drive_root(mirror_root)
    backup = drive_root / BACKUP_DIR
    drive_real, backup_real = os.path.realpath(drive_root), os.path.realpath(backup)
    roots = []
    for root in search_roots:
        if not Path(root).is_dir():
            raise ValueError(f"no such folder on the drive: {root}")
        real = os.path.realpath(root)
        if not _inside(real, drive_real):
            raise ValueError(f"{root} is not on the drive")
        if _inside(real, backup_real):
            raise ValueError(f"{root} is inside {BACKUP_DIR}")
        roots.append(drive_root / os.path.relpath(real, drive_real))
    sha_of = sha_of or (lambda rel, path: sha256_file(path))

    held = {root: _files(root, backup) for root in roots}
    index: dict[tuple[str, int], list[Path]] = {}
    for files in held.values():
        for path, size in files:
            index.setdefault((path.name, size), []).append(path)

    result = Adoption()
    hashes: dict[Path, str | None] = {}
    used: set[Path] = set()
    on_server: set[tuple[str, int]] = set()

    def on_drive(path: Path) -> str:
        return path.relative_to(drive_root).as_posix()

    for rel, source in walk(server_root, excludes):
        try:
            st = source.stat()
        except FileNotFoundError:
            continue
        on_server.add((os.path.basename(rel), st.st_size))
        target = mirror_root / rel
        if os.path.lexists(target):
            result.already += 1
            continue
        match = None
        for candidate in index.get((os.path.basename(rel), st.st_size), ()):
            if candidate in used:
                continue
            if candidate not in hashes:
                try:
                    hashes[candidate] = sha256_file(candidate)
                except OSError:
                    hashes[candidate] = None
                    result.unreadable.append(on_drive(candidate))
            if hashes[candidate] is not None and hashes[candidate] == sha_of(rel, source):
                match = candidate
                break
        if match is None:
            result.missing += 1
            result.missing_bytes += st.st_size
            continue
        used.add(match)
        if not dry_run:
            record = (on_drive(match), rel, match.stat().st_mtime_ns)
            if on_move:
                on_move(*record)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(match, target)
            os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
            result.log.append(record)
        result.moved.append((on_drive(match), rel))
        result.moved_bytes += st.st_size

    result.different = sorted(on_drive(p) for p, sha in hashes.items() if sha and p not in used)
    for root, files in held.items():
        rest = [(p, size) for p, size in files if p not in used]
        only = [(p, size) for p, size in rest if (p.name, size) not in on_server]
        result.left.append(Left(on_drive(root), len(rest), sum(s for _, s in rest),
                                len(only), sum(s for _, s in only)))
        only_paths = {p for p, _ in only}
        result.left_paths += [(on_drive(p), p in only_paths) for p, _ in rest]
    result.left_paths.sort()
    if not dry_run:
        keep = set(roots)
        for folder in sorted({p.parent for p in used}, key=lambda d: len(d.parts), reverse=True):
            while folder not in keep and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                result.emptied_dirs.append(on_drive(folder))
                folder = folder.parent
    return result


def _escape(path: str) -> str:
    return path.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def cmd_adopt(cfg: Config, drive: Drive, section_name: str | None, roots: list[str], go: bool) -> int:
    def refuse(message: str, code: int = 2) -> int:
        print(message, file=sys.stderr)
        return code

    section = None
    if section_name is None:
        if roots or not go:
            return refuse("give --section and --from to take files over, or --go alone to mark "
                          "the drive ready for backup runs")
    else:
        section = next((s for s in cfg.all_sections if s.name == section_name), None)
        if section is None:
            return refuse(f"no section named {section_name}; there are: "
                          f"{', '.join(s.name for s in cfg.all_sections)}")
        if not cfg.takes(drive.name, section):
            return refuse(f"the {drive.name} drive does not take {section.name}; it goes to: "
                          f"{', '.join(section.drives)}")
        skip = cfg.skipped(drive.name, section)
        if not roots:
            return refuse("give at least one --from folder")
        for root in roots:
            if not root or root.startswith("/") or ".." in Path(root).parts:
                return refuse(f"--from {root!r}: give a folder relative to the drive's top, without ..")
        try:
            if check_source(section, skip) is None:
                return refuse(f"{section.name}: the folder {section.source} is not there", 1)
        except RunFailed as e:
            return refuse(str(e), 1)

    with drive_lock(cfg, drive.name), lock(cfg):
        try:
            drive.mount(read_only=not go)
        except DriveError as e:
            return refuse(str(e), 1)
        try:
            base = drive.root / BACKUP_DIR
            if section is None:
                base.mkdir(exist_ok=True)
                (base / INITIALIZED).write_text("photo-backup may write here\n")
                print(f"the {drive.name} drive is ready for backup runs")
                return 0
            print(f"reading {section.source} on the server ...", flush=True)
            manifest = load_manifest(cfg, base)
            manifest.update(section.name, section.source, section.excludes)
            manifest.save(cfg.state_dir / MANIFEST)
            print("comparing with the files on the drive ...", flush=True)
            record = cfg.state_dir / f"{drive.name}.{ADOPTED}"
            stamp = datetime.now().isoformat(timespec="seconds")
            with open(record, "a", encoding="utf-8") as lines:
                os.chmod(record, 0o600)
                if lines.tell() == 0:
                    lines.write("# when\tsection\told path on the drive\tnew path in the section\t"
                                "old modification time (ns)\n")

                def on_move(old: str, new: str, old_mtime_ns: int) -> None:
                    lines.write(f"{stamp}\t{section.name}\t{_escape(old)}\t{_escape(new)}\t"
                                f"{old_mtime_ns}\n")
                    lines.flush()

                result = adopt(
                    section.source, base / section.name, [drive.root / r for r in roots],
                    dry_run=not go, excludes=section.excludes + skip, on_move=on_move,
                    sha_of=lambda rel, path: manifest.entries[f"{section.name}/{rel}"].sha256)
                lines.flush()
                os.fsync(lines.fileno())
            if go:
                base.mkdir(exist_ok=True)
                shutil.copyfile(record, base / ADOPTED)
            left = cfg.state_dir / f"{drive.name}.stayed-behind.txt"
            with open(left, "w", encoding="utf-8") as out:
                os.chmod(left, 0o600)
                for path, only_here in result.left_paths:
                    out.write(("only here" if only_here else "name and size as on the server")
                              + f"\t{_escape(path)}\n")
            _print(result, section.name, drive.name, roots, go, record, left)
        except RunFailed as e:
            return refuse(str(e), 1)
        except (ValueError, BadName) as e:
            return refuse(str(e))
        finally:
            drive.unmount()
    return 0


def _print(result: Adoption, section: str, name: str, roots: list[str], go: bool,
           record: Path, left: Path) -> None:
    where = f"{BACKUP_DIR}/{section}"
    print(f"{section} on the {name} drive:")
    print(f"  {plural(len(result.moved), 'file')} ({human_size(result.moved_bytes)}) with the same "
          f"contents as on the server: {'moved' if go else 'would be moved'} into {where}")
    print(f"  {plural(result.already, 'file')} already in {where}")
    print(f"  {plural(result.missing, 'file')} ({human_size(result.missing_bytes)}) not on the "
          "drive: the first backup run copies them")
    if result.different:
        print(f"  {plural(len(result.different), 'file')} with a server file's name and size "
              "but other contents, left where they are:")
        for path in result.different[:20]:
            print(f"    {path}")
        if len(result.different) > 20:
            print(f"    ... and {len(result.different) - 20:,} more")
    if result.unreadable:
        print(f"  {plural(len(result.unreadable), 'file')} could not be read, left where they are:")
        for path in result.unreadable[:20]:
            print(f"    {path}")
    for part in result.left:
        print(f"  {part.root} {'still holds' if go else 'would still hold'} "
              f"{plural(part.files, 'file')} ({human_size(part.bytes)}); "
              f"{part.only_here:,} of them ({human_size(part.only_here_bytes)}) "
              f"{'has' if part.only_here == 1 else 'have'} no file of that name and size in the "
              f"server's {section}. None of these was touched: do not delete the folder.")
    print(f"  The files that stay, one per line: {left}")
    if go:
        print(f"  {plural(len(result.emptied_dirs), 'folder')} left empty by the moves removed")
        print(f"  Every move, with the old place and date: {BACKUP_DIR}/{ADOPTED} on the drive, "
              f"and {record}")
        print(f"When every folder is taken over: sudo photo-backup adopt {name} --go   "
              "(marks the drive ready for backup runs)")
    else:
        froms = " ".join(f"--from '{r}'" for r in roots)
        print(f"Nothing was changed. To move the files: "
              f"sudo photo-backup adopt {name} --section {section} {froms} --go")
