"""Recursive file collection for the "sort from scratch" (organize) flow."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

from .constants import PHOTO_EXTS, RAF_EXT, SKIP_TOP, SYSTEM_DIRS, RAF_HOLD_DIR, is_junk_file
from .fsops import is_link_dir
from .progress import CancelToken

_TICK = 200


def collect(
    root: Path,
    on_progress: Callable[[int, Path], None] | None = None,
    cancel: CancelToken | None = None,
) -> tuple[list[Path], list[Path]]:
    """Return (raf_files, photo_files) under root.

    Skips SKIP_TOP directories (review/, fuji/, .claude/) and any top-level
    YYYY directory, since those are already-processed destinations.
    ``on_progress(files_found, current_dir)`` is called every few hundred files.
    """
    raf_files: list[Path] = []
    photo_files: list[Path] = []
    found = 0
    last_reported = 0

    for dirpath, dirnames, filenames in os.walk(root):
        if cancel is not None:
            cancel.raise_if_cancelled()
        rel_parts = Path(dirpath).relative_to(root).parts

        if rel_parts and rel_parts[0].lower() in SKIP_TOP:
            dirnames.clear()
            continue

        if rel_parts and re.fullmatch(r"\d{4}", rel_parts[0]):
            dirnames.clear()
            continue

        # Also prune at the root level so os.walk never even lists these trees.
        if not rel_parts:
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in SKIP_TOP and not re.fullmatch(r"\d{4}", d)
            ]

        # Never follow junctions/symlinks out of the chosen folder, or enter system folders.
        dirnames[:] = [
            d for d in dirnames
            if d.lower() not in SYSTEM_DIRS and d.lower() != RAF_HOLD_DIR.lower()  # held RAFs: any depth
            and not is_link_dir(os.path.join(dirpath, d))
        ]

        for fname in filenames:
            if is_junk_file(fname):
                continue
            fpath = Path(dirpath) / fname
            ext = fpath.suffix.lower()
            if ext == RAF_EXT:
                raf_files.append(fpath)
                found += 1
            elif ext in PHOTO_EXTS:
                photo_files.append(fpath)
                found += 1
            if on_progress is not None and found - last_reported >= _TICK:
                last_reported = found
                on_progress(found, Path(dirpath))

    if on_progress is not None:
        on_progress(found, root)
    return raf_files, photo_files
