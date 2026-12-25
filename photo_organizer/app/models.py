"""GUI-facing view models built up incrementally from ProgressEvent streams."""

from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field

from photo_organizer.engine.progress import ProgressEvent


@dataclass
class RunCounts:
    """Running tallies the GUI shows live while a pipeline is in progress.

    The worker thread mutates one instance; the GUI only ever receives
    ``snapshot()`` copies so it never reads a half-updated object.
    """

    current: int = 0
    total: int = 0
    stage: str = ""
    last_item: str = ""
    message: str = ""            # status text for phases without a numeric total
    indeterminate: bool = True   # True until a stage reports a real i/total
    scan_count: int = 0          # live "files found" counter during scan/index

    fuji_moved: int = 0
    photos_moved: int = 0
    raf_deleted: int = 0
    raf_failed: int = 0
    duplicates: int = 0
    flagged_dates: int = 0
    errors: int = 0
    dirs_removed: int = 0
    found_raf: int = 0
    found_photos: int = 0
    restored: int = 0

    phases: list[str] = field(default_factory=list)  # stages seen, in order
    recent_log: list[str] = field(default_factory=list)
    log_total: int = 0           # monotonic count of log lines ever appended

    stage_started: float = field(default_factory=time.monotonic)
    stage_start_current: int = 0
    last_activity: float = field(default_factory=time.monotonic)

    # ---- derived ----
    def rate(self) -> float:
        """Items/second within the current determinate stage (0 when unknown)."""
        elapsed = time.monotonic() - self.stage_started
        done = self.current - self.stage_start_current
        return done / elapsed if elapsed > 0.5 and done > 0 else 0.0

    def eta_seconds(self) -> float | None:
        r = self.rate()
        if r <= 0 or self.total <= 0 or self.current >= self.total:
            return None
        return (self.total - self.current) / r

    def snapshot(self) -> "RunCounts":
        snap = copy.copy(self)
        snap.recent_log = list(self.recent_log)
        snap.phases = list(self.phases)
        return snap

    # ---- updates ----
    def _enter_stage(self, stage: str) -> None:
        if stage == "Done":
            # Terminal marker: keep the last counters so the bar can finish at 100%.
            self.stage = stage
            self.indeterminate = False
            if stage not in self.phases:
                self.phases.append(stage)
            return
        if stage != self.stage:
            self.stage = stage
            self.stage_started = time.monotonic()
            self.stage_start_current = 0
            self.current = 0
            self.total = 0
            self.indeterminate = True
            self.scan_count = 0
            self.message = ""
            self.last_item = ""
            if stage not in self.phases:
                self.phases.append(stage)

    def update(self, event: ProgressEvent, max_log: int = 200) -> None:
        self.last_activity = time.monotonic()
        kind = event.kind

        if kind == "progress":
            self._enter_stage(event.stage)
            if self.indeterminate:
                self.stage_started = time.monotonic()
                self.stage_start_current = max(event.current - 1, 0)
            self.indeterminate = False
            self.current, self.total = event.current, event.total
            if event.item:
                self.last_item = event.item
            return

        if kind == "info":
            self._enter_stage(event.stage)
            self.message = event.item or self.message
            if "raf" in event.payload:
                self.found_raf = event.payload["raf"]
            if "photos" in event.payload:
                self.found_photos = event.payload["photos"]
            return

        if kind == "scan":
            self._enter_stage(event.stage)
            self.scan_count = event.current
            self.message = event.item or ""
            return

        if kind == "hashing":
            self.message = f"Hashing large file: {event.item}"
            self._log(f"[HASH] {event.item} (large file — this can take a moment)", max_log)
            return

        if kind == "moved":
            category = event.payload.get("category")
            if category == "fuji":
                self.fuji_moved += 1
            elif category == "restore":
                self.restored += 1
            else:
                self.photos_moved += 1
            tag = {"fuji": "FUJI", "restore": "BACK"}.get(category, "PHOT")
            self._log(f"[{tag}] {event.item} -> {event.payload.get('dest', '')}", max_log)
        elif kind == "duplicate":
            self.duplicates += 1
            self._log(f"[DUP] {event.item} matches {event.payload.get('matched', '')}", max_log)
        elif kind == "raf_deleted":
            self.raf_deleted += 1
        elif kind == "raf_failed":
            self.raf_failed += 1
            self._log(f"[RAF ERR] {event.item}: {event.payload.get('reason', '')}", max_log)
        elif kind == "flagged_date":
            self.flagged_dates += 1
            self._log(f"[FLAGGED DATE] {event.item}", max_log)
        elif kind == "error":
            self.errors += 1
            self._log(f"[ERR] {event.item}: {event.payload.get('reason', '')}", max_log)
        elif kind == "dir_removed":
            self.dirs_removed += 1

    def _log(self, line: str, max_log: int) -> None:
        self.recent_log.append(line)
        self.log_total += 1
        if len(self.recent_log) > max_log:
            del self.recent_log[: len(self.recent_log) - max_log]
