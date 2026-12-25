"""Live progress panel: stage stepper, determinate/indeterminate bar, status line,
elapsed + ETA, stat tiles and a collapsible activity log.

Designed so the user can always tell the app is alive: scanning/indexing show a
live "N files found" counter and the current folder, and a once-a-second timer
keeps elapsed time ticking (and flags a long quiet spell) even while one very
large file is being hashed and no events arrive.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, IndeterminateProgressBar, ListWidget, ProgressBar,
    StrongBodyLabel, TransparentPushButton, FluentIcon,
)

from photo_organizer.app.models import RunCounts
from photo_organizer.app.widgets.ui_kit import (
    AMBER, MUTED, RED, StageStepper, StatTile, fmt_duration, set_color, set_font,
)
from photo_organizer.engine.progress import ProgressEvent

SORT_STEPS = [
    ("Scan", ("Scanning source",)),
    ("RAF", ("Handling RAF files",)),
    ("Index", ("Indexing Fuji destination", "Indexing Photos destination")),
    ("Sort", ("Routing files",)),
    ("Finish", ("Verifying source", "Writing report")),
]
SCRATCH_STEPS = [
    ("Scan", ("Scanning root",)),
    ("RAF", ("Handling RAF files",)),
    ("Sort", ("Routing files",)),
    ("Cleanup", ("Removing empty folders",)),
    ("Finish", ("Writing report",)),
]
UNDO_STEPS = [("Restore", ("Restoring files",))]

_QUIET_AFTER_SECONDS = 8
_MAX_LOG_ROWS = 200


class ProgressView(QWidget):
    def __init__(self, steps=None, tiles: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self.stage_title = StrongBodyLabel("")
        set_font(self.stage_title, 18, True)
        self.elapsed_label = BodyLabel("")
        set_color(self.elapsed_label, MUTED)
        head = QHBoxLayout()
        head.addWidget(self.stage_title, 1)
        head.addWidget(self.elapsed_label, 0, Qt.AlignmentFlag.AlignRight)

        self.stepper = StageStepper()
        self.stepper.set_steps(steps or SORT_STEPS)

        self.progress_bar = ProgressBar()
        self.progress_bar.setRange(0, 100)
        self.busy_bar = IndeterminateProgressBar(start=False)
        self.busy_bar.hide()

        self.status_label = BodyLabel("")
        self.status_label.setWordWrap(False)
        self.rate_label = CaptionLabel("")
        set_color(self.rate_label, MUTED)
        status_row = QHBoxLayout()
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self.rate_label, 0, Qt.AlignmentFlag.AlignRight)

        self.tile_fuji = StatTile("Fuji")
        self.tile_photos = StatTile("Photos")
        self.tile_dups = StatTile("Duplicates", AMBER)
        self.tile_flagged = StatTile("Flagged dates", AMBER)
        self.tile_raf = StatTile("RAF handled")
        self.tile_errors = StatTile("Errors", RED)
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(10)
        self._tiles = [self.tile_fuji, self.tile_photos, self.tile_dups, self.tile_flagged, self.tile_raf, self.tile_errors]
        for t in self._tiles:
            tiles_row.addWidget(t, 1)
        self._tiles_container = QWidget()
        self._tiles_container.setLayout(tiles_row)
        tiles_row.setContentsMargins(0, 0, 0, 0)
        self._tiles_container.setVisible(tiles)

        self.log_toggle = TransparentPushButton(FluentIcon.DOCUMENT, "Activity log")
        self.log_toggle.clicked.connect(self._toggle_log)
        self.log_list = ListWidget()
        self.log_list.setMinimumHeight(110)
        self.log_list.setMaximumHeight(200)
        self.log_list.setVisible(False)
        self._log_seen = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addLayout(head)
        layout.addWidget(self.stepper)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.busy_bar)
        layout.addLayout(status_row)
        layout.addWidget(self._tiles_container)
        layout.addWidget(self.log_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.log_list, 1)

        self._started: float | None = None
        self._last_counts: RunCounts | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)

        self.reset()

    # ---- lifecycle ----
    def set_steps(self, steps) -> None:
        self.stepper.set_steps(steps)

    def reset(self) -> None:
        self._timer.stop()
        self._started = None
        self._last_counts = None
        self._log_seen = 0
        self.stage_title.setText("Ready")
        self.elapsed_label.setText("")
        self.status_label.setText("Choose your folders, then start with a Dry Run.")
        self.rate_label.setText("")
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self._set_busy(False)
        self.log_list.clear()
        self.stepper.update_state("")
        for t in self._tiles:
            t.set_value(0)

    def begin(self) -> None:
        """Call right before the worker starts: the user sees activity immediately."""
        self.reset()
        self._started = time.monotonic()
        self.stage_title.setText("Starting…")
        self.status_label.setText("Preparing…")
        self._set_busy(True)
        self._timer.start()

    def end(self, title: str, status: str = "", success: bool = False) -> None:
        """Finish (success, cancel or failure): stop timers and freeze elapsed time."""
        self._timer.stop()
        self._set_busy(False)
        if success:
            self.progress_bar.setValue(100)
            self.stepper.update_state("Done")
        self.stage_title.setText(title)
        if status:
            self.status_label.setText(status)
        self.rate_label.setText("")
        self._update_elapsed()

    # ---- updates ----
    def _set_busy(self, busy: bool) -> None:
        self.busy_bar.setVisible(busy)
        self.progress_bar.setVisible(not busy)
        if busy:
            self.busy_bar.start()
        else:
            self.busy_bar.stop()

    def update_from_event(self, event: ProgressEvent, counts: RunCounts) -> None:
        self._last_counts = counts
        self._render(counts)

    def _render(self, counts: RunCounts) -> None:
        done = counts.stage == "Done"
        self.stepper.update_state(counts.stage)
        if done:
            self.progress_bar.setValue(100)
            self._set_busy(False)
            self.stage_title.setText("Finishing…")
        else:
            self.stage_title.setText(counts.stage or "Working…")
            if counts.indeterminate or counts.total <= 0:
                self._set_busy(True)
            else:
                self._set_busy(False)
                self.progress_bar.setValue(int(100 * counts.current / counts.total))

        self.status_label.setText(self._status_text(counts))
        self.rate_label.setText(self._rate_text(counts))

        self.tile_fuji.set_value(counts.fuji_moved)
        self.tile_photos.set_value(counts.photos_moved + counts.restored)
        self.tile_dups.set_value(counts.duplicates)
        self.tile_flagged.set_value(counts.flagged_dates)
        self.tile_raf.set_value(counts.raf_deleted)
        self.tile_errors.set_value(counts.errors + counts.raf_failed)
        self._append_log(counts)

    @staticmethod
    def _status_text(c: RunCounts) -> str:
        if c.stage == "Done":
            return "Wrapping up…"
        if not c.indeterminate and c.total:
            tail = f" — {c.last_item}" if c.last_item else ""
            return f"{c.current:,} of {c.total:,}{tail}"
        parts = []
        if c.scan_count:
            parts.append(f"{c.scan_count:,} files found so far")
        if c.found_photos or c.found_raf:
            parts.append(f"{c.found_photos:,} photos/videos, {c.found_raf:,} RAF")
        if c.message:
            parts.append(c.message)
        return "  ·  ".join(parts) if parts else "Working…"

    @staticmethod
    def _rate_text(c: RunCounts) -> str:
        if c.indeterminate or not c.total:
            return ""
        r = c.rate()
        if r <= 0:
            return ""
        eta = c.eta_seconds()
        text = f"{r:,.0f} files/s" if r >= 1 else f"{r:.1f} files/s"
        return f"{text}  ·  ~{fmt_duration(eta)} left" if eta is not None else text

    def _append_log(self, c: RunCounts) -> None:
        new = c.log_total - self._log_seen
        if new <= 0:
            return
        self._log_seen = c.log_total
        lines = c.recent_log[-min(new, len(c.recent_log)):]
        self.log_list.addItems(lines)
        overflow = self.log_list.count() - _MAX_LOG_ROWS
        for _ in range(max(overflow, 0)):
            self.log_list.takeItem(0)
        if self.log_list.isVisible():
            self.log_list.scrollToBottom()

    def _toggle_log(self) -> None:
        show = not self.log_list.isVisible()
        self.log_list.setVisible(show)
        if show:
            self.log_list.scrollToBottom()

    # ---- heartbeat ----
    def _update_elapsed(self) -> None:
        if self._started is not None:
            self.elapsed_label.setText(f"Elapsed {fmt_duration(time.monotonic() - self._started)}")

    def _tick(self) -> None:
        self._update_elapsed()
        c = self._last_counts
        if c is None or c.stage == "Done":
            return
        quiet = time.monotonic() - c.last_activity
        if quiet >= _QUIET_AFTER_SECONDS:
            self.status_label.setText(
                f"Still working… nothing new reported for {int(quiet)}s "
                f"(large files and slow or network drives take longer)"
            )
