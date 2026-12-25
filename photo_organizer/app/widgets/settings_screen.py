"""Settings: appearance and housekeeping."""

from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel, CardWidget, ComboBox, FluentIcon, InfoBar, InfoBarPosition,
    PushButton, StrongBodyLabel, TitleLabel, setThemeColor,
)

from photo_organizer import __version__
from photo_organizer.app.history import HistoryStore
from photo_organizer.app.settings import KEY_ACCENT, KEY_THEME, AppSettings
from photo_organizer.app.theme import ACCENTS, DEFAULT_ACCENT, THEME_LABELS, THEMES
from photo_organizer.app.widgets.ui_kit import MUTED, set_color
from qfluentwidgets import setTheme


class _Row(QHBoxLayout):
    def __init__(self, title: str, hint: str, control: QWidget) -> None:
        super().__init__()
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(StrongBodyLabel(title))
        h = CaptionLabel(hint)
        set_color(h, MUTED)
        text.addWidget(h)
        self.addLayout(text, 1)
        self.addWidget(control)


class SettingsScreen(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsScreen")
        self._s = AppSettings()

        self.theme_combo = ComboBox()
        for key, label in THEME_LABELS:
            self.theme_combo.addItem(label, userData=key)
        keys = [k for k, _ in THEME_LABELS]
        saved = self._s.get_str(KEY_THEME, "auto")
        self.theme_combo.setCurrentIndex(keys.index(saved) if saved in keys else 0)
        self.theme_combo.setFixedWidth(180)
        self.theme_combo.currentIndexChanged.connect(self._on_theme)

        self.accent_combo = ComboBox()
        for hex_, label in ACCENTS:
            self.accent_combo.addItem(label, userData=hex_)
        hexes = [h for h, _ in ACCENTS]
        saved_a = self._s.get_str(KEY_ACCENT, DEFAULT_ACCENT)
        self.accent_combo.setCurrentIndex(hexes.index(saved_a) if saved_a in hexes else 0)
        self.accent_combo.setFixedWidth(180)
        self.accent_combo.currentIndexChanged.connect(self._on_accent)

        self.forget_btn = PushButton(FluentIcon.FOLDER, "Forget folders")
        self.forget_btn.clicked.connect(self._forget_paths)
        self.clear_hist_btn = PushButton(FluentIcon.DELETE, "Clear history")
        self.clear_hist_btn.clicked.connect(self._clear_history)

        card = CardWidget()
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 20, 24, 20)
        cl.setSpacing(18)
        cl.addLayout(_Row("Theme", "Light, dark, or follow Windows", self.theme_combo))
        cl.addLayout(_Row("Accent colour", "Used for buttons, progress and highlights", self.accent_combo))
        cl.addLayout(_Row("Remembered folders", "Clears the folder paths pre-filled on each screen", self.forget_btn))
        cl.addLayout(_Row("Run history", "Removes the list; undo journals stay on disk", self.clear_hist_btn))

        about = CaptionLabel(f"Photo Organizer {__version__} — organizes photos and videos by EXIF date and camera make. "
                             "Dry runs never modify files.")
        set_color(about, MUTED)
        about.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(14)
        layout.addWidget(TitleLabel("Settings"))
        layout.addWidget(card)
        layout.addWidget(about)
        layout.addStretch(1)

    def _on_theme(self) -> None:
        key = str(self.theme_combo.currentData())
        self._s.set_str(KEY_THEME, key)
        setTheme(THEMES.get(key, THEMES["auto"]))

    def _on_accent(self) -> None:
        hex_ = str(self.accent_combo.currentData())
        self._s.set_str(KEY_ACCENT, hex_)
        setThemeColor(QColor(hex_))

    def _forget_paths(self) -> None:
        self._s.clear_paths()
        InfoBar.success(title="Done", content="Remembered folders cleared (applies next launch).", parent=self,
                        position=InfoBarPosition.TOP, duration=3500)

    def _clear_history(self) -> None:
        HistoryStore(self._s).clear()
        InfoBar.success(title="Done", content="History cleared.", parent=self, position=InfoBarPosition.TOP, duration=3500)
