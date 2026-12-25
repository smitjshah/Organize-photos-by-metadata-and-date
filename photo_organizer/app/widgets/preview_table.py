"""Filterable, searchable table of every planned/performed action (dry-run preview)."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, SearchLineEdit, SegmentedWidget, TableView

from photo_organizer.engine.report import PlanItem

_COLUMNS = ("Type", "File", "Destination / note", "Date from")
_LABELS = {"fuji": "Fuji", "photos": "Photos", "other": "Photos", "duplicate": "Duplicate", "raf": "RAF", "error": "Error"}
_RAF_TEXT = {"delete": "Will be permanently deleted", "recycle": "Will be moved to the Recycle Bin"}
_COLORS = {
    "fuji": QColor("#3A96DD"), "photos": QColor("#2E9E5B"), "other": QColor("#2E9E5B"),
    "duplicate": QColor("#C98A00"), "raf": QColor("#8764B8"), "error": QColor("#D13438"),
}
FILTERS = (
    ("all", "All"), ("fuji", "Fuji"), ("photos", "Photos"),
    ("duplicate", "Duplicates"), ("raf", "RAF"), ("attention", "Needs attention"),
)


class PlanModel(QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self._items: list[PlanItem] = []

    def set_items(self, items: list[PlanItem]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()

    def item_at(self, row: int) -> PlanItem:
        return self._items[row]

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return _COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        it = self._items[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return _LABELS.get(it.category, it.category)
            if col == 1:
                return it.name
            if col == 2:
                if it.category == "raf":
                    return it.dest or _RAF_TEXT.get(it.note, it.note)  # dest is set when held in RAF_temp
                return it.dest or it.note
            return it.date_source
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [f"From: {it.src}"]
            if it.dest:
                lines.append(f"To:   {it.dest}")
            if it.note:
                lines.append(it.note)
            return "\n".join(lines)
        if role == Qt.ItemDataRole.ForegroundRole and col == 0:
            return _COLORS.get(it.category)
        return None


class PlanProxy(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self._group = "all"
        self._text = ""

    def _refilter(self) -> None:
        if hasattr(self, "beginFilterChange"):  # Qt >= 6.9
            self.beginFilterChange()
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.invalidateFilter()

    def set_group(self, group: str) -> None:
        self._group = group
        self._refilter()

    def set_text(self, text: str) -> None:
        self._text = text.strip().lower()
        self._refilter()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        it: PlanItem = self.sourceModel().item_at(row)
        g = self._group
        if g == "attention":
            if not it.attention:
                return False
        elif g == "photos":
            if it.category not in ("photos", "other"):
                return False
        elif g != "all" and it.category != g:
            return False
        if self._text:
            hay = f"{it.name} {it.src} {it.dest} {it.note}".lower()
            return self._text in hay
        return True


class PreviewPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = PlanModel()
        self._proxy = PlanProxy()
        self._proxy.setSourceModel(self._model)

        self.filter_bar = SegmentedWidget()
        for key, label in FILTERS:
            self.filter_bar.addItem(key, label, onClick=lambda *_, k=key: self._proxy.set_group(k))  # *_ swallows the "checked" bool
        self.filter_bar.setCurrentItem("all")

        self.search = SearchLineEdit()
        self.search.setPlaceholderText("Search files…")
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(self._proxy.set_text)

        self.count_label = BodyLabel("")

        top = QHBoxLayout()
        top.addWidget(self.filter_bar)
        top.addStretch(1)
        top.addWidget(self.search)

        self.table = TableView()
        self.table.setModel(self._proxy)
        self.table.verticalHeader().hide()
        self.table.setBorderVisible(True)
        self.table.setBorderRadius(8)
        self.table.setEditTriggers(TableView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(TableView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 108)
        self.table.setColumnWidth(1, 260)
        self.table.setColumnWidth(3, 100)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.count_label)

        self._proxy.rowsInserted.connect(self._update_count)
        self._proxy.rowsRemoved.connect(self._update_count)
        self._proxy.modelReset.connect(self._update_count)
        self._proxy.layoutChanged.connect(self._update_count)
        self.clear()

    def set_plan(self, items: list[PlanItem]) -> None:
        self._model.set_items(items)
        counts = {k: 0 for k, _ in FILTERS}
        counts["all"] = len(items)
        for it in items:
            key = "photos" if it.category in ("photos", "other") else it.category
            if key in counts:
                counts[key] += 1
            if it.attention:
                counts["attention"] += 1
        for key, label in FILTERS:
            self.filter_bar.setItemText(key, f"{label} ({counts[key]:,})")
        self._update_count()

    def clear(self) -> None:
        self.set_plan([])

    def _update_count(self, *args) -> None:
        shown, total = self._proxy.rowCount(), self._model.rowCount()
        self.count_label.setText(f"Showing {shown:,} of {total:,}" if total else "Nothing to show yet — run a dry run to preview every change.")
