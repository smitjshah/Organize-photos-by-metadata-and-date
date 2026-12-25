"""Duplicate detection helpers.

Two strategies are used by the two flows:
  - sort_pipeline: size-first index against an existing destination tree,
    MD5 only computed on a size collision (fast for 80k+ existing files).
  - organize_pipeline: size-first as well -- a file is only hashed once another
    already-processed file shares its exact byte size.

All long loops accept an optional ``cancel`` token and ``on_progress`` callback
so the GUI can show live counts and cancel promptly instead of looking frozen.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Callable

from .constants import SYSTEM_DIRS
from .progress import CancelToken

ScanCallback = Callable[[int, Path], None]

_SCAN_TICK = 200  # report every N files found


def md5(path: Path, bs: int = 1 << 20, cancel: CancelToken | None = None) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(bs):
            if cancel is not None:
                cancel.raise_if_cancelled()
            h.update(chunk)
    return h.hexdigest()


def _is_excluded(path: Path, exclude: tuple[Path, ...]) -> bool:
    for ex in exclude:
        try:
            if path == ex or path.is_relative_to(ex):
                return True
        except ValueError:
            pass
    return False


def build_size_index(
    dest_root: Path,
    on_progress: ScanCallback | None = None,
    cancel: CancelToken | None = None,
    exclude: tuple[Path, ...] = (),
) -> dict[int, list[Path]]:
    """Build {file_size_bytes: [Path, ...]} for dest_root using only directory metadata.

    ``exclude`` directories are not descended into (used to keep the SOURCE
    folder out of a destination index when it lives inside that destination).
    """
    index: dict[int, list[Path]] = {}
    if not dest_root.exists():
        return index

    count = 0
    stack = [dest_root]
    while stack:
        if cancel is not None:
            cancel.raise_if_cancelled()
        current = stack.pop()
        try:
            it = os.scandir(current)
        except OSError:
            continue
        with it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() in SYSTEM_DIRS:
                            continue
                        p = Path(entry.path)
                        if not _is_excluded(p, exclude):
                            stack.append(p)
                    elif entry.is_file(follow_symlinks=False) and not entry.name.endswith(".partial"):
                        index.setdefault(entry.stat().st_size, []).append(Path(entry.path))
                        count += 1
                        if on_progress is not None and count % _SCAN_TICK == 0:
                            on_progress(count, current)
                except OSError:
                    pass
    if on_progress is not None:
        on_progress(count, dest_root)
    return index


def cached_md5(path: Path, cache: dict[Path, str] | None, cancel: CancelToken | None = None) -> str:
    if cache is None:
        return md5(path, cancel=cancel)
    h = cache.get(path)
    if h is None:
        h = md5(path, cancel=cancel)
        cache[path] = h
    return h


def find_duplicate(
    src: Path,
    size_index: dict[int, list[Path]],
    cancel: CancelToken | None = None,
    hash_cache: dict[Path, str] | None = None,
) -> Path | None:
    """Return the matching destination Path if src is a duplicate, else None.

    MD5 is only computed when a size collision exists against the index.
    ``hash_cache`` memoizes candidate hashes so a popular size bucket is not
    re-hashed for every new source file.
    """
    try:
        sz = src.stat().st_size
    except OSError:
        return None
    candidates = size_index.get(sz, [])
    if not candidates:
        return None
    try:
        src_hash = cached_md5(src, hash_cache, cancel)
    except OSError:
        return None
    for cand in candidates:
        if cand == src:
            continue
        try:
            # samefile: one file reachable by two spellings (junction, mapped drive,
            # subst) must never count as a duplicate of itself.
            if cached_md5(cand, hash_cache, cancel) == src_hash and not os.path.samefile(cand, src):
                return cand
        except OSError:
            pass
    return None
