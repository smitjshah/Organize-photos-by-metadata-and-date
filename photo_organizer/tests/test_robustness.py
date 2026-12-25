"""Failure and corner cases found by the code audit."""

from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from photo_organizer.engine import fsops, metadata, organize_pipeline, sort_pipeline
from photo_organizer.engine.collect import collect
from photo_organizer.engine.dedup import find_duplicate
from photo_organizer.engine.journal import new_journal_path, read_journal
from photo_organizer.engine.undo import undo_journal
from photo_organizer.engine.validation import has_errors, validate_root, validate_sort_paths
from photo_organizer.tests.fixtures.make_sample_tree import build_sort_sample, make_bytes_file

REPO = Path(__file__).resolve().parents[2]
windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def _junction(target: Path, link: Path) -> None:
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


# ---------- never leave the chosen folder ----------

@windows
def test_scratch_run_never_follows_a_junction_out_of_root(tmp_path: Path):
    outside, root = tmp_path / "outside", tmp_path / "root"
    make_bytes_file(outside / "keep.jpg", b"not part of the library")
    make_bytes_file(outside / "keep.RAF", b"raw outside")
    (outside / "empty").mkdir()
    make_bytes_file(root / "a.jpg", b"inside")
    _junction(outside, root / "link")

    organize_pipeline.process(root, root / "Fuji", root / "review", tmp_path / "r.txt", False)
    assert (outside / "keep.jpg").exists() and (outside / "keep.RAF").exists()
    assert (outside / "empty").is_dir()
    assert os.path.exists(root / "link")


@windows
def test_same_file_reached_through_a_junction_is_not_a_duplicate(tmp_path: Path):
    make_bytes_file(tmp_path / "real" / "a.jpg", b"one file")
    _junction(tmp_path / "real", tmp_path / "alias")
    index = {8: [tmp_path / "alias" / "a.jpg"]}
    assert find_duplicate(tmp_path / "real" / "a.jpg", index) is None


# ---------- moving ----------

def test_move_never_overwrites(tmp_path: Path):
    make_bytes_file(tmp_path / "a", b"new")
    make_bytes_file(tmp_path / "b", b"old")
    with pytest.raises(FileExistsError):
        fsops.move_file(tmp_path / "a", tmp_path / "b")
    assert (tmp_path / "b").read_bytes() == b"old"


def _cross_volume(monkeypatch):
    real = os.rename

    def fake(a, b):
        if not str(a).endswith(".partial"):
            raise OSError(errno.EXDEV, "cross-device")
        real(a, b)

    monkeypatch.setattr(fsops.os, "rename", fake)


def test_cross_volume_move_copies_then_removes_source(tmp_path: Path, monkeypatch):
    _cross_volume(monkeypatch)
    make_bytes_file(tmp_path / "a.jpg", b"payload")
    os.chmod(tmp_path / "a.jpg", stat.S_IREAD)  # read-only source must still move
    fsops.move_file(tmp_path / "a.jpg", tmp_path / "b.jpg")
    assert not (tmp_path / "a.jpg").exists() and (tmp_path / "b.jpg").read_bytes() == b"payload"
    os.chmod(tmp_path / "b.jpg", stat.S_IWRITE)


def test_disk_full_mid_copy_keeps_source_and_leaves_nothing_behind(tmp_path: Path, monkeypatch):
    _cross_volume(monkeypatch)

    def half_copy(a, b):
        Path(b).write_bytes(b"pay")
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(fsops.shutil, "copy2", half_copy)
    make_bytes_file(tmp_path / "a.jpg", b"payload")
    with pytest.raises(OSError):
        fsops.move_file(tmp_path / "a.jpg", tmp_path / "b.jpg")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.jpg"]


# ---------- dry run predicts live ----------

def test_dry_run_predicts_collision_suffixes_and_emptied_folders(tmp_path: Path):
    def build(base):
        make_bytes_file(base / "cam1" / "IMG_20240101_1.jpg", b"first")
        make_bytes_file(base / "cam2" / "IMG_20240101_1.jpg", b"second!")
        return base

    a, b = build(tmp_path / "dry"), build(tmp_path / "live")
    dry = organize_pipeline.process(a, a / "Fuji", a / "review", tmp_path / "1.txt", True)
    live = organize_pipeline.process(b, b / "Fuji", b / "review", tmp_path / "2.txt", False)
    assert sorted(Path(i.dest).name for i in dry.plan) == sorted(Path(i.dest).name for i in live.plan)
    assert sorted(dry.removed_dirs) == sorted(live.removed_dirs) == ["cam1", "cam2"]


# ---------- metadata ----------

@pytest.mark.parametrize("name,expected", [
    ("IMG_20231301_then_2023-05-06.jpg", (2023, 5, 6)),   # first candidate invalid: keep looking
    ("Snapchat-2080090122.mp4", (2080, 9, 1)),
    ("IMG-20230101-WA0001.jpg", (2023, 1, 1)),
])
def test_filename_dates(name, expected):
    assert metadata._date_from_filename(name).timetuple()[:3] == expected


def test_digits_inside_a_longer_number_are_not_a_date():
    assert metadata._date_from_filename("received_1620190101999.jpg") is None


def test_exif_string_with_nul_padding_parses():
    assert metadata._parse_dt("2024:03:15 10:00:00\x00").year == 2024


def test_mac_sidecar_files_are_left_alone(tmp_path: Path):
    make_bytes_file(tmp_path / "._IMG.jpg", b"junk")
    make_bytes_file(tmp_path / "IMG.jpg", b"real")
    _, photos = collect(tmp_path)
    assert [p.name for p in photos] == ["IMG.jpg"]


# ---------- reports / journals ----------

def test_unwritable_report_does_not_fail_a_run_that_already_moved_files(tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    blocked = tmp_path / "report_is_a_dir"
    blocked.mkdir()
    jp = new_journal_path("sort", tmp_path / "j")
    res = sort_pipeline.process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, blocked, journal_path=jp)
    assert res.report_error and res.total_moved == 6 and res.journal_path == jp


def test_damaged_journal_lines_are_skipped(tmp_path: Path):
    jp = tmp_path / "j.jsonl"
    jp.write_bytes(b'[1,2]\n{"type":"move"}\nnot json\n{"type":"move","src":"a","dst":"b"}\n\xff\xfe\x00')
    assert len(read_journal(jp).moves) <= 1
    undo_journal(jp, dry_run=True)


@windows
def test_filename_with_unpaired_surrogate_stays_undoable(tmp_path: Path):
    s, f, p = tmp_path / "s", tmp_path / "f", tmp_path / "p"
    f.mkdir(); p.mkdir()
    make_bytes_file(s / "bad\udcff_20240101.jpg", b"x")
    jp = new_journal_path("sort", tmp_path / "j")
    res = sort_pipeline.process(s, f, p, False, tmp_path / "r.txt", journal_path=jp)
    assert not res.errors and not res.report_error
    undo_journal(jp)
    assert (s / "bad\udcff_20240101.jpg").exists()


# ---------- validation ----------

def test_relative_missing_drive_and_file_destinations_are_blocked(tmp_path: Path):
    src = tmp_path / "s"
    src.mkdir()
    make_bytes_file(tmp_path / "file", b"x")
    assert has_errors(validate_sort_paths(src, Path("photos"), tmp_path / "p"))
    assert has_errors(validate_sort_paths(src, tmp_path / "file", tmp_path / "p"))
    assert has_errors(validate_sort_paths(src, tmp_path / "file" / "sub", tmp_path / "p"))
    assert has_errors(validate_root(Path("photos")))
    if sys.platform == "win32":
        missing = next(c for c in "QRSTUVWXYZ" if not os.path.exists(f"{c}:\\"))
        assert has_errors(validate_sort_paths(src, Path(f"{missing}:\\Fuji"), tmp_path / "p"))
        assert has_errors(validate_root(Path(os.environ["SystemRoot"])))


def test_cli_refuses_same_source_and_destination(tmp_path: Path):
    make_bytes_file(tmp_path / "a.RAF", b"raw")
    done = subprocess.run(
        [sys.executable, str(REPO / "sort_photos.py"), "--source", str(tmp_path),
         "--fuji", str(tmp_path), "--photos", str(tmp_path / "p")],
        capture_output=True, timeout=120,
    )
    assert done.returncode == 1 and (tmp_path / "a.RAF").exists()


# ---------- app runtime ----------

@windows
def test_second_instance_is_detected():
    from photo_organizer.app.runtime import acquire_single_instance
    name = f"PhotoOrganizerTest-{os.getpid()}"
    assert acquire_single_instance(name) is True
    assert acquire_single_instance(name) is False


def test_selftest_passes_from_source(tmp_path: Path):
    out = tmp_path / "selftest.txt"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    done = subprocess.run(
        [sys.executable, "-m", "photo_organizer.app.main", "--selftest", str(out)],
        cwd=REPO, env=env, timeout=180,
    )
    assert done.returncode == 0, out.read_text(encoding="utf-8")


def test_leftover_partial_copy_is_not_treated_as_the_original(tmp_path: Path):
    s, f, p = tmp_path / "s", tmp_path / "f", tmp_path / "p"
    f.mkdir()
    make_bytes_file(p / "2024" / "01" / "x.jpg.partial", b"same")
    make_bytes_file(s / "x_20240101.jpg", b"same")
    res = sort_pipeline.process(s, f, p, False, tmp_path / "r.txt")
    assert res.duplicates == [] and len(res.photos_moved) == 1


def test_old_but_real_filesystem_date_is_kept(tmp_path: Path):
    make_bytes_file(tmp_path / "scan.jpg", b"x")
    old = 200_000_000  # 1976
    os.utime(tmp_path / "scan.jpg", (old, old))
    assert metadata._fs_date(tmp_path / "scan.jpg").year == 1976
