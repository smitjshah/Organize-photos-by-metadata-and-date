"""Ongoing-use pipeline: sort a flat SOURCE folder into FUJI/PHOTOS destinations.

Callback-driven refactor of sort_photos.py's process(). No printing; all
progress goes through a ProgressReporter so both the CLI wrapper and the GUI
can drive this the same way.
"""

from __future__ import annotations

import re
from pathlib import Path

from .constants import RAF_HOLD_DIR, PHOTO_EXTS, RAF_EXT, is_junk_file
from .dedup import build_size_index, find_duplicate
from .fsops import RAF_ACTIONS, delete_raf, safe_move
from .journal import JournalError, JournalWriter, NullJournal
from .metadata import get_metadata, is_fuji, is_suspicious_date
from .progress import CancelToken, NullReporter, PipelineCancelled, ProgressEvent, ProgressReporter, scan_event
from .report import PlanItem, SortRunResult, build_sort_report, write_report

_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_")
_RAF_HOW = {"delete": "deleted", "recycle": "recycled"}
_BIG_FILE = 64 * 1024 * 1024


def process(
    source: Path,
    fuji_dest: Path,
    photos_dest: Path,
    dry_run: bool,
    report_path: Path,
    reporter: ProgressReporter | None = None,
    cancel_token: CancelToken | None = None,
    raf_action: str = "hold",
    journal_path: Path | None = None,
) -> SortRunResult:
    reporter = reporter or NullReporter()
    cancel_token = cancel_token or CancelToken()
    if raf_action not in RAF_ACTIONS:
        raise ValueError(f"raf_action must be one of {RAF_ACTIONS}, got {raf_action!r}")

    # Resolve once so exclusion/containment checks compare real locations, not spellings.
    source, fuji_dest, photos_dest = source.resolve(), fuji_dest.resolve(), photos_dest.resolve()
    result = SortRunResult(dry_run=dry_run, source=source, fuji_dest=fuji_dest, photos_dest=photos_dest, raf_action=raf_action)

    journal = (
        JournalWriter(journal_path, "sort", [source, fuji_dest, photos_dest])
        if (journal_path is not None and not dry_run)
        else NullJournal()
    )
    if not dry_run:
        result.journal_path = journal.path

    try:
        _run(source, fuji_dest, photos_dest, dry_run, report_path, reporter, cancel_token, raf_action, journal, result)
    finally:
        journal.close()
        if result.journal_path is not None and not Path(result.journal_path).exists():
            result.journal_path = None  # empty journals are removed on close
    return result


def _run(source, fuji_dest, photos_dest, dry_run, report_path, reporter, cancel_token, raf_action, journal, result) -> None:
    # Step 1 — scan source (flat, non-recursive)
    reporter.emit(ProgressEvent(stage="Scanning source", kind="info"))
    source_files = [f for f in source.iterdir() if f.is_file() and not is_junk_file(f.name)]
    raf_files = [f for f in source_files if f.suffix.lower() == RAF_EXT]
    photo_files = [
        f for f in source_files if f.suffix.lower() in PHOTO_EXTS and f.suffix.lower() != RAF_EXT
    ]
    reporter.emit(ProgressEvent(
        stage="Scanning source", kind="info",
        payload={"raf": len(raf_files), "photos": len(photo_files)},
    ))

    # Step 2 — handle RAF files
    taken: set[str] = set()  # names a dry run has already promised
    total_raf = len(raf_files)
    for i, f in enumerate(raf_files, 1):
        cancel_token.raise_if_cancelled()
        stage = "Handling RAF files"
        reporter.emit(ProgressEvent(stage=stage, kind="progress", current=i, total=total_raf, item=f.name))
        if raf_action == "keep":
            continue
        try:
            held = ""
            if raf_action == "hold":
                moved_to = safe_move(f, source / RAF_HOLD_DIR / f.name, dry_run, taken)
                held = str(moved_to)
                if not dry_run:
                    journal.record_move("raf", f, moved_to)  # a move, so Undo restores it
            else:
                delete_raf(f, dry_run, raf_action)
                if not dry_run:
                    journal.record_raf(f, _RAF_HOW[raf_action])
            result.raf_deleted.append(f.name)
            result.plan.append(PlanItem("raf", f.name, str(f), held, note=raf_action))
            reporter.emit(ProgressEvent(stage=stage, kind="raf_deleted", item=f.name))
        except OSError as e:
            result.raf_failed.append((f.name, str(e)))
            result.plan.append(PlanItem("error", f.name, str(f), "", note=str(e), attention=True))
            reporter.emit(ProgressEvent(stage=stage, kind="raf_failed", item=f.name, payload={"reason": str(e)}))

    # Step 3 — index destinations (size-based, fast). The source folder is excluded
    # in case it lives inside a destination, otherwise every file would "duplicate" itself.
    exclude = (source,)

    def _index(label: str, root: Path) -> dict[int, list[Path]]:
        stage = f"Indexing {label} destination"
        reporter.emit(ProgressEvent(stage=stage, kind="info", item=str(root)))
        return build_size_index(
            root,
            on_progress=lambda n, where: reporter.emit(scan_event(stage, n, str(where))),
            cancel=cancel_token,
            exclude=exclude,
        )

    fuji_size_idx = _index("Fuji", fuji_dest)
    photos_size_idx = _index("Photos", photos_dest)

    # Steps 4-5 — route, rename, move
    review_dir = source / "review"
    fuji_new_dirs: set[str] = set()
    photos_new_dirs: set[str] = set()
    hash_cache: dict[Path, str] = {}
    # In a dry run files never actually land at their destination, so remember
    # where each "would-be" file really lives to hash it and to report where it would go.
    planned: dict[Path, Path] = {}

    stage = "Routing files"
    total = len(photo_files)
    for i, src_file in enumerate(photo_files, 1):
        cancel_token.raise_if_cancelled()
        reporter.emit(ProgressEvent(stage=stage, kind="progress", current=i, total=total, item=src_file.name))

        try:
            dt, date_src, make = get_metadata(src_file)
            fuji = is_fuji(make)
            dest_root = fuji_dest if fuji else photos_dest
            size_idx = fuji_size_idx if fuji else photos_size_idx

            date_prefix = dt.strftime("%Y-%m-%d")
            new_name = src_file.name if _DATE_PREFIX_RE.match(src_file.name) else f"{date_prefix}_{src_file.name}"

            yy, mm = dt.strftime("%Y"), dt.strftime("%m")
            dest_dir = dest_root / yy / mm
            dest_path = dest_dir / new_name

            try:
                st_size = src_file.stat().st_size
            except OSError:
                st_size = 0
            if st_size >= _BIG_FILE and size_idx.get(st_size):
                reporter.emit(ProgressEvent(stage=stage, kind="hashing", item=src_file.name))

            matched = find_duplicate(src_file, size_idx, cancel=cancel_token, hash_cache=hash_cache)
            if matched:
                dup_dest = safe_move(src_file, review_dir / src_file.name, dry_run, taken)
                if not dry_run:
                    journal.record_move("duplicate", src_file, dup_dest)
                shown = str(planned.get(matched, matched))
                result.duplicates.append((src_file.name, shown))
                result.plan.append(PlanItem("duplicate", src_file.name, str(src_file), str(dup_dest), date_src, f"matches {shown}"))
                reporter.emit(ProgressEvent(
                    stage=stage, kind="duplicate", item=src_file.name,
                    payload={"matched": shown},
                ))
                continue

            final = safe_move(src_file, dest_path, dry_run, taken)
            if not dry_run:
                journal.record_move("routed", src_file, final)

            try:
                loc = src_file if dry_run else final
                size_idx.setdefault(loc.stat().st_size, []).append(loc)
                if dry_run:
                    planned[loc] = final
            except OSError:
                pass

            record = (src_file.name, str(src_file), str(final))
            category = "fuji" if fuji else "photos"
            if fuji:
                result.fuji_moved.append(record)
                fuji_new_dirs.add(str(dest_dir))
            else:
                result.photos_moved.append(record)
                photos_new_dirs.add(str(dest_dir))

            flagged = is_suspicious_date(dt, date_src, src_file)
            fallback = date_src == "filesystem"
            if fallback:
                (result.fuji_fallback if fuji else result.photos_fallback).append((src_file.name, str(final)))
            if flagged:
                result.flagged_dates.append((src_file.name, str(final), dt.strftime("%Y-%m-%d")))
                reporter.emit(ProgressEvent(stage=stage, kind="flagged_date", item=src_file.name, payload={"dest": str(final)}))

            note = "implausible date" if flagged else ("filesystem date" if fallback else "")
            result.plan.append(PlanItem(category, src_file.name, str(src_file), str(final), date_src, note, attention=flagged or fallback))
            reporter.emit(ProgressEvent(
                stage=stage, kind="moved", item=src_file.name,
                payload={"dest": str(final), "category": category, "date_source": date_src},
            ))

        except (PipelineCancelled, JournalError):
            raise
        except Exception as e:
            result.errors.append((src_file.name, str(e)))
            result.plan.append(PlanItem("error", src_file.name, str(src_file), "", note=str(e), attention=True))
            reporter.emit(ProgressEvent(stage=stage, kind="error", item=src_file.name, payload={"reason": str(e)}))

    result.fuji_new_dirs = sorted(fuji_new_dirs)
    result.photos_new_dirs = sorted(photos_new_dirs)

    # Step 6 — verify source is clear
    remaining = [
        f for f in source.iterdir()
        if (f.is_file() and f != report_path.resolve() and not (raf_action == "keep" and f.suffix.lower() == RAF_EXT))
        or (f.is_dir() and f.name.lower() not in ("review", RAF_HOLD_DIR.lower()))
    ]
    if not dry_run:
        result.source_leftovers = [str(f) for f in remaining]

    reporter.emit(ProgressEvent(stage="Verifying source", kind="info", payload={"remaining": len(remaining)}))

    # Save report
    reporter.emit(ProgressEvent(stage="Writing report", kind="info"))
    result.report_error = write_report(report_path, build_sort_report(result))

