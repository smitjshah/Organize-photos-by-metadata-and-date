"""Default RAF handling: set aside in RAF_temp, never deleted, undoable."""

from __future__ import annotations

from pathlib import Path

from photo_organizer.engine import organize_pipeline, sort_pipeline
from photo_organizer.engine.journal import new_journal_path
from photo_organizer.engine.undo import undo_journal
from photo_organizer.tests.fixtures.make_sample_tree import build_sort_sample, make_bytes_file


def test_sort_default_moves_raf_to_raf_temp_and_undo_restores(tmp_path: Path):
    p = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    res = sort_pipeline.process(p["source"], p["fuji_dest"], p["photos_dest"], False, tmp_path / "r.txt", journal_path=jp)
    held = p["source"] / "RAF_temp" / "DSCF9999.RAF"
    assert held.read_bytes() == b"raw-fuji-file" and res.source_leftovers == []
    undo_journal(jp)
    assert (p["source"] / "DSCF9999.RAF").exists() and not held.parent.exists()


def test_scratch_keeps_same_named_rafs_and_never_rescans_raf_temp(tmp_path: Path):
    root = tmp_path / "root"
    make_bytes_file(root / "a" / "X.RAF", b"one")
    make_bytes_file(root / "b" / "X.RAF", b"two")
    make_bytes_file(root / "incoming" / "RAF_temp" / "Y.RAF", b"held by an earlier Sort New run")

    def run(dry, **kw):
        return organize_pipeline.process(root, root / "Fuji", root / "review", tmp_path / "r.txt", dry, **kw)

    dry = run(True)
    assert sorted(Path(i.dest).name for i in dry.plan) == ["X.RAF", "X_1.RAF"]
    run(False)
    held = sorted(f.read_bytes() for f in (root / "RAF_temp").iterdir())
    assert held == [b"one", b"two"]
    again = run(False, raf_action="delete")  # held files are out of reach of later runs
    assert again.raf_deleted == []
    assert (root / "incoming" / "RAF_temp" / "Y.RAF").exists()
