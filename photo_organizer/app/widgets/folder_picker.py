"""Reusable labeled folder-picker row: text field, Browse, Open, drag-and-drop,
and optional QSettings persistence of the last-used value."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, FluentIcon, LineEdit, PushButton, ToolButton, ToolTipFilter

from photo_organizer.app.settings import AppSettings


class FolderPickerRow(QWidget):
    """A label + text field + Browse button. Drop a folder onto the row to set it."""

    pathChanged = Signal()

    def __init__(self, label: str, settings_key: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._settings = AppSettings() if settings_key else None
        self._settings_key = settings_key

        self.edit = LineEdit()
        self.edit.setPlaceholderText(f"Select the {label.lower()} folder, or drop it here…")
        self.edit.setClearButtonEnabled(True)
        self.edit.setAcceptDrops(False)  # let the row handle drops (folder paths, not text)
        self.browse_btn = PushButton(FluentIcon.FOLDER, "Browse…")
        self.browse_btn.clicked.connect(self._browse)
        self.open_btn = ToolButton(FluentIcon.LINK)
        self.open_btn.setToolTip("Open this folder in Explorer")
        self.open_btn.installEventFilter(ToolTipFilter(self.open_btn, showDelay=300))
        self.open_btn.clicked.connect(self._open)
        self.open_btn.setEnabled(False)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.edit, 1)
        row.addWidget(self.browse_btn, 0)
        row.addWidget(self.open_btn, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(BodyLabel(label))
        layout.addLayout(row)

        if self._settings and self._settings_key:
            saved = self._settings.get_path(self._settings_key)
            if saved:
                self.edit.setText(saved)
        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.setInterval(250)
        self._state_timer.timeout.connect(self._refresh_state)
        self._refresh_state()

        self.edit.textChanged.connect(self._on_text_changed)

    # ---- actions ----
    def _browse(self) -> None:
        start_dir = self.edit.text().strip()
        if not start_dir or not Path(start_dir).exists():
            start_dir = str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "Select folder", start_dir)
        if path:
            self.edit.setText(os.path.normpath(path))

    def _open(self) -> None:
        p = self.path()
        if p is not None and p.is_dir():
            try:
                os.startfile(str(p))  # noqa: S606 - user-initiated, Windows-only app
            except OSError:
                pass

    def _on_text_changed(self, text: str) -> None:
        if self._settings and self._settings_key:
            self._settings.set_path(self._settings_key, text.strip())
        self._state_timer.start()  # debounced: checking a slow/network path per keystroke would stall the UI
        self.pathChanged.emit()

    def _refresh_state(self) -> None:
        p = self.path()
        exists = p is not None and p.is_dir()
        self.open_btn.setEnabled(exists)
        # Only flag a typed path that does not exist; an empty field is just "not set yet".
        self.edit.setError(p is not None and not exists)

    # ---- drag & drop ----
    @staticmethod
    def _dropped_folder(event) -> Path | None:
        md = event.mimeData()
        if not md.hasUrls():
            return None
        for url in md.urls():
            if url.isLocalFile():
                p = Path(url.toLocalFile())
                # a dropped file means "use its folder"
                return p if p.is_dir() else p.parent
        return None

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self.edit.isEnabled() and self._dropped_folder(event) is not None:
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt override
        folder = self._dropped_folder(event)
        if folder is not None and self.edit.isEnabled():
            self.edit.setText(os.path.normpath(str(folder)))
            event.acceptProposedAction()

    # ---- api ----
    def path(self) -> Path | None:
        text = self.edit.text().strip().strip('"')
        return Path(text) if text else None

    def set_enabled_all(self, enabled: bool) -> None:
        self.edit.setEnabled(enabled)
        self.browse_btn.setEnabled(enabled)
