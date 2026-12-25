"""Pre-flight checks on user-selected folders, shown before any run starts."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Issue:
    severity: str  # "error" blocks a run; "warning" is advisory
    message: str


def _norm(p: Path) -> Path:
    try:
        return p.resolve()
    except (OSError, RuntimeError, ValueError):
        return p


def _safe(check, default: bool = False) -> bool:
    """exists()/is_dir() can raise on denied, disconnected or malformed paths."""
    try:
        return bool(check())
    except (OSError, ValueError):
        return default


def _basic(label: str, p: Path) -> str:
    """Problems that make any path unusable; "" when fine."""
    if not p.is_absolute():
        return f"{label}: enter a full path such as D:\\Photos (got \"{p}\")."
    if not _safe(Path(p.anchor).exists):
        return f"{label}: drive or network share {p.anchor} is not available."
    return ""


def _key(p: Path) -> Path:
    return Path(os.path.normcase(str(p)))


def _same(a: Path, b: Path) -> bool:
    return _key(a) == _key(b)


def _inside(child: Path, parent: Path) -> bool:
    try:
        return not _same(child, parent) and _key(child).is_relative_to(_key(parent))
    except ValueError:
        return False


def validate_sort_paths(source: Path | None, fuji: Path | None, photos: Path | None) -> list[Issue]:
    issues: list[Issue] = []
    if source is None or fuji is None or photos is None:
        return [Issue("error", "Select the Source, Fuji and Photos folders.")]
    for label, p in (("Source", source), ("Fuji destination", fuji), ("Photos destination", photos)):
        problem = _basic(label, p)
        if problem:
            issues.append(Issue("error", problem))
    if issues:
        return issues
    source, fuji, photos = _norm(source), _norm(fuji), _norm(photos)

    if not _safe(source.is_dir):
        issues.append(Issue("error", f"Source folder not found: {source}"))
    elif not os.access(source, os.W_OK):
        issues.append(Issue("warning", "Source folder may be read-only; files could not be moved out of it."))

    for label, dest in (("Fuji", fuji), ("Photos", photos)):
        if _same(dest, source):
            issues.append(Issue("error", f"{label} destination cannot be the same folder as Source."))
        elif _inside(dest, source):
            issues.append(Issue("warning", f"{label} destination is inside Source; it will be left in place but is unusual."))
        elif _safe(dest.is_file) or any(_safe(a.is_file) for a in dest.parents):
            issues.append(Issue("error", f"{label} destination is a file, not a folder."))
        elif not _safe(dest.exists):
            issues.append(Issue("warning", f"{label} destination does not exist yet and will be created."))
        elif _inside(source, dest):
            issues.append(Issue("warning", f"Source is inside the {label} destination; source files are excluded when checking duplicates."))

    if _same(fuji, photos):
        issues.append(Issue("error", "Fuji and Photos destinations must be different folders."))
    elif _inside(fuji, photos) or _inside(photos, fuji):
        issues.append(Issue("warning", "One destination is inside the other; duplicate checks will span both."))
    return issues


def validate_root(root: Path | None) -> list[Issue]:
    if root is None:
        return [Issue("error", "Select the Root folder.")]
    problem = _basic("Root", root)
    if problem:
        return [Issue("error", problem)]
    root = _norm(root)
    issues: list[Issue] = []
    if not _safe(root.is_dir):
        return [Issue("error", f"Root folder not found: {root}")]
    if root.parent == root:
        issues.append(Issue("error", "Root cannot be a drive root; pick your photo library folder."))
    elif _same(root, _norm(Path.home())):
        issues.append(Issue("error", "Root cannot be your home folder; pick your photo library folder."))
    windir = os.environ.get("SystemRoot")
    program_dirs = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)")]
    for system in filter(None, [windir, *program_dirs]):
        s = Path(system)
        if _same(root, s) or _inside(root, s) or _inside(s, root):
            issues.append(Issue("error", "Root contains or is inside a Windows system folder."))
            break
    if not os.access(root, os.W_OK):
        issues.append(Issue("warning", "Root folder may be read-only."))
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)
