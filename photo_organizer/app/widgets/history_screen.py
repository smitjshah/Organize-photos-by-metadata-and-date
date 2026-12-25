"""History: past live runs, with Open Report and one-click Undo."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CardWidget, FluentIcon, InfoBar, InfoBarPosition, MessageBox,
    PushButton, SmoothScrollArea, StrongBodyLabel, TitleLabel,
)

from photo_organizer.app.history import HistoryEntry, HistoryStore
from photo_organizer.app.widgets.progress_view import UNDO_STEPS, ProgressView
from photo_organizer.app.widgets.ui_kit import AMBER, GREEN, MUTED, set_color
from photo_organizer.app.workers import UndoWorker
from photo_organizer.engine.journal import read_journal


class _EntryCard(CardWidget):
    def __init__(self, entry: HistoryEntry, on_undo, on_open_report, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        title = StrongBodyLabel(f"{entry.flow}  ·  {entry.when}")
        summary = BodyLabel(entry.summary)
        summary.setWordWrap(True)
        folders = CaptionLabel("   ".join(f"{k}: {v}" for k, v in entry.folders.items()))
        folders.setWordWrap(True)
        set_color(folders, MUTED)

        journal_ok = bool(entry.journal) and Path(entry.journal).exists()
        if entry.undone:
            status = CaptionLabel("✓ Undone")
            set_color(status, GREEN)
        elif not journal_ok:
            status = CaptionLabel("Undo journal not available")
            set_color(status, AMBER)
        else:
            status = None

        left = QVBoxLayout()
        left.setSpacing(2)
        left.addWidget(title)
        left.addWidget(summary)
        left.addWidget(folders)
        if status is not None:
            left.addWidget(status)

        right = QVBoxLayout()
        right.setSpacing(6)
        if entry.report and Path(entry.report).exists():
            b = PushButton(FluentIcon.DOCUMENT, "Report")
            b.clicked.connect(lambda: on_open_report(Path(entry.report)))
            right.addWidget(b)
        if journal_ok and not entry.undone:
            u = PushButton(FluentIcon.HISTORY, "Undo")
            u.clicked.connect(lambda: on_undo(Path(entry.journal)))
            right.addWidget(u)
        right.addStretch(1)

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 14, 18, 14)
        row.setSpacing(16)
        row.addLayout(left, 1)
        row.addLayout(right, 0)


class HistoryScreen(QWidget):
    journalUndone = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("historyScreen")
        self._store = HistoryStore()
        self._worker: UndoWorker | None = None
        self._busy_probe = lambda: False  # set by the main window: True while a sort run is active

        heading = TitleLabel("History")
        sub = BodyLabel("Every live run is journaled, so you can put files back where they came from.")
        set_color(sub, MUTED)

        self.clear_btn = PushButton(FluentIcon.DELETE, "Clear list")
        self.clear_btn.clicked.connect(self._clear)

        head = QHBoxLayout()
        head_text = QVBoxLayout()
        head_text.addWidget(heading)
        head_text.addWidget(sub)
        head.addLayout(head_text, 1)
        head.addWidget(self.clear_btn, 0, Qt.AlignmentFlag.AlignTop)

        self.progress_view = ProgressView(steps=UNDO_STEPS, tiles=False)
        self.progress_card = CardWidget()
        pc = QVBoxLayout(self.progress_card)
        pc.setContentsMargins(20, 14, 20, 14)
        pc.addWidget(self.progress_view)
        self.progress_card.hide()

        self.empty_label = BodyLabel("No runs yet. Live runs you complete will appear here.")
        set_color(self.empty_label, MUTED)

        self._list_host = QWidget()
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 8, 0)
        self._list_layout.setSpacing(10)
        self._list_layout.addStretch(1)
        self.scroll = SmoothScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self._list_host)
        self.scroll.setStyleSheet("background: transparent; border: none;")
        self._list_host.setStyleSheet("background: transparent;")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(14)
        layout.addLayout(head)
        layout.addWidget(self.progress_card)
        layout.addWidget(self.empty_label)
        layout.addWidget(self.scroll, 1)

        self.refresh()

    # ---- list ----
    def refresh(self) -> None:
        while self._list_layout.count() > 1:
            item = self._list_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        entries = self._store.load()
        self.empty_label.setVisible(not entries)
        self.clear_btn.setEnabled(bool(entries))
        for e in entries:
            self._list_layout.insertWidget(self._list_layout.count() - 1, _EntryCard(e, self.request_undo, self._open))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.refresh()
        super().showEvent(event)

    def _clear(self) -> None:
        self._store.clear()
        self.refresh()

    @staticmethod
    def _open(path: Path) -> None:
        try:
            os.startfile(str(path))  # noqa: S606 - user-initiated, Windows-only app
        except OSError:
            pass

    # ---- undo ----
    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def set_busy_probe(self, probe) -> None:
        self._busy_probe = probe

    def request_undo(self, journal: Path) -> None:
        if self.is_busy() or self._busy_probe():
            InfoBar.warning(title="Please wait", content="Another run or undo is in progress. Try again when it finishes.",
                            parent=self, position=InfoBarPosition.TOP, duration=4000)
            return
        try:
            data = read_journal(journal)
        except (OSError, ValueError) as e:
            InfoBar.error(title="Can't read journal", content=str(e), parent=self, position=InfoBarPosition.TOP, duration=6000)
            return
        if data.undone:
            InfoBar.info(title="Already undone", content="This run was already reversed.", parent=self,
                         position=InfoBarPosition.TOP, duration=4000)
            return
        lines = [f"{len(data.moves)} file(s) will be moved back to where they were."]
        permanent = sum(1 for _, how in data.rafs if how == "deleted")
        recycled = sum(1 for _, how in data.rafs if how == "recycled")
        if permanent:
            lines.append(f"{permanent} permanently deleted RAF file(s) can NOT be restored.")
        if recycled:
            lines.append(f"{recycled} RAF file(s) are in the Recycle Bin — restore them there.")
        box = MessageBox("Undo this run?", "\n".join(lines), self.window())
        box.yesButton.setText("Undo")
        if not box.exec():
            return
        self._run_undo(journal)

    def _run_undo(self, journal: Path) -> None:
        if self._worker is not None:
            self._worker.wait()
        self.progress_card.show()
        self.progress_view.begin()
        self._worker = w = UndoWorker(journal)
        w.progressed.connect(self.progress_view.update_from_event)
        w.finished_run.connect(lambda result: self._on_done(result, journal))
        w.failed.connect(self._on_failed)
        w.cancelled.connect(lambda: self.progress_view.end("Cancelled", "Undo was cancelled; run it again to finish."))
        w.start()

    def _on_done(self, result, journal: Path) -> None:
        msg = f"{len(result.restored)} restored"
        if result.missing:
            msg += f", {len(result.missing)} no longer at their destination"
        if result.changed:
            msg += f", {len(result.changed)} changed since the run and left in place"
        if result.failed:
            msg += f", {len(result.failed)} failed"
        clean = not result.failed and not result.changed
        self.progress_view.end("Undo complete" if clean else "Undo finished with issues", msg, success=clean)
        if clean:
            self._store.mark_undone(str(journal))
            self.journalUndone.emit(str(journal))
        self.refresh()
        InfoBar.success(title="Undo finished", content=msg, parent=self, position=InfoBarPosition.TOP, duration=6000)

    def _on_failed(self, message: str) -> None:
        self.progress_view.end("Undo failed", message)
        InfoBar.error(title="Undo failed", content=message, parent=self, position=InfoBarPosition.TOP, duration=8000)

    def cancel(self) -> None:
        if self._worker is not None:
            self._worker.request_cancel()

    def shutdown(self, timeout_ms: int = 8000) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(timeout_ms)
