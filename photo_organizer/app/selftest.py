"""`PhotoOrganizer.exe --selftest [result.txt]` — proves a packaged build really works.

Runs a tiny sort in a temp folder (EXIF reading, routing, undo) and builds the
main window, so a missing bundled module is caught at build time instead of on
somebody else's PC. Exit code 0 = OK.
"""

from __future__ import annotations

import os
import tempfile
import traceback
from pathlib import Path


def run_selftest(args: list[str]) -> int:
    out = Path(args[0]) if args else None
    try:
        _check()
        message, code = "OK", 0
    except BaseException:  # noqa: BLE001 - everything must end up in the result file
        message, code = traceback.format_exc(), 1
    if out is not None:
        out.write_text(message, encoding="utf-8")
    return code


def _check() -> None:
    from PIL import Image
    from PySide6.QtCore import QSettings

    from photo_organizer.engine import metadata
    from photo_organizer.engine.sort_pipeline import process
    from photo_organizer.engine.undo import undo_journal

    assert metadata.HAS_EXIFREAD and metadata.HAS_PIL, "EXIF libraries missing from the build"

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        os.environ["LOCALAPPDATA"] = str(base / "appdata")
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(base / "settings"))
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)

        source = base / "source"
        source.mkdir()
        exif = Image.new("RGB", (8, 8)).getexif()
        exif[271], exif[306] = "FUJIFILM", "2024:03:15 10:00:00"
        Image.new("RGB", (8, 8)).save(source / "a.jpg", exif=exif)

        journal = base / "journal.jsonl"
        result = process(source, base / "fuji", base / "photos", False, base / "report.txt", journal_path=journal)
        moved = base / "fuji" / "2024" / "03" / "2024-03-15_a.jpg"
        assert moved.is_file() and not result.errors, f"sort failed: {result.errors}"
        undo_journal(journal)
        assert (source / "a.jpg").is_file(), "undo failed"

        from photo_organizer.app.main import MainWindow

        window = MainWindow()
        window.close()
