"""Sort From Scratch screen — the one-time bulk-reorganize flow (wraps organize_pipeline)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget

from photo_organizer.app.widgets.flow_base import FlowScreen
from photo_organizer.app.widgets.folder_picker import FolderPickerRow
from photo_organizer.app.widgets.progress_view import SCRATCH_STEPS
from photo_organizer.app.widgets.ui_kit import MUTED, set_color
from photo_organizer.app.workers import OrganizeWorker
from photo_organizer.engine.validation import Issue, validate_root


class SortFromScratchScreen(FlowScreen):
    flow_name = "Sort From Scratch"
    journal_flow = "organize"
    steps = SCRATCH_STEPS

    def __init__(self, undo_handler=None, parent: QWidget | None = None) -> None:
        super().__init__(undo_handler, parent)
        self.setObjectName("sortFromScratchScreen")

        self.root_row = FolderPickerRow("Photo library root", settings_key="sort_scratch/root_path")
        self.derived_label = CaptionLabel("")
        self.derived_label.setWordWrap(True)
        set_color(self.derived_label, MUTED)
        self.root_row.pathChanged.connect(self._update_derived_label)

        picker_card = CardWidget()
        picker_layout = QVBoxLayout(picker_card)
        picker_layout.setContentsMargins(20, 16, 20, 16)
        picker_layout.setSpacing(8)
        picker_layout.addWidget(self.root_row)
        picker_layout.addWidget(self.derived_label)

        self._build(
            "Sort From Scratch",
            "One-time bulk reorganize of a whole library: everything is routed into Fuji/YYYY/MM and YYYY/MM in a single pass.",
            picker_card,
        )
        self.root_row.pathChanged.connect(self._on_paths_changed)
        self._update_derived_label()

    @staticmethod
    def _derived_paths(root: Path) -> tuple[Path, Path, Path]:
        return root / "Fuji", root / "review", root / "organize_v2_report.txt"

    def _update_derived_label(self) -> None:
        root = self.root_row.path()
        if root is None:
            self.derived_label.setText("")
            return
        fuji_root, review, report_path = self._derived_paths(root)
        self.derived_label.setText(f"Fuji → {fuji_root}     Duplicates → {review}     Report → {report_path}")

    # ---- hooks ----
    def _pickers(self):
        return [self.root_row]

    def _current_paths(self) -> tuple[Path | None]:
        return (self.root_row.path(),)

    def _validate(self) -> list[Issue]:
        return validate_root(self.root_row.path())

    def _report_path(self) -> Path | None:
        root = self.root_row.path()
        return self._derived_paths(root)[2] if root else None

    def _make_worker(self, dry_run: bool, raf_action: str, journal_path: Path | None):
        root = self.root_row.path()
        fuji_root, review, report_path = self._derived_paths(root)
        return OrganizeWorker(root, fuji_root, review, report_path, dry_run,
                              raf_action=raf_action, journal_path=journal_path)

    def _summary_lines(self, r) -> list[str]:
        return [
            f"Fuji moved: {len(r.fuji_ok) + len(r.fuji_fallback)}",
            f"Other moved: {len(r.other_ok) + len(r.other_fallback)}",
            f"Duplicates: {len(r.fuji_dup) + len(r.other_dup)}",
            f"Flagged dates: {len(r.flagged_dates)}",
            f"RAF handled: {len(r.raf_deleted)}",
            f"Empty folders removed: {len(r.removed_dirs)}",
            f"Errors: {len(r.errors) + len(r.raf_failed)}",
        ]

    def _confirm_lines(self, r) -> list[str]:
        return [
            f"Files to move: {r.total_moved} (Fuji: {len(r.fuji_ok) + len(r.fuji_fallback)}, "
            f"Other: {len(r.other_ok) + len(r.other_fallback)})",
            f"RAF files affected: {len(r.raf_deleted)}",
            f"Duplicates that will move to review/: {len(r.fuji_dup) + len(r.other_dup)}",
            f"Flagged (implausible) dates: {len(r.flagged_dates)}",
            f"Empty folders to remove: {len(r.removed_dirs)}",
        ]

    def _open_folders(self) -> dict[str, Path]:
        root = self.root_row.path()
        if not root:
            return {}
        return {"Root Folder": root, "Fuji Folder": self._derived_paths(root)[0]}

    def _history_folders(self) -> dict[str, Path]:
        root = self.root_row.path()
        return {"Root": root} if root else {}
