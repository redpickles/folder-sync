"""Pure comparison logic for folder-sync.

No GUI imports here so the comparison can later be reused by a sync
engine without refactoring.

Comparison is recursive (subfolders are walked), uses content hashing
for files that differ by metadata, and detects file-vs-folder name
collisions.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

MTIME_TOLERANCE = 1.0   # seconds; ignore tiny timestamp differences
HASH_CHUNK = 1 << 20    # 1 MiB read chunks


class Status(str, Enum):
    """Comparison result for one entry (file or subfolder name)."""

    SAME = "identical"
    NEWER_LEFT = "newer on left"
    NEWER_RIGHT = "newer on right"
    ONLY_LEFT = "only on left"
    ONLY_RIGHT = "only on right"
    TYPE_MISMATCH = "type mismatch"   # file on one side, folder on the other
    DIFFERS = "differs"               # folder whose subtree content differs


@dataclass
class Entry:
    """One item found while scanning a directory."""

    name: str
    is_dir: bool
    size: int          # bytes; 0 for directories
    mtime: float       # unix timestamp; 0.0 for directories

    def describe(self) -> tuple[str, str]:
        if self.is_dir:
            return ("<DIR>", "")
        if self.size >= 1024 * 1024:
            return (f"{self.size / (1024 * 1024):.1f} MB", "")
        if self.size >= 1024:
            return (f"{self.size / 1024:.1f} KB", "")
        return (f"{self.size} B", "")


@dataclass
class Row:
    """A comparison row shown in both panes.

    `rel_path` uses '/' separators and doubles as the tree key: rows are
    sorted so a parent always precedes its children.
    """

    name: str
    is_dir: bool
    rel_path: str
    left: Entry | None
    right: Entry | None
    status: Status

    @property
    def parent_rel(self) -> str:
        return self.rel_path.rsplit("/", 1)[0] if "/" in self.rel_path else ""

    def size_left(self) -> str:
        return self.left.describe()[0] if self.left else ""

    def size_right(self) -> str:
        return self.right.describe()[0] if self.right else ""

    def mtime_left(self) -> str:
        return self._fmt(self.left)

    def mtime_right(self) -> str:
        return self._fmt(self.right)

    @staticmethod
    def _fmt(entry: Entry | None) -> str:
        if entry is None or entry.mtime == 0.0:
            return ""
        import datetime
        return datetime.datetime.fromtimestamp(entry.mtime).strftime("%Y-%m-%d %H:%M")


class HashCache:
    """SHA-256 digests keyed by (path, size, mtime).

    Survives across compares within one app session, so repeated
    comparisons of unchanged trees never re-read file contents.
    """

    def __init__(self) -> None:
        self._cache: dict[tuple[str, int, float], str] = {}

    def digest(self, path: str, size: int, mtime: float) -> str:
        key = (path, size, mtime)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(HASH_CHUNK), b""):
                h.update(chunk)
        digest = h.hexdigest()
        self._cache[key] = digest
        return digest


def scan_directory(path: str | os.PathLike) -> dict[str, Entry]:
    """Return a mapping of entry name -> Entry for one directory level.

    Raises OSError for unreadable paths; callers decide how to report it.
    """
    entries: dict[str, Entry] = {}
    with os.scandir(path) as it:
        for de in it:
            try:
                is_dir = de.is_dir(follow_symlinks=False)
                stat = de.stat(follow_symlinks=False)
                entries[de.name] = Entry(
                    name=de.name,
                    is_dir=is_dir,
                    size=0 if is_dir else stat.st_size,
                    mtime=0.0 if is_dir else stat.st_mtime,
                )
            except OSError:
                # Skip entries we cannot stat (permissions, broken symlinks).
                continue
    return entries


def files_identical(
    left_path: Path, l: Entry, right_path: Path, r: Entry, cache: HashCache
) -> bool:
    """True when two same-named files have identical content.

    Fast path: equal size + mtime within tolerance. Otherwise compare
    SHA-256 digests (cached); unreadable files count as differing.
    """
    if l.size != r.size:
        return False
    if abs(l.mtime - r.mtime) < MTIME_TOLERANCE:
        return True
    try:
        return cache.digest(str(left_path), l.size, l.mtime) == \
               cache.digest(str(right_path), r.size, r.mtime)
    except OSError:
        return False


def _scan_only(
    directory: Path, prefix: str, rows: list[Row], status: Status
) -> None:
    """List a one-sided directory recursively as ONLY_* rows."""
    for name, entry in sorted(scan_directory(directory).items(), key=lambda kv: kv[0].lower()):
        rel = f"{prefix}{name}"
        rows.append(Row(name, entry.is_dir, rel,
                        entry if status is Status.ONLY_LEFT else None,
                        entry if status is Status.ONLY_RIGHT else None,
                        status))
        if entry.is_dir:
            _scan_only(directory / name, rel + "/", rows, status)


def _compare_dir(
    left_dir: Path, right_dir: Path, prefix: str, rows: list[Row], cache: HashCache
) -> None:
    """Recursively compare two directories, appending rows to `rows`."""
    left = scan_directory(left_dir)
    right = scan_directory(right_dir)

    for name in sorted(set(left) | set(right), key=str.lower):
        l = left.get(name)
        r = right.get(name)
        rel = f"{prefix}{name}"

        if l is None or r is None:
            only = l if l is not None else r
            status = Status.ONLY_LEFT if l is not None else Status.ONLY_RIGHT
            rows.append(Row(name, only.is_dir, rel, l, r, status))
            if only.is_dir:
                # Walk the one-sided subtree so it can be expanded.
                _scan_only(
                    (left_dir if l is not None else right_dir) / name,
                    rel + "/", rows, status,
                )
        elif l.is_dir != r.is_dir:
            rows.append(Row(name, l.is_dir, rel, l, r, Status.TYPE_MISMATCH))
        elif l.is_dir:
            # Always walk the subtree so every folder can be expanded in
            # the UI; identical subtrees are simply collapsed by default.
            child_rows: list[Row] = []
            _compare_dir(left_dir / name, right_dir / name, rel + "/", child_rows, cache)
            status = (Status.SAME if all(child.status is Status.SAME for child in child_rows)
                      else Status.DIFFERS)
            rows.append(Row(name, True, rel, l, r, status))
            rows.extend(child_rows)
        else:
            if l.size == r.size and abs(l.mtime - r.mtime) < MTIME_TOLERANCE:
                status = Status.SAME
            elif files_identical(left_dir / name, l, right_dir / name, r, cache):
                status = Status.SAME
            else:
                status = Status.NEWER_LEFT if l.mtime > r.mtime else Status.NEWER_RIGHT
            rows.append(Row(name, False, rel, l, r, status))


def compare(
    left_dir: str | os.PathLike,
    right_dir: str | os.PathLike,
    hash_cache: HashCache | None = None,
) -> list[Row]:
    """Recursively compare two directories and return rows sorted by path.

    Pass a `HashCache` to reuse digests across repeated comparisons.
    """
    cache = hash_cache if hash_cache is not None else HashCache()
    rows: list[Row] = []
    _compare_dir(Path(left_dir), Path(right_dir), "", rows, cache)
    rows.sort(key=lambda row: row.rel_path.lower())
    return rows


def summarize(rows: list[Row]) -> dict[Status, int]:
    counts: dict[Status, int] = {s: 0 for s in Status}
    for row in rows:
        counts[row.status] += 1
    return counts


def validate_folder(path: str) -> Path:
    """Return a Path if it exists and is a directory, else raise ValueError."""
    p = Path(path)
    if not p.is_dir():
        raise ValueError(f"Not a folder: {path}")
    return p
