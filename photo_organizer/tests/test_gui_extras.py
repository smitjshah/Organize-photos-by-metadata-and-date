"""GUI behaviour added with the live-progress / preview / undo / history work (offscreen Qt)."""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QMimeData, QTimer, QUrl
from PySide6.QtWidgets import QApplication

from photo_organizer.app.history import HistoryStore
from photo_organizer.app.models import RunCounts
from photo_organizer.app.state import GateState
from photo_organizer.app.widgets.folder_picker import FolderPickerRow
from photo_organizer.app.widgets.history_screen import HistoryScreen
from photo_organizer.app.widgets.preview_table import PreviewPanel
from photo_organizer.app.widgets.progress_view import SORT_STEPS, ProgressView
from photo_organizer.app.widgets.sort_new_screen import SortNewPhotosScreen
from photo_organizer.app.widgets.sort_scratch_screen import SortFromScratchScreen
from photo_organizer.engine.journal import read_journal
from photo_organizer.engine.progress import ProgressEvent, scan_event
from photo_organizer.engine.report import PlanItem
from photo_organizer.tests.fixtures.make_sample_tree import build_organize_sample, build_sort_sample


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _clean_history():
    HistoryStore().clear()
    yield
    HistoryStore().clear()


def pump_until(cond, timeout_ms: int = 20000) -> bool:
    loop = QEventLoop()
    poll = QTimer()
    poll.timeout.connect(lambda: loop.quit() if cond() else None)
    poll.start(20)
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()
    poll.stop()
    return bool(cond())


def fill_sort(screen, paths):
    screen.source_row.edit.setText(str(paths["source"]))
    screen.fuji_row.edit.setText(str(paths["fuji_dest"]))
    screen.photos_row.edit.setText(str(paths["photos_dest"]))


# ---------------- view-model ----------------

def test_runcounts_scan_and_info_events_set_stage_and_stay_indeterminate():
    c = RunCounts()
    c.update(ProgressEvent(stage="Indexing Fuji destination", kind="info", item="D:\\Fuji"))
    assert c.stage == "Indexing Fuji destination" and c.indeterminate and c.message == "D:\\Fuji"
    c.update(scan_event("Indexing Fuji destination", 1200, "D:\\Fuji\\2020"))
    assert c.scan_count == 1200 and c.indeterminate
    c.update(ProgressEvent(stage="Routing files", kind="progress", current=3, total=10, item="a.jpg"))
    assert not c.indeterminate and (c.current, c.total) == (3, 10) and c.scan_count == 0
    assert c.phases == ["Indexing Fuji destination", "Routing files"]


def test_runcounts_done_keeps_counters_and_snapshot_is_independent():
    c = RunCounts()
    c.update(ProgressEvent(stage="Routing files", kind="progress", current=9, total=10))
    c.update(ProgressEvent(stage="Routing files", kind="moved", item="x", payload={"dest": "d", "category": "fuji"}))
    snap = c.snapshot()
    c.update(ProgressEvent(stage="Routing files", kind="moved", item="y", payload={"dest": "d", "category": "other"}))
    assert snap.fuji_moved == 1 and snap.photos_moved == 0 and len(snap.recent_log) == 1
    c.update(ProgressEvent(stage="Done", kind="info"))
    assert c.stage == "Done" and c.current == 9 and not c.indeterminate


def test_log_total_is_monotonic_past_cap():
    c = RunCounts()
    for i in range(500):
        c.update(ProgressEvent(stage="s", kind="duplicate", item=str(i), payload={}), max_log=200)
    assert len(c.recent_log) == 200 and c.log_total == 500


# ---------------- progress view ----------------

def test_progress_view_shows_activity_while_scanning(qapp):
    v = ProgressView(steps=SORT_STEPS)
    v.begin()
    assert v.busy_bar.isVisibleTo(v) and not v.progress_bar.isVisibleTo(v)
    c = RunCounts()
    c.update(ProgressEvent(stage="Indexing Photos destination", kind="info", item="E:\\Photos"))
    c.update(scan_event("Indexing Photos destination", 12430, "E:\\Photos\\2019"))
    v.update_from_event(ProgressEvent(stage="x", kind="scan"), c)
    assert v.stage_title.text() == "Indexing Photos destination"
    assert "12,430 files found" in v.status_label.text()
    assert v.busy_bar.isVisibleTo(v)
    v.end("Cancelled")
    assert not v.busy_bar.isVisibleTo(v)


def test_progress_view_determinate_and_log_is_incremental(qapp):
    v = ProgressView(steps=SORT_STEPS)
    v.begin()
    c = RunCounts()
    c.update(ProgressEvent(stage="Routing files", kind="progress", current=5, total=10, item="a.jpg"))
    c.update(ProgressEvent(stage="Routing files", kind="duplicate", item="a.jpg", payload={"matched": "b"}))
    v.update_from_event(ProgressEvent(stage="x", kind="progress"), c)
    assert v.progress_bar.value() == 50 and "5 of 10" in v.status_label.text()
    assert v.log_list.count() == 1
    v.update_from_event(ProgressEvent(stage="x", kind="progress"), c)  # same snapshot again -> no duplicate rows
    assert v.log_list.count() == 1
    v.end("Run complete", success=True)
    assert v.progress_bar.value() == 100 and v.stepper._labels[-1].text().startswith("✓")


def test_quiet_heartbeat_message(qapp):
    v = ProgressView(steps=SORT_STEPS)
    v.begin()
    c = RunCounts()
    c.update(ProgressEvent(stage="Routing files", kind="progress", current=1, total=5, item="huge.mov"))
    c.last_activity = time.monotonic() - 30
    v._last_counts = c
    v._tick()
    assert "Still working" in v.status_label.text()
    v.end("x")


# ---------------- preview ----------------

def test_preview_filters_and_counts(qapp):
    p = PreviewPanel()
    p.set_plan([
        PlanItem("fuji", "a.jpg", "s", "d", "EXIF"),
        PlanItem("photos", "b.jpg", "s", "d", "filesystem", attention=True),
        PlanItem("duplicate", "c.jpg", "s", "d"),
        PlanItem("raf", "d.raf", "s", "", note="delete"),
    ])
    assert p._proxy.rowCount() == 4
    p._proxy.set_group("attention"); assert p._proxy.rowCount() == 1
    p._proxy.set_group("photos"); assert p._proxy.rowCount() == 1
    p._proxy.set_group("all"); p._proxy.set_text("c.jp"); assert p._proxy.rowCount() == 1
    assert p.count_label.text() == "Showing 1 of 4"
    p.clear(); assert p._proxy.rowCount() == 0


# ---------------- folder picker ----------------

def test_drop_folder_or_file_sets_path(qapp, tmp_path: Path):
    row = FolderPickerRow("Source")
    f = tmp_path / "x.jpg"; f.write_bytes(b"1")

    class Ev:
        def __init__(self, p):
            self._md = QMimeData(); self._md.setUrls([QUrl.fromLocalFile(str(p))])
        def mimeData(self): return self._md

    assert row._dropped_folder(Ev(tmp_path)) == tmp_path
    assert row._dropped_folder(Ev(f)) == tmp_path  # a dropped file means "its folder"
    assert row._dropped_folder(type("E", (), {"mimeData": lambda s: QMimeData()})()) is None


def test_missing_folder_flags_error_state(qapp, tmp_path: Path):
    row = FolderPickerRow("Source")
    row.edit.setText(str(tmp_path / "nope"))
    row._refresh_state()
    assert row.edit.isError() and not row.open_btn.isEnabled()
    row.edit.setText(str(tmp_path))
    row._refresh_state()
    assert not row.edit.isError() and row.open_btn.isEnabled()


# ---------------- validation gating ----------------

def test_invalid_paths_block_run_and_show_banner(qapp, tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    s = SortNewPhotosScreen()
    s.source_row.edit.setText(str(paths["source"]))
    s.fuji_row.edit.setText(str(paths["source"]))  # same as source -> error
    s.photos_row.edit.setText(str(paths["photos_dest"]))
    s._refresh_validation()
    assert s.banner.isVisibleTo(s)
    s._start_run(dry_run=True)
    assert s._worker is None and s._gate.state == GateState.NO_DRY_RUN


def test_empty_form_shows_no_banner(qapp):
    s = SortNewPhotosScreen()
    for r in s._pickers():
        r.edit.setText("")
    s._refresh_validation()
    assert not s.banner.isVisibleTo(s)


def test_changing_raf_action_relocks_live(qapp, tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    s = SortNewPhotosScreen(); fill_sort(s, paths)
    s.dry_run_btn.click()
    assert pump_until(lambda: s._gate.live_enabled)
    s._worker.wait(5000)
    s.raf_combo.setCurrentIndex(s.raf_combo.findData("keep"))  # keep
    assert not s.live_btn.isEnabled()


# ---------------- end to end: dry run -> preview -> live -> history -> undo ----------------

def test_full_cycle_with_history_and_undo(qapp, tmp_path: Path, monkeypatch):
    from photo_organizer.engine import fsops
    monkeypatch.setattr(fsops, "send_to_recycle_bin", lambda p: p.unlink())  # never touch the real Recycle Bin
    paths = build_sort_sample(tmp_path)
    undone = []
    s = SortNewPhotosScreen(undo_handler=lambda j: undone.append(j)); fill_sort(s, paths)
    s.raf_combo.setCurrentIndex(s.raf_combo.findData("recycle"))  # recycle bin (real Recycle Bin on Windows)

    s.dry_run_btn.click()
    assert pump_until(lambda: s._gate.live_enabled); s._worker.wait(5000)
    assert s.preview_panel._model.rowCount() == len(s._last_result.plan) > 0
    assert s.stack.currentWidget() is s.preview_panel          # auto-switched to the preview
    assert s.progress_view.stepper._labels[-1].text().startswith("✓")
    assert s.undo_btn.isHidden()

    s._start_run(dry_run=False)
    assert pump_until(lambda: s._gate.state == GateState.LIVE_RUN_COMPLETE); s._worker.wait(5000)
    journal = s._last_journal
    assert journal is not None and journal.exists()
    assert not s.undo_btn.isHidden()          # undo is offered after a live run
    s.undo_btn.click(); assert undone == [journal]

    entries = HistoryStore().load()
    assert len(entries) == 1 and entries[0].journal == str(journal) and entries[0].live

    # undo through the History screen's worker
    h = HistoryScreen()
    h._run_undo(journal)
    assert pump_until(lambda: not h.is_busy()); h._worker.wait(5000)
    assert read_journal(journal).undone
    assert (paths["source"] / "DSCF1001.JPG").exists() and (paths["source"] / "IMG_2001.JPG").exists()
    assert pump_until(lambda: HistoryStore().load()[0].undone)
    s.on_journal_undone(str(journal))
    assert s._last_journal is None and s._gate.state == GateState.NO_DRY_RUN


def test_scratch_screen_live_run_records_history(qapp, tmp_path: Path):
    base = build_organize_sample(tmp_path)
    s = SortFromScratchScreen()
    s.root_row.edit.setText(str(base["root"]))
    s.raf_combo.setCurrentIndex(s.raf_combo.findData("keep"))  # keep -> nothing destructive
    s.dry_run_btn.click()
    assert pump_until(lambda: s._gate.live_enabled); s._worker.wait(5000)
    s._start_run(dry_run=False)
    assert pump_until(lambda: s._gate.state == GateState.LIVE_RUN_COMPLETE); s._worker.wait(5000)
    assert (base["root"] / "DSCF9998.RAF").exists()
    assert len(HistoryStore().load()) == 1


def test_cancelled_live_run_keeps_partial_journal_and_records_history(qapp, tmp_path: Path):
    from photo_organizer.tests.fixtures.make_sample_tree import make_bytes_file
    paths = build_sort_sample(tmp_path)
    for i in range(600):
        make_bytes_file(paths["source"] / f"extra_{i:04d}.jpg", f"pad-{i}".encode())
    s = SortNewPhotosScreen(undo_handler=lambda j: None); fill_sort(s, paths)
    s.dry_run_btn.click()
    assert pump_until(lambda: s._gate.live_enabled); s._worker.wait(5000)
    s._start_run(dry_run=False)
    s._worker.progressed.connect(lambda ev, c: s.cancel_btn.click() if ev.kind == "moved" else None)
    assert pump_until(lambda: s._gate.state == GateState.NO_DRY_RUN and not s._worker.isRunning())
    s._worker.wait(5000)
    assert s._last_journal is not None and len(read_journal(s._last_journal).moves) >= 1
    assert HistoryStore().load() and "Cancelled" in HistoryStore().load()[0].summary
    assert s.cancel_btn.isEnabled()  # re-armed for the next run


def test_shutdown_stops_running_worker(qapp, tmp_path: Path):
    from photo_organizer.tests.fixtures.make_sample_tree import make_bytes_file
    paths = build_sort_sample(tmp_path)
    for i in range(800):
        make_bytes_file(paths["source"] / f"extra_{i:04d}.jpg", f"pad-{i}".encode())
    s = SortNewPhotosScreen(); fill_sort(s, paths)
    s._start_run(dry_run=True)
    s.shutdown()
    assert not s._worker.isRunning()


def test_main_window_builds_with_all_screens(qapp):
    from photo_organizer.app.main import MainWindow
    w = MainWindow()
    assert w.history_screen and w.settings_screen
    w.close()


def test_cancel_button_is_rearmed_for_the_next_run(qapp, tmp_path: Path):
    paths = build_sort_sample(tmp_path)
    s = SortNewPhotosScreen(); fill_sort(s, paths)
    s.cancel_btn.setEnabled(False)  # as left behind by a Cancel that arrived after the run finished
    s.dry_run_btn.click()
    assert s.cancel_btn.isEnabled()
    assert pump_until(lambda: s._gate.live_enabled); s._worker.wait(5000)


def test_undo_does_not_reset_gate_of_a_running_flow(qapp, tmp_path: Path):
    from photo_organizer.tests.fixtures.make_sample_tree import make_bytes_file
    paths = build_sort_sample(tmp_path)
    for i in range(800):
        make_bytes_file(paths["source"] / f"extra_{i:04d}.jpg", f"pad-{i}".encode())
    s = SortNewPhotosScreen(); fill_sort(s, paths)
    s._start_run(dry_run=True)
    s.on_journal_undone("whatever")
    assert s._gate.state == GateState.DRY_RUN_IN_PROGRESS and not s.dry_run_btn.isEnabled()
    s.shutdown()


def test_history_undo_is_refused_while_a_run_is_active(qapp, tmp_path: Path):
    h = HistoryScreen()
    h.set_busy_probe(lambda: True)
    called = []
    h._run_undo = lambda j: called.append(j)
    h.request_undo(tmp_path / "x.jsonl")
    assert called == []


def test_undo_with_changed_file_is_not_marked_undone(qapp, tmp_path: Path):
    from photo_organizer.engine.journal import new_journal_path
    from photo_organizer.engine.sort_pipeline import process
    paths = build_sort_sample(tmp_path)
    jp = new_journal_path("sort", tmp_path / "j")
    process(paths["source"], paths["fuji_dest"], paths["photos_dest"], False, tmp_path / "r.txt", raf_action="keep", journal_path=jp)
    (paths["fuji_dest"] / "2024" / "03" / "2024-03-15_DSCF1001.JPG").write_bytes(b"edited later")
    h = HistoryScreen()
    h._run_undo(jp)
    assert pump_until(lambda: not h.is_busy()); h._worker.wait(5000)
    assert pump_until(lambda: "left in place" in h.progress_view.status_label.text())
    assert read_journal(jp).undone is False


def test_clicking_preview_filters_and_tabs_really_works(qapp):
    p = PreviewPanel()
    p.set_plan([PlanItem("fuji", "a", "s", "d"), PlanItem("raf", "b", "s", ""), PlanItem("photos", "c", "s", "d")])
    for key, expected in (("fuji", 1), ("raf", 1), ("photos", 1), ("all", 3)):
        p.filter_bar.widget(key).click()
        assert p._proxy._group == key and p._proxy.rowCount() == expected, key

    s = SortNewPhotosScreen()
    s.tabs.widget("preview").click()
    assert s.stack.currentWidget() is s.preview_panel
    s.tabs.widget("progress").click()
    assert s.stack.currentWidget() is s.progress_view


def test_only_one_screen_can_run_at_a_time_and_close_waits(qapp, tmp_path: Path):
    from photo_organizer.app.main import MainWindow
    from photo_organizer.tests.fixtures.make_sample_tree import make_bytes_file
    paths = build_sort_sample(tmp_path)
    for i in range(800):
        make_bytes_file(paths["source"] / f"extra_{i:04d}.jpg", f"pad-{i}".encode())
    w = MainWindow()
    fill_sort(w.sort_new_screen, paths)
    w.sort_scratch_screen.root_row.edit.setText(str(tmp_path))
    w.sort_new_screen._start_run(dry_run=True)
    w.sort_scratch_screen._start_run(dry_run=True)
    assert w.sort_scratch_screen._worker is None  # refused while the other runs

    w.show()
    w._confirm_close = lambda: False
    w.close()
    assert w.isVisible() and w.sort_new_screen.is_running()  # "keep running"
    w._confirm_close = lambda: True
    w.close()
    assert pump_until(lambda: not w.isVisible())
    assert not w.sort_new_screen.is_running()


def test_failed_live_run_still_offers_undo(qapp, tmp_path: Path, monkeypatch):
    from photo_organizer.engine import sort_pipeline
    paths = build_sort_sample(tmp_path)
    s = SortNewPhotosScreen(undo_handler=lambda j: None); fill_sort(s, paths)
    s.dry_run_btn.click()
    assert pump_until(lambda: s._gate.live_enabled); s._worker.wait(5000)

    def explode(result):
        raise RuntimeError("late failure after files moved")

    monkeypatch.setattr(sort_pipeline, "build_sort_report", explode)
    s._start_run(dry_run=False)
    assert pump_until(lambda: s._gate.state == GateState.NO_DRY_RUN); s._worker.wait(5000)
    assert s._last_journal is not None and not s.undo_btn.isHidden()
    assert "Failed" in HistoryStore().load()[0].summary
