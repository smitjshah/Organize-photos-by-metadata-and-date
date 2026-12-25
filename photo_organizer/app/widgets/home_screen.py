"""Home screen — hero, one card per flow, safety highlights, recent activity."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CardWidget, FluentIcon, IconWidget, PrimaryPushButton,
    SimpleCardWidget, StrongBodyLabel, SubtitleLabel, TitleLabel,
)

from photo_organizer.app.history import HistoryStore
from photo_organizer.app.widgets.ui_kit import MUTED, set_color


class _FeatureCard(CardWidget):
    def __init__(self, icon: FluentIcon, title: str, description: str, bullets: list[str], cta: str,
                 on_click: Callable[[], None]) -> None:
        super().__init__()
        self.setMinimumHeight(230)

        icon_widget = IconWidget(icon, self)
        icon_widget.setFixedSize(34, 34)

        title_label = SubtitleLabel(title)
        desc_label = BodyLabel(description)
        desc_label.setWordWrap(True)
        set_color(desc_label, MUTED)

        btn = PrimaryPushButton(cta)
        btn.clicked.connect(on_click)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(8)
        layout.addWidget(icon_widget)
        layout.addWidget(title_label)
        layout.addWidget(desc_label)
        for b in bullets:
            layout.addWidget(CaptionLabel(f"✓  {b}"))
        layout.addStretch(1)
        layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)


class _Pill(SimpleCardWidget):
    def __init__(self, icon: FluentIcon, title: str, text: str) -> None:
        super().__init__()
        ic = IconWidget(icon, self)
        ic.setFixedSize(22, 22)
        t = StrongBodyLabel(title)
        d = CaptionLabel(text)
        d.setWordWrap(True)
        set_color(d, MUTED)
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(t)
        col.addWidget(d)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)
        row.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(col, 1)


class HomeScreen(QWidget):
    def __init__(self, on_sort_new: Callable[[], None], on_sort_scratch: Callable[[], None],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeScreen")

        heading = TitleLabel("Photo Organizer")
        subheading = BodyLabel("Sort photos and videos by when they were taken and what camera took them.")
        set_color(subheading, MUTED)

        sort_new_card = _FeatureCard(
            FluentIcon.SYNC, "Sort New Photos",
            "Drop fresh camera imports into a folder and file them into your libraries.",
            ["Fuji and other cameras routed separately", "Renamed YYYY-MM-DD_name, filed by year/month", "Duplicates set aside, never deleted"],
            "Get started", on_sort_new,
        )
        sort_scratch_card = _FeatureCard(
            FluentIcon.BROOM, "Sort From Scratch",
            "Reorganize an entire existing library in one pass.",
            ["Scans every subfolder", "Finds duplicates by content", "Cleans up empty folders"],
            "Get started", on_sort_scratch,
        )
        cards = QHBoxLayout()
        cards.setSpacing(20)
        cards.addWidget(sort_new_card, 1)
        cards.addWidget(sort_scratch_card, 1)

        pills = QHBoxLayout()
        pills.setSpacing(14)
        pills.addWidget(_Pill(FluentIcon.VIEW, "Preview first", "Dry runs show every change before any file moves."))
        pills.addWidget(_Pill(FluentIcon.HISTORY, "Undo anywhere", "Live runs are journaled; reverse them from History."))
        pills.addWidget(_Pill(FluentIcon.DELETE, "Safe RAW handling", "RAF files go to a RAF_temp folder until you decide."))

        self.recent_label = CaptionLabel("")
        set_color(self.recent_label, MUTED)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 30, 36, 30)
        layout.setSpacing(14)
        layout.addWidget(heading)
        layout.addWidget(subheading)
        layout.addSpacing(8)
        layout.addLayout(cards)
        layout.addLayout(pills)
        layout.addWidget(self.recent_label)
        layout.addStretch(1)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        entries = HistoryStore().load()
        if entries:
            e = entries[0]
            self.recent_label.setText(f"Last run: {e.flow} on {e.when} — {e.summary}")
        else:
            self.recent_label.setText("")
        super().showEvent(event)
