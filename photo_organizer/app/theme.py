"""Theme + accent colour handling (persisted via AppSettings)."""

from __future__ import annotations

from PySide6.QtGui import QColor
from qfluentwidgets import Theme, setTheme, setThemeColor

from photo_organizer.app.settings import KEY_ACCENT, KEY_THEME, AppSettings

THEMES = {"auto": Theme.AUTO, "light": Theme.LIGHT, "dark": Theme.DARK}
THEME_LABELS = (("auto", "Match Windows"), ("light", "Light"), ("dark", "Dark"))

DEFAULT_ACCENT = "#5B5BD6"
ACCENTS = (
    ("#5B5BD6", "Indigo"),
    ("#0078D4", "Windows blue"),
    ("#00A3A3", "Teal"),
    ("#2E9E5B", "Green"),
    ("#E5456B", "Rose"),
    ("#E2780B", "Amber"),
)


def apply_saved(settings: AppSettings | None = None) -> None:
    s = settings or AppSettings()
    setTheme(THEMES.get(s.get_str(KEY_THEME, "auto"), Theme.AUTO))
    setThemeColor(QColor(s.get_str(KEY_ACCENT, DEFAULT_ACCENT) or DEFAULT_ACCENT))
