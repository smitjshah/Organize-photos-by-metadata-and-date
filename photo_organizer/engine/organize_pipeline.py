"""One-time bulk pipeline: reorganize an entire existing ROOT tree.

Callback-driven refactor of organize_v2.py's main(). All previously
hardcoded module-level config (ROOT, FUJI_ROOT, REVIEW, DRY_RUN) is now
passed in as parameters.

Bug fix vs. the original script: the duplicate-detection branch used to
call is_fuji(None) (always False) to decide whether a duplicate belonged
in the fuji or "other" report bucket, because metadata wasn't looked up
until after the dedup check. This version reads metadata first, so
duplicates are attributed correctly.

Performance: a file is only hashed when another already-processed file has
exactly the same byte size (size-first, like sort_pipeline) instead of
hashing every file in the library.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .collect import collect
from .constants import RAF_HOLD_DIR
from .dedup import cached_md5
from .fsops import RAF_ACTIONS, delete_raf, remove_empty_dirs, safe_move
from .journal import JournalError, JournalWriter, NullJournal
from .metadata import get_metadata, is_fuji, is_suspicious_date
from .progress import CancelToken, NullReporter, PipelineCancelled, ProgressEvent, ProgressReporter, scan_event
from .report import OrganizeRunResult, PlanItem, build_organize_report, write_report

_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_")
_RAF_HOW = {"delete": "deleted", "recycle": "recycled"}
_BIG_FILE = 64 * 1024 * 1024


def process(
    root: Path,
    fuji_root: Path,
    review: Path,
    report_path: Path,
    dry_run: bool,
    reporter: ProgressReporter | None = None,
    cancel_token: CancelToken | None = None,
    raf_action: str = "hold",
    journal_path: Path | None = None,
) -> OrganizeRunResult:
    reporter = reporter or NullReporter()
    cancel_token = cancel_token or CancelToken()
    if raf_action not in RAF_ACTIONS:
        raise ValueError(f"raf_action must be one of {RAF_ACTIONS}, got {raf_action!r}")

    root, fuji_root, review = root.resolve(), fuji_root.resolve(), review.resolve()
    result = OrganizeRunResult(dry_run=dry_run, root=root, raf_action=raf_action)

    journal = (
        JournalWriter(journal_path, "organize", [root])
        if (journal_path is not None and not dry_run)
        else NullJournal()
    )
    if not dry_run:
        result.journal_path = journal.path

    try:
        _run(root, fuji_root, review, report_path, dry_run, reporter, cancel_token, raf_action, journal, result)
    finally:
        journal.close()
        if result.journal_path is not None and not Path(result.journal_path).exists():
            result.journal_path = None  # empty journals are removed on close
    return result


def _run(root, fuji_root, review, report_path, dry_run, reporter, cancel_token, raf_action, journal, result) -> None:
    if not dry_run:
        review.mkdir(parents=True, exist_ok=True)

    # Collect (live counter -- this walk can take minutes on a big library)
    scan_stage = "Scanning root"
    reporter.emit(ProgressEvent(stage=scan_stage, kind="info", item=str(root)))
    raf_list, photos = collect(
        root,
        on_progress=lambda n, where: reporter.emit(scan_event(scan_stage, n, str(where))),
        cancel=cancel_token,
    )
    reporter.emit(ProgressEvent(stage=scan_stage, kind="info", payload={"raf": len(raf_list), "photos": len(photos)}))

    # RAF handling
    raf_stage = "Handling RAF files"
    taken: set[str] = set()  # names a dry run has already promised
    total_raf = len(raf_list)
    for i, f in enumerate(raf_list, 1):
        cancel_token.raise_if_cancelled()
        reporter.emit(ProgressEvent(stage=raf_stage, kind="progress", current=i, total=total_raf, item=f.name))
        if raf_action == "keep":
            continue
        rel = str(f.relative_to(root))
        try:
            held = ""
            if raf_action == "hold":
                moved_to = safe_move(f, root / RAF_HOLD_DIR / f.name, dry_run, taken)
                held = str(moved_to)
                if not dry_run:
                    journal.record_move("raf", f, moved_to)  # a move, so Undo restores it
            else:
                delete_raf(f, dry_run, raf_action)
                if not dry_run:
                    journal.record_raf(f, _RAF_HOW[raf_action])
            result.raf_deleted.append(rel)
            result.plan.append(PlanItem("raf", f.name, str(f), held, note=raf_action))
            reporter.emit(ProgressEvent(stage=raf_stage, kind="raf_deleted", item=f.name))
        except OSError as e:
            result.raf_failed.append((rel, str(e)))
            result.plan.append(PlanItem("error", f.name, str(f), "", note=str(e), attention=True))
            reporter.emit(ProgressEvent(stage=raf_stage, kind="raf_failed", item=f.name, payload={"reason": str(e)}))

    # Route, rename, dedup
    stage = "Routing files"
    total = len(photos)
    # size -> [(where the bytes live right now, where they end up)]
    by_size: dict[int, list[tuple[Path, Path]]] = {}
    hash_cache: dict[Path, str] = {}
    gone: set[str] = {os.path.normcase(str(f)) for f in raf_list} if raf_action != "keep" else set()

    for i, src in enumerate(photos, 1):
        cancel_token.raise_if_cancelled()
        reporter.emit(ProgressEvent(stage=stage, kind="progress", current=i, total=total, item=src.name))

        try:
            dt, date_src, make = get_metadata(src)
            fuji = is_fuji(make)
            size = src.stat().st_size

            dup_of: Path | None = None
            candidates = by_size.get(size)
            if candidates:
                if size >= _BIG_FILE:
                    reporter.emit(ProgressEvent(stage=stage, kind="hashing", item=src.name))
                src_hash = cached_md5(src, hash_cache, cancel_token)
                for loc, final_path in candidates:
                    if cached_md5(loc, hash_cache, cancel_token) == src_hash:
                        dup_of = final_path
                        break

            if dup_of is not None:
                dst = safe_move(src, review / src.name, dry_run, taken)
                gone.add(os.path.normcase(str(src)))
                if not dry_run:
                    journal.record_move("duplicate", src, dst)
                entry = (src.name, str(dst.relative_to(root)) if not dry_run else str(dst))
                (result.fuji_dup if fuji else result.other_dup).append(entry)
                result.plan.append(PlanItem("duplicate", src.name, str(src), str(dst), date_src, f"matches {dup_of}"))
                reporter.emit(ProgressEvent(stage=stage, kind="duplicate", item=src.name, payload={"matched": str(dup_of)}))
                continue

            prefix = dt.strftime("%Y-%m-%d")
            new_name = src.name if _DATE_PREFIX_RE.match(src.name) else f"{prefix}_{src.name}"

            yy, mm = dt.strftime("%Y"), dt.strftime("%m")
            dst = (fuji_root if fuji else root) / yy / mm / new_name

            final = safe_move(src, dst, dry_run, taken)
            gone.add(os.path.normcase(str(src)))
            if not dry_run:
                journal.record_move("routed", src, final)
                if src in hash_cache:
                    hash_cache[final] = hash_cache[src]
            loc = src if dry_run else final
            by_size.setdefault(size, []).append((loc, final))

            fallback = date_src == "filesystem"
            rel = str(final.relative_to(root)) if final.is_relative_to(root) else str(final)
            record = (src.name, rel)

            if fuji:
                (result.fuji_fallback if fallback else result.fuji_ok).append(record)
            else:
                (result.other_fallback if fallback else result.other_ok).append(record)

            flagged = is_suspicious_date(dt, date_src, src)
            if flagged:
                result.flagged_dates.append((src.name, rel, dt.strftime("%Y-%m-%d")))
                reporter.emit(ProgressEvent(stage=stage, kind="flagged_date", item=src.name, payload={"dest": rel}))

            note = "implausible date" if flagged else ("filesystem date" if fallback else "")
            result.plan.append(PlanItem("fuji" if fuji else "photos", src.name, str(src), str(final), date_src, note, attention=flagged or fallback))
            reporter.emit(ProgressEvent(
                stage=stage, kind="moved", item=src.name,
                payload={"dest": rel, "category": "fuji" if fuji else "other", "date_source": date_src},
            ))

        except (PipelineCancelled, JournalError):
            raise
        except Exception as e:
            result.errors.append((str(src), str(e)))
            result.plan.append(PlanItem("error", src.name, str(src), "", note=str(e), attention=True))
            reporter.emit(ProgressEvent(stage=stage, kind="error", item=src.name, payload={"reason": str(e)}))

    # Empty folder cleanup
    reporter.emit(ProgressEvent(stage="Removing empty folders", kind="info"))
    protected = {review, fuji_root}
    removed = remove_empty_dirs(root, protected, dry_run, cancel_token, gone if dry_run else None)
    result.removed_dirs = [str(d.relative_to(root)) for d in removed]
    for d in removed:
        reporter.emit(ProgressEvent(stage="Removing empty folders", kind="dir_removed", item=str(d.relative_to(root))))

    # Save report
    reporter.emit(ProgressEvent(stage="Writing report", kind="info"))
    result.report_error = write_report(report_path, build_organize_report(result))
