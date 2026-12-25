"""Shared screen scaffolding for the two workflows.

Both "Sort New Photos" and "Sort From Scratch" are the same experience around a
different engine pipeline: pick folders -> pre-flight check -> dry run ->
(preview table) -> confirm -> live run -> summary / undo. Everything common
lives here; subclasses provide the folder pickers and the engine specifics.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CardWidget, ComboBox, FluentIcon, InfoBar, InfoBarPosition,
    PrimaryPushButton, PushButton, SegmentedWidget, SmoothScrollArea, TitleLabel, ToolTipFilter,
)

from photo_organizer.app.history import HistoryStore, make_entry
from photo_organizer.app.settings import AppSettings
from photo_organizer.app.state import DryRunGateState
from photo_organizer.app.widgets.confirm_live_dialog import confirm_live_run
from photo_organizer.app.widgets.preview_table import PreviewPanel
from photo_organizer.app.widgets.progress_view import ProgressView
from photo_organizer.app.widgets.summary_view import SummaryView
from photo_organizer.app.widgets.ui_kit import MUTED, Banner, set_color
from photo_organizer.engine.journal import new_journal_path
from photo_organizer.engine.validation import Issue, has_errors

RAF_CHOICES = (
    ("hold", "Move to RAF_temp folder"),
    ("delete", "Delete permanently"),
    ("recycle", "Move to Recycle Bin"),
    ("keep", "Keep (don't touch)"),
)
KEY_RAF = "run/raf_action"


class FlowScreen(QWidget):
    """Base class. Subclasses must implement the hooks marked below."""

    flow_name = "Flow"
    journal_flow = "flow"
    steps: list = []

    def __init__(self, undo_handler: Callable[[Path], None] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._undo_handler = undo_handler
        # Set by the main window: True while another screen is moving files.
        self.other_busy: Callable[[], bool] = lambda: False
        self._worker = None
        self._gate = DryRunGateState()
        self._last_result = None
        self._last_journal: Path | None = None
        self._app_settings = AppSettings()
        # Validation touches the disk (exists/access); on a slow or network path that can
        # stall for seconds, so it is debounced instead of running on every keystroke.
        self._validate_timer = QTimer(self)
        self._validate_timer.setSingleShot(True)
        self._validate_timer.setInterval(250)
        self._validate_timer.timeout.connect(self._refresh_validation)

    # ------------------------------------------------------------------ build
    def _build(self, title: str, subtitle: str, picker_card: QWidget) -> None:
        heading = TitleLabel(title)
        sub = BodyLabel(subtitle)
        set_color(sub, MUTED)
        sub.setWordWrap(True)

        self.raf_combo = ComboBox()
        for key, label in RAF_CHOICES:
            self.raf_combo.addItem(label, userData=key)
        keys = [k for k, _ in RAF_CHOICES]
        saved = self._app_settings.get_str(KEY_RAF, "hold")
        self.raf_combo.setCurrentIndex(keys.index(saved) if saved in keys else 0)
        self.raf_combo.setFixedWidth(210)
        self.raf_combo.currentIndexChanged.connect(self._on_raf_changed)
        raf_row = QHBoxLayout()
        raf_row.addWidget(BodyLabel("Fujifilm RAW (.RAF) files"))
        raf_row.addWidget(self.raf_combo)
        raf_hint = CaptionLabel("RAF files are never moved into the library.")
        set_color(raf_hint, MUTED)
        raf_row.addWidget(raf_hint)
        raf_row.addStretch(1)

        self.banner = Banner()

        self.dry_run_btn = PrimaryPushButton(FluentIcon.VIEW, "Dry Run")
        self.dry_run_btn.setToolTip("Scan and preview every change without touching any file")
        self.dry_run_btn.installEventFilter(ToolTipFilter(self.dry_run_btn, showDelay=300))
        self.live_btn = PushButton(FluentIcon.PLAY, "Run Live")
        self.live_btn.setEnabled(False)
        self.live_btn.installEventFilter(ToolTipFilter(self.live_btn, showDelay=300))
        self.cancel_btn = PushButton(FluentIcon.CANCEL, "Cancel")
        self.cancel_btn.setVisible(False)
        self.undo_btn = PushButton(FluentIcon.HISTORY, "Undo last run")
        self.undo_btn.setVisible(False)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.addWidget(self.dry_run_btn)
        btn_row.addWidget(self.live_btn)
        btn_row.addWidget(self.cancel_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.undo_btn)

        self.progress_view = ProgressView(steps=self.steps)
        self.preview_panel = PreviewPanel()
        self.summary_view = SummaryView()

        self.tabs = SegmentedWidget()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.progress_view)
        self.stack.addWidget(self.preview_panel)
        self.tabs.addItem("progress", "Progress", onClick=lambda *_: self.stack.setCurrentWidget(self.progress_view))
        self.tabs.addItem("preview", "Preview", onClick=lambda *_: self.stack.setCurrentWidget(self.preview_panel))
        self.tabs.setCurrentItem("progress")

        result_card = CardWidget()
        result_layout = QVBoxLayout(result_card)
        result_layout.setContentsMargins(20, 14, 20, 16)
        result_layout.setSpacing(10)
        tabs_row = QHBoxLayout()
        tabs_row.addWidget(self.tabs)
        tabs_row.addStretch(1)
        result_layout.addLayout(tabs_row)
        result_layout.addWidget(self.stack, 1)
        result_layout.addWidget(self.summary_view)

        result_card.setMinimumHeight(450)  # keep stat tiles / table from being squashed on short windows

        # Everything scrolls, so nothing is clipped on small or scaled displays.
        content = QWidget()
        content.setObjectName("flowContent")
        content.setStyleSheet("QWidget#flowContent { background: transparent; }")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(12)
        scroll = SmoothScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        layout.addWidget(heading)
        layout.addWidget(sub)
        layout.addWidget(picker_card)
        layout.addLayout(raf_row)
        layout.addWidget(self.banner)
        layout.addLayout(btn_row)
        layout.addWidget(result_card, 1)

        self.dry_run_btn.clicked.connect(lambda: self._start_run(dry_run=True))
        self.live_btn.clicked.connect(self._confirm_and_run_live)
        self.cancel_btn.clicked.connect(self._cancel_run)
        self.undo_btn.clicked.connect(self._request_undo)

        self._refresh_gate_ui()
        self._refresh_validation()

    # ------------------------------------------------------------------ hooks
    def _pickers(self) -> list:                                   # -> [FolderPickerRow]
        raise NotImplementedError

    def _current_paths(self) -> tuple:
        raise NotImplementedError

    def _validate(self) -> list[Issue]:
        raise NotImplementedError

    def _make_worker(self, dry_run: bool, raf_action: str, journal_path: Path | None):
        raise NotImplementedError

    def _report_path(self) -> Path | None:
        raise NotImplementedError

    def _summary_lines(self, result) -> list[str]:
        raise NotImplementedError

    def _confirm_lines(self, result) -> list[str]:
        raise NotImplementedError

    def _open_folders(self) -> dict[str, Path]:
        raise NotImplementedError

    def _history_folders(self) -> dict[str, Path]:
        return {}

    # ------------------------------------------------------------------ state
    def raf_action(self) -> str:
        return str(self.raf_combo.currentData() or "hold")

    def _gate_key(self) -> tuple:
        return self._current_paths() + (self.raf_action(),)

    def _on_raf_changed(self) -> None:
        self._app_settings.set_str(KEY_RAF, self.raf_action())
        self._on_paths_changed()

    def _on_paths_changed(self) -> None:
        self._gate.on_paths_changed()
        self._refresh_gate_ui()
        self._validate_timer.start()

    def _refresh_validation(self) -> None:
        issues = self._validate()
        # An empty form is not an error to shout about; stay quiet until something is typed.
        if all(p.path() is None for p in self._pickers()):
            self.banner.set_messages([])
            return
        self.banner.set_messages([(i.severity, i.message) for i in issues])

    def _refresh_gate_ui(self) -> None:
        idle = self._gate.controls_enabled
        self.live_btn.setEnabled(self._gate.live_enabled)
        self.live_btn.setToolTip("" if self._gate.live_enabled else "Run a dry run first to preview changes before running live")
        self.dry_run_btn.setEnabled(idle)
        for row in self._pickers():
            row.set_enabled_all(idle)
        self.raf_combo.setEnabled(idle)
        self.cancel_btn.setVisible(not idle)
        self.undo_btn.setVisible(idle and self._undo_handler is not None and self._last_journal is not None)

    # ------------------------------------------------------------------ run
    def _confirm_and_run_live(self) -> None:
        if not self._gate.can_start_live(self._gate_key()):
            self._on_paths_changed()
            return
        lines = self._confirm_lines(self._last_result) if self._last_result is not None else []
        if confirm_live_run(self, lines, self.raf_action()):
            self._start_run(dry_run=False)

    def _start_run(self, dry_run: bool) -> None:
        if self.other_busy():
            InfoBar.warning(title="Please wait", content="Another run or undo is in progress. Try again when it finishes.",
                            parent=self, position=InfoBarPosition.TOP, duration=5000)
            return
        if self._worker is not None:
            self._worker.wait()  # never drop the last reference to a thread that is still exiting
        issues = self._validate()
        self.banner.set_messages([(i.severity, i.message) for i in issues])
        if has_errors(issues):
            first = next(i for i in issues if i.severity == "error")
            InfoBar.warning(title="Can't start yet", content=first.message, parent=self,
                            position=InfoBarPosition.TOP, duration=5000)
            return

        raf_action = self.raf_action()
        try:
            journal_path = None if dry_run else new_journal_path(self.journal_flow)
        except OSError as e:
            InfoBar.error(title="Can't start", content=f"Undo journal folder is not usable: {e}", parent=self,
                          position=InfoBarPosition.TOP, duration=8000)
            return

        self.cancel_btn.setEnabled(True)  # may have been disabled by a Cancel that arrived too late
        self.summary_view.clear()
        self.preview_panel.clear()
        self.progress_view.set_steps(self.steps)
        self.progress_view.begin()
        self._switch_tab("progress")
        self._gate.start_dry_run() if dry_run else self._gate.start_live_run()
        self._refresh_gate_ui()

        worker = self._make_worker(dry_run, raf_action, journal_path)
        self._worker = worker
        worker.progressed.connect(self.progress_view.update_from_event)
        worker.finished_run.connect(lambda result: self._on_finished(result, dry_run))
        worker.failed.connect(lambda msg: self._on_failed(msg, dry_run))
        worker.cancelled.connect(lambda: self._on_cancelled(dry_run))
        worker.start()

    def _cancel_run(self) -> None:
        if self._worker:
            self._worker.request_cancel()
            self.cancel_btn.setEnabled(False)
            self.progress_view.status_label.setText("Cancelling after the current file…")

    def is_running(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def shutdown(self, timeout_ms: int = 8000) -> None:
        """Called when the window closes: stop a running worker cleanly."""
        w = self._worker
        if w is not None and w.isRunning():
            w.request_cancel()
            w.wait(timeout_ms)

    def _switch_tab(self, key: str) -> None:
        self.tabs.setCurrentItem(key)
        self.stack.setCurrentWidget(self.progress_view if key == "progress" else self.preview_panel)

    # ------------------------------------------------------------------ results
    def _on_finished(self, result, dry_run: bool) -> None:
        self._last_result = result
        if dry_run:
            self._gate.dry_run_finished(self._gate_key())
        else:
            self._gate.live_run_finished()
            journal = getattr(result, "journal_path", None)
            if journal is not None and Path(journal).exists():
                self._last_journal = Path(journal)

        lines = self._summary_lines(result)
        self.preview_panel.set_plan(getattr(result, "plan", []))
        self.summary_view.show_summary(lines, report_path=self._report_path(), open_folders=self._open_folders())
        self.progress_view.end("Preview ready" if dry_run else "Run complete",
                               "Nothing was changed. Review the Preview tab, then Run Live." if dry_run else "Your library has been updated.",
                               success=True)
        if dry_run:
            self._switch_tab("preview")
        else:
            self._record_history(result, lines)
        self._refresh_gate_ui()

        problems = len(result.errors) + len(result.raf_failed)
        if result.report_error:
            InfoBar.warning(title="Report not saved", content=result.report_error, parent=self,
                            position=InfoBarPosition.TOP, duration=8000)
        if problems:
            InfoBar.warning(title=f"{problems:,} file(s) had errors",
                            content="Open the Preview tab and choose 'Needs attention' to see why.",
                            parent=self, position=InfoBarPosition.TOP, duration=10000)
        elif not dry_run:
            InfoBar.success(title="Run complete", content="  ·  ".join(lines[:3]), parent=self,
                            position=InfoBarPosition.TOP, duration=5000)

    def _record_history(self, result, lines: list[str]) -> None:
        try:
            HistoryStore(self._app_settings).add(make_entry(
                self.flow_name, True, "  ·  ".join(lines), self._report_path(),
                getattr(result, "journal_path", None), self._history_folders(),
            ))
        except Exception:  # noqa: BLE001 - history is a convenience; never fail a finished run over it
            pass

    def _on_failed(self, message: str, dry_run: bool) -> None:
        self._gate.dry_run_aborted() if dry_run else self._gate.live_run_aborted()
        self.progress_view.end("Run failed", message)
        self._refresh_gate_ui()
        InfoBar.error(title="Run failed", content=message, parent=self, position=InfoBarPosition.TOP, duration=8000)
        if not dry_run:
            self._keep_partial_run("Failed — partial run (undo available)")

    def _on_cancelled(self, dry_run: bool) -> None:
        self._gate.dry_run_aborted() if dry_run else self._gate.live_run_aborted()
        self.cancel_btn.setEnabled(True)
        self.progress_view.end("Cancelled", "Run a fresh dry run before running live again.")
        self._refresh_gate_ui()
        InfoBar.info(
            title="Cancelled",
            content=("Files already moved stay where they are — use Undo to reverse them."
                     if not dry_run else "Run a fresh dry run before retrying."),
            parent=self, position=InfoBarPosition.TOP, duration=5000,
        )
        if not dry_run:
            self._keep_partial_run("Cancelled — partial run (undo available)")

    def _keep_partial_run(self, note: str) -> None:
        """A live run stopped early still moved files: keep it undoable and in History."""
        jp = getattr(self._worker, "journal_path", None)
        if jp is None or not Path(jp).exists():
            return
        self._last_journal = Path(jp)
        self._refresh_gate_ui()
        try:
            HistoryStore(self._app_settings).add(make_entry(
                self.flow_name, True, note, None, self._last_journal, self._history_folders(),
            ))
        except Exception:  # noqa: BLE001 - history is a convenience
            pass

    # ------------------------------------------------------------------ undo
    def _request_undo(self) -> None:
        if self._undo_handler and self._last_journal:
            self._undo_handler(self._last_journal)

    def on_journal_undone(self, journal: str) -> None:
        if self._last_journal is not None and str(self._last_journal) == journal:
            self._last_journal = None
        # The library changed under any earlier preview, so require a fresh dry run -- but never
        # touch the gate while a run is in flight (that would re-enable controls mid-run).
        if self._gate.controls_enabled:
            self._gate.live_run_aborted()
        self._refresh_gate_ui()
