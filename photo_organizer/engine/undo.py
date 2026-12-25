"""Undo a live run by replaying its journal in reverse."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .fsops import move_file, unique_dest
from .journal import JournalData, mark_undone, read_journal
from .progress import CancelToken, NullReporter, ProgressEvent, ProgressReporter


@dataclass
class UndoResult:
    journal: Path
    dry_run: bool
    restored: list[tuple[str, str]] = field(default_factory=list)   # (name, restored_to)
    missing: list[str] = field(default_factory=list)                 # moved file no longer at its destination
    changed: list[str] = field(default_factory=list)                 # something else is there now (size differs): left alone
    failed: list[tuple[str, str]] = field(default_factory=list)
    raf_unrecoverable: int = 0
    raf_recycled: int = 0
    dirs_removed: int = 0


def _prune_empty_parents(start: Path, stop_roots: set[Path]) -> int:
    removed = 0
    d = start
    while d not in stop_roots and d.parent != d:
        try:
            if any(d.iterdir()):
                break
            d.rmdir()
            removed += 1
        except OSError:
            break
        d = d.parent
    return removed


def undo_journal(
    journal_path: Path,
    dry_run: bool = False,
    reporter: ProgressReporter | None = None,
    cancel_token: CancelToken | None = None,
) -> UndoResult:
    reporter = reporter or NullReporter()
    cancel_token = cancel_token or CancelToken()
    data: JournalData = read_journal(journal_path)
    result = UndoResult(journal=journal_path, dry_run=dry_run)
    stop_roots = set(data.roots)

    for path, how in data.rafs:
        if how == "recycled":
            result.raf_recycled += 1
        elif how == "deleted":
            result.raf_unrecoverable += 1

    total = len(data.moves)
    reporter.emit(ProgressEvent(stage="Restoring files", kind="info", payload={"total": total}))
    entries = list(zip(data.moves, data.sizes))
    for i, ((kind, src, dst), size) in enumerate(reversed(entries), 1):
        cancel_token.raise_if_cancelled()
        reporter.emit(ProgressEvent(stage="Restoring files", kind="progress", current=i, total=total, item=dst.name))
        try:
            if not dst.exists():
                result.missing.append(str(dst))
                continue
            if size is not None and dst.stat().st_size != size:
                result.changed.append(str(dst))  # not the file we moved; never touch it
                continue
            target = unique_dest(src) if src.exists() else src
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                move_file(dst, target)
                result.dirs_removed += _prune_empty_parents(dst.parent, stop_roots)
            result.restored.append((dst.name, str(target)))
            reporter.emit(ProgressEvent(stage="Restoring files", kind="moved", item=dst.name,
                                        payload={"dest": str(target), "category": "restore"}))
        except Exception as e:  # noqa: BLE001
            result.failed.append((str(dst), str(e)))
            reporter.emit(ProgressEvent(stage="Restoring files", kind="error", item=dst.name, payload={"reason": str(e)}))

    if not dry_run and not result.failed and not result.changed:
        mark_undone(journal_path)
    return result
