"""Persistent run history (most recent first), used by the History screen."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from photo_organizer.app.settings import KEY_HISTORY, AppSettings

MAX_ENTRIES = 50


@dataclass
class HistoryEntry:
    when: str
    flow: str            # "Sort New Photos" | "Sort From Scratch"
    live: bool
    summary: str
    report: str = ""
    journal: str = ""
    undone: bool = False
    folders: dict[str, str] = field(default_factory=dict)


def make_entry(flow: str, live: bool, summary: str, report: Path | None, journal: Path | None, folders: dict[str, Path]) -> HistoryEntry:
    return HistoryEntry(
        when=datetime.now().strftime("%Y-%m-%d %H:%M"),
        flow=flow, live=live, summary=summary,
        report=str(report) if report else "",
        journal=str(journal) if journal else "",
        folders={k: str(v) for k, v in folders.items()},
    )


class HistoryStore:
    def __init__(self, settings: AppSettings | None = None) -> None:
        self._settings = settings or AppSettings()

    def load(self) -> list[HistoryEntry]:
        out: list[HistoryEntry] = []
        for raw in self._settings.get_json(KEY_HISTORY, []):
            try:
                out.append(HistoryEntry(**raw))
            except TypeError:
                continue
        return out

    def _save(self, entries: list[HistoryEntry]) -> None:
        self._settings.set_json(KEY_HISTORY, [asdict(e) for e in entries[:MAX_ENTRIES]])

    def add(self, entry: HistoryEntry) -> None:
        self._save([entry] + self.load())

    def mark_undone(self, journal: str) -> None:
        entries = self.load()
        for e in entries:
            if e.journal == journal:
                e.undone = True
        self._save(entries)

    def clear(self) -> None:
        self._save([])
