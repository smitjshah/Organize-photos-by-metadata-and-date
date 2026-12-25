"""Photo Organizer desktop app entry point.

FluentWindow shell with a left nav pane hosting: Home, Sort New Photos,
Sort From Scratch, History and (bottom) Settings. Each screen is a
self-contained QWidget that can also be instantiated and driven directly in
tests without the surrounding window chrome.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox
from qfluentwidgets import FluentIcon, FluentWindow, MessageBox, NavigationItemPosition

from photo_organizer.app.resource_path import resource_path
from photo_organizer.app.runtime import acquire_single_instance, install_crash_logger
from photo_organizer.app.selftest import run_selftest
from photo_organizer.app.theme import apply_saved
from photo_organizer.app.widgets.history_screen import HistoryScreen
from photo_organizer.app.widgets.home_screen import HomeScreen
from photo_organizer.app.widgets.settings_screen import SettingsScreen
from photo_organizer.app.widgets.sort_new_screen import SortNewPhotosScreen
from photo_organizer.app.widgets.sort_scratch_screen import SortFromScratchScreen


class MainWindow(FluentWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Photo Organizer")
        self.resize(1120, 800)
        self.setMinimumSize(900, 680)
        icon_path = resource_path("resources/icon.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        try:
            self.setMicaEffectEnabled(True)
        except Exception:
            pass  # gracefully degrade on platforms/Windows versions without Mica support

        self.history_screen = HistoryScreen()
        self.sort_new_screen = SortNewPhotosScreen(undo_handler=self._undo_from_flow)
        self.sort_scratch_screen = SortFromScratchScreen(undo_handler=self._undo_from_flow)
        self.settings_screen = SettingsScreen()
        self.home_screen = HomeScreen(
            on_sort_new=lambda: self.switchTo(self.sort_new_screen),
            on_sort_scratch=lambda: self.switchTo(self.sort_scratch_screen),
        )
        self._flows = (self.sort_new_screen, self.sort_scratch_screen)
        self.history_screen.set_busy_probe(lambda: any(f.is_running() for f in self._flows))
        # Only one screen may move files at a time: two runs over the same folders would race.
        for flow in self._flows:
            flow.other_busy = lambda me=flow: self.history_screen.is_busy() or any(
                f.is_running() for f in self._flows if f is not me)
        self._closing = False
        self._asking = False
        self._close_poll = QTimer(self)
        self._close_poll.setInterval(200)
        self._close_poll.timeout.connect(self._close_when_idle)
        self.history_screen.journalUndone.connect(self._on_journal_undone)

        self.addSubInterface(self.home_screen, FluentIcon.HOME, "Home", NavigationItemPosition.TOP)
        self.addSubInterface(self.sort_new_screen, FluentIcon.SYNC, "Sort New Photos", NavigationItemPosition.TOP)
        self.addSubInterface(self.sort_scratch_screen, FluentIcon.BROOM, "Sort From Scratch", NavigationItemPosition.TOP)
        self.addSubInterface(self.history_screen, FluentIcon.HISTORY, "History", NavigationItemPosition.TOP)
        self.addSubInterface(self.settings_screen, FluentIcon.SETTING, "Settings", NavigationItemPosition.BOTTOM)

    def switchTo(self, widget) -> None:
        self.stackedWidget.setCurrentWidget(widget, popOut=False)
        self.navigationInterface.setCurrentItem(widget.objectName())

    def _undo_from_flow(self, journal) -> None:
        self.switchTo(self.history_screen)
        self.history_screen.request_undo(journal)

    def _on_journal_undone(self, journal: str) -> None:
        for flow in self._flows:
            flow.on_journal_undone(journal)

    def is_busy(self) -> bool:
        return self.history_screen.is_busy() or any(f.is_running() for f in self._flows)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        # Destroying a thread that is still moving files would crash mid-move, however long
        # that file takes: so stop after it, and close only once the worker has finished.
        if self.is_busy():
            event.ignore()
            if self._closing or self._asking:
                return  # already stopping, or the question is already on screen
            self._asking = True
            confirmed = self._confirm_close()
            self._asking = False
            if confirmed:
                self._closing = True
                for flow in self._flows:
                    if flow.is_running():
                        flow._cancel_run()
                self.history_screen.cancel()
                self._close_poll.start()
            return
        for screen in (*self._flows, self.history_screen):
            screen.shutdown()
        super().closeEvent(event)

    def _confirm_close(self) -> bool:
        box = MessageBox("A run is still in progress",
                         "Stop after the current file and close? Files already moved can be undone from History.", self)
        box.yesButton.setText("Stop and close")
        box.cancelButton.setText("Keep running")
        return bool(box.exec())

    def _close_when_idle(self) -> None:
        if not self.is_busy():
            self._close_poll.stop()
            self.close()


def main() -> None:
    install_crash_logger()
    app = QApplication(sys.argv)
    if "--selftest" in sys.argv:
        sys.exit(run_selftest(sys.argv[sys.argv.index("--selftest") + 1:]))
    if not acquire_single_instance():
        QMessageBox.information(None, "Photo Organizer", "Photo Organizer is already running.")
        sys.exit(0)
    apply_saved()
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
