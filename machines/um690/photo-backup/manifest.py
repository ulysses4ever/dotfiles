"""Which files a section holds, and a SHA-256 for each.

The manifest lives on the server. A file whose size and modification time are
unchanged keeps the hash recorded when it was first seen, which is what lets a
later re-read tell a rotted copy (on the server or on a drive) from an edit.
"""

from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Sequence

HASH_THREADS = 4


class BadName(Exception):
    """A file name the checksum lists cannot carry (not UTF-8, or a control character)."""

    def __init__(self, path: str, message: str | None = None):
        super().__init__(message
                         or f"file name is not UTF-8 or has a control character: {path!r}")
        self.path = path


class LinkLoop(BadName):
    """A symlink that leads back to a folder it sits in: copying would never end."""

    def __init__(self, path: str):
        super().__init__(path, f"the link {path!r} leads back to a folder that contains it")


class ManifestDamaged(Exception):
    pass


def _check_name(name: str, rel: str) -> None:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        raise BadName(rel) from None
    if any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise BadName(rel)


def _unsafe(target: str, depth: int) -> bool:
    """rsync's rule for --copy-unsafe-links: does TARGET leave the copied tree?

    DEPTH is how many folders below the tree's top the link sits. This is
    unsafe_symlink() of rsync 3.4 and later (util1.c), step for step: besides
    absolute targets and those that climb out, a ".." after a named folder
    and a target ending in "/.." count as unsafe too.
    """
    if not target or target.startswith("/"):
        return True
    rest = target
    while rest.startswith("../"):
        rest = rest[3:].lstrip("/")
    if "/../" in rest:
        return True
    if len(target) > 3 and target.endswith("/.."):
        return True
    *folders, last = target.split("/")
    for part in folders:
        if part == "..":
            depth -= 1
            if depth < 0:
                return True
        elif part not in ("", "."):
            depth += 1
    if last == "..":
        depth -= 1
    return depth < 0


def _scan(root: Path, excludes: Sequence[str]) -> Iterator[tuple[str, Path | None]]:
    """Every file rsync would copy as a file: (relative path, path to read).

    A symlink that leaves the tree and points nowhere comes as (path, None).
    """

    def rec(folder: str, rel: str, depth: int, real: str,
            above: frozenset[str]) -> Iterator[tuple[str, Path | None]]:
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except FileNotFoundError:
            if depth == 0:
                raise
            return  # removed since its parent was listed
        for entry in entries:
            if depth == 0 and entry.name in excludes:
                continue
            here = rel + entry.name
            _check_name(entry.name, here)
            if entry.is_symlink():
                try:
                    target = os.readlink(entry.path)
                except OSError:
                    continue
                if not _unsafe(target, depth):
                    continue  # rsync copies the link itself; nothing to hash
                if not os.path.exists(entry.path):
                    yield here, None
                elif os.path.isdir(entry.path):
                    inner = os.path.realpath(entry.path)
                    if inner in above:
                        raise LinkLoop(here)
                    yield from rec(entry.path, here + "/", depth + 1, inner, above | {inner})
                elif os.path.isfile(entry.path):
                    yield here, Path(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                inner = os.path.join(real, entry.name)
                if inner in above:  # reached through a link to a folder above this one
                    raise LinkLoop(here)
                yield from rec(entry.path, here + "/", depth + 1, inner, above | {inner})
            elif entry.is_file(follow_symlinks=False):
                yield here, Path(entry.path)

    top = os.path.realpath(root)
    yield from rec(os.fspath(root), "", 0, top, frozenset({top}))


def walk(root: Path, excludes: Sequence[str] = ()) -> Iterator[tuple[str, Path]]:
    """(posix path relative to ROOT, path to read) for every regular file.

    EXCLUDES are names at the top of ROOT. A symlink that leaves the tree is
    followed, as rsync --copy-unsafe-links does; one that stays inside it, or
    points nowhere, yields nothing.
    """
    for rel, path in _scan(root, excludes):
        if path is not None:
            yield rel, path


def dangling_links(root: Path, excludes: Sequence[str] = ()) -> list[str]:
    """Symlinks that leave the tree and point nowhere: rsync must be told to skip them."""
    return [rel for rel, path in _scan(root, excludes) if path is None]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _hash_or_none(path: Path) -> str | None:
    try:
        return sha256_file(path)  # looked up at call time, so a test can replace it
    except FileNotFoundError:
        return None  # removed since it was listed
    except OSError as e:
        raise OSError(e.errno, e.strerror, os.fspath(path)) from None  # say which file


def _hash_all(paths: Sequence[Path]) -> list[str | None]:
    """SHA-256 of each file; None for one that is no longer there."""
    if not paths:
        return []
    with ThreadPoolExecutor(HASH_THREADS) as pool:
        return list(pool.map(_hash_or_none, paths))


@dataclass(frozen=True)
class Entry:
    size: int
    mtime_ns: int
    sha256: str


@dataclass
class Update:
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


class Manifest:
    """key "<section>/<relative path>" -> Entry."""

    def __init__(self, entries: dict[str, Entry] | None = None):
        self.entries: dict[str, Entry] = dict(entries or {})

    @classmethod
    def load(cls, path: Path) -> "Manifest":
        entries: dict[str, Entry] = {}
        try:
            text = Path(path).read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls()
        except UnicodeDecodeError as e:
            raise ManifestDamaged(f"{path} is damaged: {e}") from None
        # Not splitlines(): that also splits at U+2028 and the like, which names may hold.
        for number, line in enumerate(text.split("\n"), 1):
            if not line:
                continue
            try:
                key, size, mtime_ns, sha = line.split("\t")
                entries[key] = Entry(int(size), int(mtime_ns), sha)
            except ValueError:
                raise ManifestDamaged(f"{path} is damaged at line {number}") from None
        return cls(entries)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for key in sorted(self.entries):
                e = self.entries[key]
                f.write(f"{key}\t{e.size}\t{e.mtime_ns}\t{e.sha256}\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def section_keys(self, section: str) -> list[str]:
        prefix = section + "/"
        return [k for k in self.entries if k.startswith(prefix)]

    def update(self, section: str, root: Path, excludes: Sequence[str] = ()) -> Update:
        """Hash what is new or has another size or mtime; forget what is gone."""
        update = Update()
        seen: set[str] = set()
        todo: list[tuple[str, Path, os.stat_result]] = []
        for rel, path in walk(root, excludes):
            key = f"{section}/{rel}"
            try:
                st = path.stat()
            except FileNotFoundError:
                continue  # removed since it was listed
            seen.add(key)
            old = self.entries.get(key)
            if not (old and old.size == st.st_size and old.mtime_ns == st.st_mtime_ns):
                todo.append((key, path, st))
        for (key, _, st), sha in zip(todo, _hash_all([p for _, p, _ in todo])):
            if sha is None:
                seen.discard(key)
                continue
            (update.changed if key in self.entries else update.new).append(key)
            # The stat is from before the read: a file edited meanwhile is
            # seen as changed again by the next update.
            self.entries[key] = Entry(st.st_size, st.st_mtime_ns, sha)
        for key in self.section_keys(section):
            if key not in seen:
                del self.entries[key]
                update.removed.append(key)
        update.removed.sort()
        return update

    def write_sums(self, dest: Path, keys: Iterable[str] | None = None) -> None:
        """`sha256sum --check` format, paths relative to DEST's folder; all keys, or KEYS."""
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for key in sorted(self.entries if keys is None else keys):
                sha = self.entries[key].sha256
                if "\\" in key:
                    f.write("\\" + sha + "  " + key.replace("\\", "\\\\") + "\n")
                else:
                    f.write(f"{sha}  {key}\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)

    def verify_tree(self, base: Path, keys: Iterable[str] | None = None) -> list[str]:
        """Keys whose file under BASE is missing or has other contents."""
        bad = []
        for key in sorted(self.entries if keys is None else keys):
            path = Path(base) / key
            try:
                same = sha256_file(path) == self.entries[key].sha256
            except OSError:  # missing, or it cannot be read
                same = False
            if not same:
                bad.append(key)
        return bad

    def matches_source(self, key: str, path: Path) -> bool:
        """Does PATH still have the size and mtime recorded for KEY?"""
        entry = self.entries.get(key)
        try:
            st = Path(path).stat()
        except FileNotFoundError:
            return False
        return bool(entry) and entry.size == st.st_size and entry.mtime_ns == st.st_mtime_ns

    def rotted(self, section: str, root: Path, excludes: Sequence[str] = ()) -> list[str]:
        """Keys whose source has the recorded size and mtime but other contents."""
        same_stat = [
            (f"{section}/{rel}", path)
            for rel, path in walk(root, excludes)
            if self.matches_source(f"{section}/{rel}", path)
        ]
        hashes = _hash_all([p for _, p in same_stat])
        return sorted(
            k for (k, p), sha in zip(same_stat, hashes)
            if sha is not None and sha != self.entries[k].sha256
            and self.matches_source(k, p))  # not edited while it was being read
