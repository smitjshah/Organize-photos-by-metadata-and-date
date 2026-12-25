"""Final confirmation before a live (potentially destructive) run.

Shown only after a dry run has completed (see app.state.DryRunGateState).
Always modal by design -- this is the one deliberate blocking interruption
in the app, since a live run can delete RAF files and move tens of thousands
of files.
"""

from __future__ import annotations

from PySide6.QtWidgets import QWidget
from qfluentwidgets import MessageBox

_RAF_WARNING = {
    "hold": "RAF files will be moved to a RAF_temp folder. Delete it yourself when you're sure.",
    "delete": "RAF files will be PERMANENTLY deleted (not sent to the Recycle Bin).",
    "recycle": "RAF files will be moved to the Recycle Bin.",
    "keep": "RAF files will be left where they are.",
}


def build_confirm_text(summary_lines: list[str], raf_action: str, undo_available: bool = True) -> str:
    lines = list(summary_lines)
    lines.append("")
    lines.append(_RAF_WARNING.get(raf_action, ""))
    if undo_available:
        lines.append("Moves can be reversed afterwards from History (Undo).")
    return "\n".join(l for l in lines if l is not None)


def confirm_live_run(parent: QWidget | None, summary_lines: list[str], raf_action: str = "hold") -> bool:
    """Show the confirmation dialog. Returns True only if the user explicitly confirms."""
    box = MessageBox("Run live?", build_confirm_text(summary_lines, raf_action), parent.window() if parent else None)
    box.yesButton.setText("Run Live")
    box.cancelButton.setText("Cancel")
    return bool(box.exec())
