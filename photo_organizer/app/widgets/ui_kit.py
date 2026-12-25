"""Small reusable visual building blocks: stat tiles, stage stepper, inline banner."""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, SimpleCardWidget, StrongBodyLabel, themeColor

# (light-theme colour, dark-theme colour) pairs, tuned for contrast on Fluent surfaces.
GREEN = (QColor("#107C10"), QColor("#6CCB5F"))
AMBER = (QColor("#9D5D00"), QColor("#FCE100"))
RED = (QColor("#C42B1C"), QColor("#FF99A4"))
MUTED = (QColor("#605E5C"), QColor("#A19F9D"))
NEUTRAL = (QColor("#1B1B1B"), QColor("#FFFFFF"))


def set_color(label, pair) -> None:
    label.setTextColor(pair[0], pair[1])


def set_font(label, px: int | None = None, bold: bool | None = None) -> None:
    """Resize/bold a qfluentwidgets label without a stylesheet (a stylesheet would wipe its theme colour)."""
    f = QFont(label.font())
    if px is not None:
        f.setPixelSize(px)
    if bold is not None:
        f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    label.setFont(f)


class StatTile(SimpleCardWidget):
    """Big number + caption, e.g. "1,204 / Fuji"."""

    def __init__(self, caption: str, tone=NEUTRAL, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(78)
        self._tone = tone
        self.value_label = StrongBodyLabel("0")
        set_font(self.value_label, 24, True)
        set_color(self.value_label, tone)
        self.caption_label = CaptionLabel(caption)
        set_color(self.caption_label, MUTED)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(0)
        layout.addWidget(self.value_label)
        layout.addWidget(self.caption_label)

    def set_value(self, value: int) -> None:
        self.value_label.setText(f"{value:,}")
        # dim zero values so the eye goes to what actually happened
        set_color(self.value_label, self._tone if value else MUTED)


class StageStepper(QWidget):
    """Horizontal "Scan › RAF › Index › Sort › Finish" indicator.

    steps: [(label, (stage names that belong to this step, ...)), ...]
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._steps: list[tuple[str, tuple[str, ...]]] = []
        self._labels: list[CaptionLabel] = []
        self._seps: list[CaptionLabel] = []

    def set_steps(self, steps: list[tuple[str, tuple[str, ...]]]) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._steps = steps
        self._labels, self._seps = [], []
        for i, (label, _) in enumerate(steps):
            lab = BodyLabel(label)
            self._labels.append(lab)
            self._layout.addWidget(lab)
            if i < len(steps) - 1:
                sep = CaptionLabel("›")
                set_color(sep, MUTED)
                self._seps.append(sep)
                self._layout.addWidget(sep)
        self._layout.addStretch(1)
        self.update_state("")

    def _index_of(self, stage: str) -> int:
        for i, (_, stages) in enumerate(self._steps):
            if stage in stages:
                return i
        return -1

    def update_state(self, stage: str) -> None:
        all_done = stage == "Done"
        active = -1 if (all_done or not stage) else self._index_of(stage)
        for i, lab in enumerate(self._labels):
            base = self._steps[i][0]
            if all_done or (0 <= active and i < active):
                lab.setText(f"✓ {base}")
                set_color(lab, GREEN)
                set_font(lab, bold=False)
            elif i == active:
                lab.setText(f"● {base}")
                lab.setTextColor(themeColor(), themeColor().lighter(130))
                set_font(lab, bold=True)
            else:
                lab.setText(f"○ {base}")
                set_color(lab, MUTED)
                set_font(lab, bold=False)


class Banner(SimpleCardWidget):
    """Inline message strip (info / warning / error) used for pre-flight validation."""

    TONES = {"error": (RED, "✕"), "warning": (AMBER, "⚠"), "info": (MUTED, "ℹ")}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(14, 8, 14, 8)
        self._layout.setSpacing(2)
        self._labels: list[BodyLabel] = []
        self.hide()

    def set_messages(self, items: list[tuple[str, str]]) -> None:
        """items: [(severity, message)]. Empty list hides the banner."""
        for lab in self._labels:
            self._layout.removeWidget(lab)
            lab.deleteLater()
        self._labels = []
        for severity, message in items:
            pair, glyph = self.TONES.get(severity, self.TONES["info"])
            lab = BodyLabel(f"{glyph}  {message}")
            lab.setWordWrap(True)
            set_color(lab, pair)
            self._layout.addWidget(lab)
            self._labels.append(lab)
        self.setVisible(bool(items))


def fmt_duration(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
