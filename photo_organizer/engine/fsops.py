"""Filesystem operations: unique naming, moves, RAF deletion, empty-dir cleanup."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import sys
from pathlib import Path

from .constants import MAX_PATH_WINDOWS, SYSTEM_DIRS
from .progress import CancelToken

DATE_PREFIX_RE_SRC = r"^\d{4}-\d{2}-\d{2}_"


def is_path_too_long(path: Path) -> bool:
    return len(str(path)) >= MAX_PATH_WINDOWS


def is_link_dir(path: str | Path) -> bool:
    """True for symlinked directories and Windows junctions.

    os.walk and rglob both walk *into* junctions, which would let a run move or delete
    files that live outside the folder the user picked.
    """
    try:
        st = os.lstat(path)
    except OSError:
        return False
    # st_reparse_tag works on every supported Python (os.path.isjunction is 3.12+).
    # OneDrive "online only" folders use other tags and are still scanned.
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def walk_real_dirs(root: Path) -> list[Path]:
    """Every real directory under root (not root itself); skips links, system and dot folders."""
    out: list[Path] = []
    for dirpath, dirnames, _files in os.walk(root):
        keep = []
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if d.startswith(".") or d.lower() in SYSTEM_DIRS or is_link_dir(full):
                continue
            keep.append(d)
            out.append(Path(full))
        dirnames[:] = keep
    return out


def unique_dest(dest: Path, taken: set[str] | None = None) -> Path:
    """Return dest, or dest with a _1/_2/... suffix if it already exists.

    ``taken`` holds (normcased) names already promised to other files, so a dry run,
    which creates nothing, predicts the same suffixes a live run will produce.
    """
    def free(p: Path) -> bool:
        return not os.path.lexists(p) and (taken is None or os.path.normcase(str(p)) not in taken)

    cand = dest
    i = 0
    while not free(cand):
        i += 1
        cand = dest.parent / f"{dest.stem}_{i}{dest.suffix}"
    if taken is not None:
        taken.add(os.path.normcase(str(cand)))
    return cand


def move_file(src: Path, dest: Path) -> None:
    """Move one file without ever overwriting, and never leaving a half-written dest.

    Same volume: an atomic rename. Across volumes: copy to "<dest>.partial", verify
    the size, rename into place, then remove the source. A full disk, pulled drive or
    crash leaves the source intact and no file that looks like a complete photo.
    """
    if os.path.lexists(dest):
        raise FileExistsError(f"Destination already exists: {dest}")
    try:
        os.rename(src, dest)
        return
    except OSError as e:
        if not (e.errno == errno.EXDEV or getattr(e, "winerror", None) == 17):
            raise

    partial = dest.with_name(dest.name + ".partial")
    try:
        shutil.copy2(src, partial)
        if partial.stat().st_size != src.stat().st_size:
            raise OSError(f"Copy of {src.name} is incomplete")
        os.rename(partial, dest)
    except BaseException:
        _discard(partial)
        raise
    try:
        try:
            os.unlink(src)
        except PermissionError:
            os.chmod(src, stat.S_IWRITE)  # read-only source file
            os.unlink(src)
    except OSError:
        _discard(dest)  # keep exactly one copy: the original
        raise


def _discard(path: Path) -> None:
    try:
        if os.path.lexists(path):
            os.chmod(path, stat.S_IWRITE)
            os.unlink(path)
    except OSError:
        pass


def safe_move(src: Path, dest: Path, dry_run: bool, taken: set[str] | None = None) -> Path:
    """Move src to a unique path under dest's parent, creating dirs as needed.

    Returns the final destination path (post de-collision). No-op filesystem
    change when dry_run is True.
    """
    final = unique_dest(dest, taken if dry_run else None)
    if not dry_run:
        final.parent.mkdir(parents=True, exist_ok=True)
        move_file(src, final)
    return final


RAF_ACTIONS = ("hold", "delete", "recycle", "keep")  # "hold" (move aside) is done by the pipelines


def send_to_recycle_bin(path: Path) -> None:
    """Move a file to the Windows Recycle Bin (recoverable). Raises OSError on failure."""
    if sys.platform != "win32":
        raise OSError("Recycle Bin is only supported on Windows")

    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1  # Win32 SDK packs this struct on 32-bit only
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    FOF_WANTNUKEWARNING, DRIVE_FIXED = 0x4000, 3

    # Network/removable drives have no Recycle Bin: the shell would delete permanently
    # without asking. Refuse instead, so the file is reported as failed and kept.
    full = path.resolve()
    if ctypes.windll.kernel32.GetDriveTypeW(str(Path(full.anchor))) != DRIVE_FIXED:
        raise OSError("Recycle Bin is not available on this drive (not a fixed local disk)")

    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = str(full) + "\0"  # list is double-null terminated
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted or path.exists():
        raise OSError(f"Could not move to Recycle Bin (code {rc})")


def delete_raf(path: Path, dry_run: bool, action: str = "delete") -> None:
    """Remove a RAF file according to ``action`` ('delete', 'recycle'). 'keep' is a no-op."""
    if dry_run or action in ("keep", "hold"):
        return
    if action == "recycle":
        send_to_recycle_bin(path)
    else:
        path.unlink()


def remove_empty_dirs(
    root: Path,
    protected: set[Path],
    dry_run: bool,
    cancel: CancelToken | None = None,
    gone: set[str] | None = None,
) -> list[Path]:
    """Bottom-up removal of empty directories under root, skipping `protected`.

    Returns the list of directories removed (or that would be removed, in
    dry-run mode). ``gone`` lists (normcased) files a dry run would have moved or
    deleted, so the preview counts the folders that will really end up empty.
    """
    removed: list[Path] = []
    all_dirs = sorted(walk_real_dirs(root), key=lambda d: len(d.parts), reverse=True)
    would_remove: set[str] = set(gone or ())
    for d in all_dirs:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if d in protected:
            continue
        try:
            if all(os.path.normcase(str(c)) in would_remove for c in d.iterdir()):
                if not dry_run:
                    d.rmdir()
                would_remove.add(os.path.normcase(str(d)))
                removed.append(d)
        except OSError:
            pass
    return removed
