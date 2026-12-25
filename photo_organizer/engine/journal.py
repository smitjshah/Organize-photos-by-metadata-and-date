"""Append-only move journal so a live run can be undone.

Format: JSON Lines. First line is a header; every later line is one completed
action. Lines are flushed as they are written, so a crash or a Cancel mid-run
still leaves a journal covering everything that actually happened.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

JOURNAL_VERSION = 1


def default_journal_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "PhotoOrganizer" / "journals"


def new_journal_path(flow: str, directory: Path | None = None) -> Path:
    directory = directory or default_journal_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = directory / f"{stamp}_{flow}.jsonl"
    i = 1
    while path.exists():
        path = directory / f"{stamp}_{flow}_{i}.jsonl"
        i += 1
    return path


class JournalError(Exception):
    """The undo journal could not be written. Fatal: continuing would move files that can't be undone."""


class NullJournal:
    path: Path | None = None

    def record_move(self, kind: str, src: Path, dst: Path) -> None: ...
    def record_raf(self, path: Path, how: str) -> None: ...
    def close(self) -> None: ...
    def __enter__(self): return self
    def __exit__(self, *exc): self.close()


class JournalWriter(NullJournal):
    def __init__(self, path: Path, flow: str, roots: list[Path]) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._entries = 0
        try:
            self._f = open(path, "w", encoding="utf-8", errors="surrogatepass")
        except OSError as e:
            raise JournalError(f"Cannot create undo journal {path}: {e}") from e
        self._write({
            "type": "header", "version": JOURNAL_VERSION, "flow": flow,
            "started": datetime.now().isoformat(timespec="seconds"),
            "roots": [str(r) for r in roots],
        })

    def _write(self, obj: dict[str, Any]) -> None:
        try:
            self._f.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self._f.flush()
        except OSError as e:
            raise JournalError(f"Cannot write undo journal {self.path}: {e}") from e
        if obj.get("type") != "header":
            self._entries += 1

    def record_move(self, kind: str, src: Path, dst: Path) -> None:
        try:
            size = dst.stat().st_size
        except OSError:
            size = None
        self._write({"type": "move", "kind": kind, "src": str(src), "dst": str(dst), "size": size})

    def record_raf(self, path: Path, how: str) -> None:
        self._write({"type": "raf", "path": str(path), "how": how})

    def close(self) -> None:
        if not self._f.closed:
            self._f.close()
            if self._entries == 0:
                try:
                    self.path.unlink()  # nothing happened: don't leave an empty journal behind
                except OSError:
                    pass


@dataclass
class JournalData:
    path: Path
    flow: str = ""
    started: str = ""
    roots: list[Path] = field(default_factory=list)
    moves: list[tuple[str, Path, Path]] = field(default_factory=list)  # (kind, src, dst)
    sizes: list[int | None] = field(default_factory=list)              # parallel to moves
    rafs: list[tuple[Path, str]] = field(default_factory=list)  # (path, how)
    undone: bool = False


def read_journal(path: Path) -> JournalData:
    data = JournalData(path=path)
    with open(path, "r", encoding="utf-8", errors="surrogatepass") as f:
        try:
            for line in f:
                _read_line(data, line.strip())
        except UnicodeDecodeError:
            pass  # damaged tail: keep what was readable
    return data


def _read_line(data: JournalData, line: str) -> None:
    if not line:
        return
    try:
        obj = json.loads(line)
        t = obj.get("type")
        if t == "header":
            data.flow = obj.get("flow", "")
            data.started = obj.get("started", "")
            data.roots = [Path(r) for r in obj.get("roots", [])]
        elif t == "move":
            src, dst = Path(obj["src"]), Path(obj["dst"])
            data.moves.append((obj.get("kind", ""), src, dst))
            data.sizes.append(obj.get("size"))
        elif t == "raf":
            data.rafs.append((Path(obj["path"]), obj.get("how", "")))
        elif t == "undone":
            data.undone = True
    except (json.JSONDecodeError, AttributeError, KeyError, TypeError):
        return  # a torn or damaged line must not block undo of everything else


def mark_undone(path: Path) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "undone", "at": datetime.now().isoformat(timespec="seconds")}) + "\n")
