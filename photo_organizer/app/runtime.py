"""Process-level concerns for the packaged app: one instance, and no silent crashes."""

from __future__ import annotations

import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from photo_organizer.engine.journal import default_journal_dir

MUTEX_NAME = "PhotoOrganizerAppMutex"  # also named in installer.iss (AppMutex)
_mutex_handle = None
_warned = False  # one popup per session: a repeating timer error must not bury the screen


def acquire_single_instance(name: str = MUTEX_NAME) -> bool:
    """False if another instance holds the mutex. Two instances could move the same files."""
    global _mutex_handle
    if sys.platform != "win32":
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _mutex_handle = handle  # held until the process exits
    return True


def error_log_path() -> Path:
    return default_journal_dir().parent / "error.log"


def install_crash_logger() -> None:
    """The .exe has no console, so write unhandled errors to a log and tell the user."""

    def hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        path = error_log_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8", errors="replace") as f:
                f.write(f"\n--- {datetime.now():%Y-%m-%d %H:%M:%S} ---\n{text}")
        except OSError:
            pass
        if sys.stderr is not None:
            sys.stderr.write(text)
        _tell_user(f"Something went wrong: {exc}\n\nDetails were saved to:\n{path}")

    sys.excepthook = hook
    threading.excepthook = lambda args: hook(args.exc_type, args.exc_value, args.exc_traceback)


def _tell_user(message: str) -> None:
    global _warned
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return  # widgets may only be touched from the GUI thread
    if "--selftest" not in sys.argv and not _warned:
        _warned = True
        QMessageBox.warning(None, "Photo Organizer", message)
