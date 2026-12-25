"""QSettings-backed persistence for remembered folder paths and app prefs."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QSettings

ORG_NAME = "PhotoOrganizer"
APP_NAME = "PhotoOrganizer"

KEY_THEME = "ui/theme"            # "auto" | "light" | "dark"
KEY_ACCENT = "ui/accent"          # hex colour
KEY_HISTORY = "history/entries"   # JSON list


class AppSettings:
    def __init__(self) -> None:
        # Explicit format: QSettings(org, app) ignores QSettings.setDefaultFormat() on
        # Windows (always registry), which would defeat test isolation.
        self._qs = QSettings(QSettings.defaultFormat(), QSettings.Scope.UserScope, ORG_NAME, APP_NAME)

    def get_path(self, key: str) -> str:
        return str(self._qs.value(key, "", type=str))

    def set_path(self, key: str, value: str) -> None:
        self._qs.setValue(key, value)

    def get_str(self, key: str, default: str = "") -> str:
        return str(self._qs.value(key, default, type=str))

    def set_str(self, key: str, value: str) -> None:
        self._qs.setValue(key, value)

    def get_json(self, key: str, default: Any) -> Any:
        raw = self.get_str(key, "")
        if not raw:
            return default
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return default

    def set_json(self, key: str, value: Any) -> None:
        self._qs.setValue(key, json.dumps(value))

    def clear_paths(self) -> None:
        for key in self._qs.allKeys():
            if key.endswith("_path"):
                self._qs.remove(key)

    def clear_all(self) -> None:
        self._qs.clear()
