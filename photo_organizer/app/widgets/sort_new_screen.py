"""Sort New Photos screen — the ongoing-use flow (wraps sort_pipeline)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CardWidget

from photo_organizer.app.widgets.flow_base import FlowScreen
from photo_organizer.app.widgets.folder_picker import FolderPickerRow
from photo_organizer.app.widgets.progress_view import SORT_STEPS
from photo_organizer.app.workers import SortWorker
from photo_organizer.engine.validation import Issue, validate_sort_paths


class SortNewPhotosScreen(FlowScreen):
    flow_name = "Sort New Photos"
    journal_flow = "sort"
    steps = SORT_STEPS

    def __init__(self, undo_handler=None, parent: QWidget | None = None) -> None:
        super().__init__(undo_handler, parent)
        self.setObjectName("sortNewPhotosScreen")

        self.source_row = FolderPickerRow("Source (new, unsorted photos)", settings_key="sort_new/source_path")
        self.fuji_row = FolderPickerRow("Fuji destination", settings_key="sort_new/fuji_path")
        self.photos_row = FolderPickerRow("Photos destination", settings_key="sort_new/photos_path")

        picker_card = CardWidget()
        picker_layout = QVBoxLayout(picker_card)
        picker_layout.setContentsMargins(20, 16, 20, 16)
        picker_layout.setSpacing(12)
        picker_layout.addWidget(self.source_row)
        picker_layout.addWidget(self.fuji_row)
        picker_layout.addWidget(self.photos_row)

        self._build(
            "Sort New Photos",
            "Route a folder of fresh camera imports into your Fuji and Photos libraries by date and camera make.",
            picker_card,
        )
        for row in self._pickers():
            row.pathChanged.connect(self._on_paths_changed)

    # ---- hooks ----
    def _pickers(self):
        return [self.source_row, self.fuji_row, self.photos_row]

    def _current_paths(self) -> tuple[Path | None, Path | None, Path | None]:
        return (self.source_row.path(), self.fuji_row.path(), self.photos_row.path())

    def _validate(self) -> list[Issue]:
        return validate_sort_paths(*self._current_paths())

    def _report_path(self) -> Path | None:
        source = self.source_row.path()
        return source / "sort_report.txt" if source else None

    def _make_worker(self, dry_run: bool, raf_action: str, journal_path: Path | None):
        source, fuji, photos = self._current_paths()
        return SortWorker(source, fuji, photos, dry_run, self._report_path(),
                          raf_action=raf_action, journal_path=journal_path)

    def _summary_lines(self, r) -> list[str]:
        return [
            f"Fuji moved: {len(r.fuji_moved)}",
            f"Photos moved: {len(r.photos_moved)}",
            f"Duplicates: {len(r.duplicates)}",
            f"Flagged dates: {len(r.flagged_dates)}",
            f"RAF handled: {len(r.raf_deleted)}",
            f"Errors: {len(r.errors) + len(r.raf_failed)}",
        ]

    def _confirm_lines(self, r) -> list[str]:
        return [
            f"Files to move: {len(r.fuji_moved) + len(r.photos_moved)} "
            f"(Fuji: {len(r.fuji_moved)}, Photos: {len(r.photos_moved)})",
            f"RAF files affected: {len(r.raf_deleted)}",
            f"Duplicates that will move to review/: {len(r.duplicates)}",
            f"Flagged (implausible) dates: {len(r.flagged_dates)}",
        ]

    def _open_folders(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        if self.fuji_row.path():
            out["Fuji Folder"] = self.fuji_row.path()
        if self.photos_row.path():
            out["Photos Folder"] = self.photos_row.path()
        return out

    def _history_folders(self) -> dict[str, Path]:
        return {k: v for k, v in zip(("Source", "Fuji", "Photos"), self._current_paths()) if v}
