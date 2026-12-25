from __future__ import annotations

from pathlib import Path

import pytest

from photo_organizer.engine import dedup, fsops
from photo_organizer.engine import organize_pipeline, sort_pipeline
from photo_organizer.engine.collect import collect
from photo_organizer.engine.journal import new_journal_path, read_journal
from photo_organizer.engine.progress import CancelToken, PipelineCancelled, ProgressEvent
from photo_organizer.engine.undo import undo_journal
from photo_organizer.engine.validation import has_errors, validate_root, validate_sort_paths
from photo_organizer.tests.fixtures.make_sample_tree import (
    build_organize_sample, build_sort_sample, make_bytes_file,
)


class Collect:
    def __init__(self):
        self.events: list[ProgressEvent] = []

    def emit(self, e: ProgressEvent) -> None:
        self.events.append(e)

    def kinds(self):
        return [e.kind for e in self.events]


def _snapshot(base: Path) -> dict[str, bytes]:
    return {str(p.relative_to(base)): p.read_bytes() for p in base.rglob("*") if p.is_file()}


# ---------- live scan / index progress ----------

def test_index_and_scan_emit_live_counts(tmp_path: Path):
    for i in range(450):
        make_bytes_file(tmp_path / "lib" / f"d{i % 5}" / f"f{i}.jpg", f"x{i}".encode())
    seen = []
    idx = dedup.build_size_index(tmp_path / "lib", on_progress=lambda n, w: seen.append(n))
    assert sum(len(v) for v in idx.values()) == 450
    assert seen[-1] == 450 and len(seen) >= 3  # ticks + final

    seen2 = []
    _, photos = collect(tmp_path / "lib", on_progress=lambda n, w: seen2.append(n))
    assert len(photos) == 450 and seen2[-1] == 450
    # tick must not fire repeatedly for the same count
    assert len(seen2) == len(set(seen2))


def test_sort_pipeline_emits_scan_events_with_stage(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    for i in range(300):
        make_bytes_file(paths["photos_dest"] / "2020" / "01" / f"e{i}.jpg", f"e{i}".encode())
    rep = Collect()
    sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], True, tmp_path / "r.txt", reporter=rep)
    scans = [e for e in rep.events if e.kind == "scan"]
    assert scans and scans[-1].stage == "Indexing Photos destination"
    assert scans[-1].current >= 300


def test_cancel_during_indexing_is_prompt(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    token = CancelToken()
    token.cancel()
    with pytest.raises(PipelineCancelled):
        dedup.build_size_index(paths["photos_dest"], cancel=token)


def test_cancel_during_md5(tmp_path: Path):
    f = tmp_path / "big.bin"
    f.write_bytes(b"0" * (3 << 20))
    token = CancelToken()
    token.cancel()
    with pytest.raises(PipelineCancelled):
        dedup.md5(f, cancel=token)


def test_cancel_mid_hash_does_not_become_a_file_error(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    token = CancelToken()
    token.cancel()
    with pytest.raises(PipelineCancelled):
        sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False,
                              tmp_path / "r.txt", cancel_token=token)


# ---------- dedup correctness ----------

def test_source_inside_destination_is_not_a_duplicate_of_itself(tmp_path: Path):
    photos = tmp_path / "photos"
    source = photos / "incoming"
    fuji = tmp_path / "fuji"
    make_bytes_file(source / "a.jpg", b"unique-a")
    res = sort_pipeline.process(source, fuji, photos, False, tmp_path / "r.txt")
    assert res.duplicates == []
    assert len(res.photos_moved) == 1


def test_identical_files_in_one_batch_dedup_same_in_dry_and_live(tmp_path: Path):
    def build(base):
        s, f, p = base / "s", base / "f", base / "p"
        f.mkdir(parents=True); p.mkdir(parents=True)
        make_bytes_file(s / "one.jpg", b"same-bytes")
        make_bytes_file(s / "two.jpg", b"same-bytes")
        return s, f, p

    s, f, p = build(tmp_path / "dry")
    dry = sort_pipeline.process(s, f, p, True, tmp_path / "dry.txt")
    s2, f2, p2 = build(tmp_path / "live")
    live = sort_pipeline.process(s2, f2, p2, False, tmp_path / "live.txt")
    assert len(dry.duplicates) == len(live.duplicates) == 1
    assert len(dry.photos_moved) == len(live.photos_moved) == 1


def test_organize_only_hashes_on_size_collision(tmp_path: Path, monkeypatch):
    base = build_organize_sample(tmp_path)
    calls = []
    real = dedup.md5
    monkeypatch.setattr(dedup, "md5", lambda p, *a, **k: (calls.append(p), real(p, *a, **k))[1])
    organize_pipeline.process(base["root"], base["fuji_root"], base["review"], tmp_path / "r.txt", True)
    hashed = {Path(c).name for c in calls}
    # files with a unique byte size are never hashed at all
    assert not hashed & {"unknown.jpg", "VID_20230801_120000.mp4", "Snapchat-2080090122.mp4"}
    assert {"DSCF2002.JPG", "DSCF2002_copy.JPG"} <= hashed


def test_organize_dry_and_live_agree(tmp_path: Path):
    a = build_organize_sample(tmp_path / "a")
    b = build_organize_sample(tmp_path / "b")
    dry = organize_pipeline.process(a["root"], a["fuji_root"], a["review"], tmp_path / "ra.txt", True)
    live = organize_pipeline.process(b["root"], b["fuji_root"], b["review"], tmp_path / "rb.txt", False)
    assert len(dry.fuji_dup) == len(live.fuji_dup) == 1
    assert len(dry.plan) == len(live.plan)


# ---------- RAF handling ----------

def test_raf_keep_leaves_files(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    res = sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False,
                                tmp_path / "r.txt", raf_action="keep")
    assert (paths["source"] / "DSCF9999.RAF").exists()
    assert res.raf_deleted == []
    assert res.source_leftovers == []


def test_raf_recycle_uses_recycle_bin(tmp_path: Path, monkeypatch):
    paths = build_sort_sample(tmp_path)
    recycled = []
    monkeypatch.setattr(fsops, "send_to_recycle_bin", lambda p: (recycled.append(p), p.unlink()))
    jp = new_journal_path("sort", tmp_path / "j")
    res = sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False,
                                tmp_path / "r.txt", raf_action="recycle", journal_path=jp)
    assert [p.name for p in recycled] == ["DSCF9999.RAF"]
    assert read_journal(jp).rafs[0][1] == "recycled"
    assert res.raf_deleted == ["DSCF9999.RAF"]


def test_invalid_raf_action_rejected(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    with pytest.raises(ValueError):
        sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], True,
                              tmp_path / "r.txt", raf_action="shred")


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Recycle Bin is Windows-only")
def test_real_recycle_bin_roundtrip(tmp_path: Path):
    f = tmp_path / "x.raf"
    f.write_bytes(b"x")
    fsops.send_to_recycle_bin(f)
    assert not f.exists()


# ---------- journal + undo ----------

def test_sort_live_run_then_undo_restores_everything_but_deleted_raf(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    before = _snapshot(tmp_path)
    jp = new_journal_path("sort", tmp_path / "journals")
    res = sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False,
                                tmp_path / "r.txt", raf_action="delete", journal_path=jp)
    assert res.journal_path == jp and jp.exists()
    assert (paths["fuji_dest"] / "2024").exists()

    u = undo_journal(jp)
    assert u.failed == [] and u.missing == []
    assert u.raf_unrecoverable == 1
    after = _snapshot(tmp_path)
    for rel, data in before.items():
        if rel.endswith(".RAF"):
            continue
        assert after.get(rel) == data, rel
    # no empty year/month folders left behind in the destinations
    assert not (paths["fuji_dest"] / "2024").exists()
    assert read_journal(jp).undone is True


def test_organize_live_run_then_undo(tmp_path: Path):
    p = build_organize_sample(tmp_path)
    before = _snapshot(tmp_path)
    jp = new_journal_path("organize", tmp_path / "journals")
    organize_pipeline.process(p["root"], p["fuji_root"], p["review"], tmp_path / "r.txt", False,
                              raf_action="keep", journal_path=jp)
    u = undo_journal(jp)
    assert u.failed == []
    after = _snapshot(tmp_path / "root")
    for rel, data in before.items():
        if rel.startswith("root"):
            assert after.get(str(Path(rel).relative_to("root"))) == data, rel


def test_undo_dry_run_changes_nothing_and_does_not_mark_done(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, tmp_path / "r.txt", journal_path=jp)
    snap = _snapshot(tmp_path)
    u = undo_journal(jp, dry_run=True)
    assert len(u.restored) > 0
    assert _snapshot(tmp_path) == snap
    assert read_journal(jp).undone is False


def test_undo_never_overwrites_a_file_recreated_at_original_path(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, tmp_path / "r.txt", journal_path=jp)
    make_bytes_file(paths["source"] / "IMG_2001.JPG", b"a different new file")
    undo_journal(jp)
    assert (paths["source"] / "IMG_2001.JPG").read_bytes() == b"a different new file"
    assert (paths["source"] / "IMG_2001_1.JPG").exists()


def test_undo_skips_files_the_user_already_moved(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, tmp_path / "r.txt", journal_path=jp)
    (paths["fuji_dest"] / "2024" / "03" / "2024-03-15_DSCF1001.JPG").unlink()
    u = undo_journal(jp)
    assert len(u.missing) == 1 and u.failed == []


def test_torn_journal_line_does_not_block_undo(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, tmp_path / "r.txt", journal_path=jp)
    with open(jp, "a", encoding="utf-8") as f:
        f.write('{"type": "move", "src": "C:\\\\tru')
    assert len(read_journal(jp).moves) > 0


def test_cancelled_live_run_still_leaves_usable_journal(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    token = CancelToken()

    class R:
        n = 0

        def emit(self, e):
            if e.kind == "moved":
                R.n += 1
                if R.n == 2:
                    token.cancel()

    with pytest.raises(PipelineCancelled):
        sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False,
                              tmp_path / "r.txt", reporter=R(), cancel_token=token, journal_path=jp)
    assert len(read_journal(jp).moves) >= 2
    undo_journal(jp)
    assert (paths["source"] / "DSCF1001.JPG").exists()
    assert (paths["source"] / "IMG_2001.JPG").exists()


# ---------- plan rows ----------

def test_plan_rows_cover_every_outcome(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    res = sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], True, tmp_path / "r.txt")
    cats = [i.category for i in res.plan]
    assert cats.count("fuji") == 1 and cats.count("photos") == 5
    assert cats.count("duplicate") == 1 and cats.count("raf") == 1
    attn = {i.name for i in res.plan if i.attention}
    assert {"unknown.jpg", "Snapchat-2080090122.mp4"} <= attn


# ---------- empty dirs ----------

def test_dry_run_empty_dir_removal_counts_nested_empty_parents(tmp_path: Path):
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    dry = fsops.remove_empty_dirs(tmp_path, set(), True)
    assert {d.name for d in dry} == {"a", "b", "c"}
    live = fsops.remove_empty_dirs(tmp_path, set(), False)
    assert {d.name for d in live} == {"a", "b", "c"}


# ---------- validation ----------

def test_validation_rules(tmp_path: Path):
    src, f, p = tmp_path / "s", tmp_path / "f", tmp_path / "p"
    src.mkdir()
    assert has_errors(validate_sort_paths(None, f, p))
    assert has_errors(validate_sort_paths(tmp_path / "nope", f, p))
    assert has_errors(validate_sort_paths(src, src, p))
    assert has_errors(validate_sort_paths(src, f, f))
    ok = validate_sort_paths(src, f, p)
    assert not has_errors(ok) and any("will be created" in i.message for i in ok)
    nested = tmp_path / "p2"; (nested / "in").mkdir(parents=True)
    assert not has_errors(validate_sort_paths(nested / "in", f, nested))
    assert has_errors(validate_root(None)) and has_errors(validate_root(tmp_path / "x"))
    assert has_errors(validate_root(Path(tmp_path.anchor)))
    assert not has_errors(validate_root(tmp_path))


def test_undo_leaves_alone_a_file_that_changed_since_the_run(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, tmp_path / "r.txt", journal_path=jp)
    moved = paths["fuji_dest"] / "2024" / "03" / "2024-03-15_DSCF1001.JPG"
    moved.write_bytes(b"user edited this file afterwards")
    u = undo_journal(jp)
    assert str(moved) in u.changed
    assert moved.read_bytes() == b"user edited this file afterwards"
    assert not (paths["source"] / "DSCF1001.JPG").exists()


def test_zero_move_live_run_leaves_no_journal(tmp_path: Path):
    s, f, p = tmp_path / "s", tmp_path / "f", tmp_path / "p"
    for d in (s, f, p):
        d.mkdir()
    jp = new_journal_path("sort", tmp_path / "j")
    res = sort_pipeline.process(s, f, p, False, tmp_path / "r.txt", journal_path=jp)
    assert res.journal_path is None and not jp.exists()


def test_journal_write_failure_aborts_the_run_instead_of_becoming_a_file_error(tmp_path: Path, monkeypatch):
    from photo_organizer.engine import journal as jmod
    paths = build_sort_sample(tmp_path)

    def boom(self, *a, **k):
        raise jmod.JournalError("disk full")

    monkeypatch.setattr(jmod.JournalWriter, "record_move", boom)
    with pytest.raises(jmod.JournalError):
        sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False,
                              tmp_path / "r.txt", journal_path=new_journal_path("sort", tmp_path / "j"))


def test_unresolved_source_spelling_inside_destination_is_still_excluded(tmp_path: Path):
    photos = tmp_path / "photos"
    source = photos / "New"
    make_bytes_file(source / "a.jpg", b"unique-a")
    odd = photos / "New" / ".." / "New"
    res = sort_pipeline.process(odd, tmp_path / "fuji", photos, False, tmp_path / "r.txt")
    assert res.duplicates == [] and len(res.photos_moved) == 1


def test_previous_run_report_in_source_is_not_a_leftover(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    report = paths["source"] / "sort_report.txt"
    report.write_text("old report", encoding="utf-8")
    res = sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, report)
    assert res.source_leftovers == []
