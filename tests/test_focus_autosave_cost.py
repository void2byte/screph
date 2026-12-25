"""A remembered ROI is persisted less eagerly when one autosave is expensive."""

from time import sleep
from types import SimpleNamespace

from PySide6.QtCore import QThreadPool

from screen_selector.selector.persistence.autosave_schedule import FocusAutosaveSchedule
from screen_selector.selector.persistence.data_manager import DataManager


def test_cheap_saves_keep_the_documented_windows(qtbot):
    schedule = FocusAutosaveSchedule(lambda: None)
    try:
        assert schedule.windows() == (750, 3000)
        assert schedule.windows(0.0) == (750, 3000)
        assert schedule.windows(0.15) == (750, 3000)
        assert schedule.windows(-3) == (750, 3000)
        schedule.request()
        assert schedule.timer.interval() == 750
    finally:
        schedule.cancel()
        schedule.deleteLater()


def test_windows_grow_with_the_measured_save_and_stay_bounded(qtbot):
    schedule = FocusAutosaveSchedule(lambda: None)
    try:
        assert schedule.windows(2.0) == (8000, 32000)
        assert schedule.windows(17.0) == (60_000, 240_000)
        assert schedule.windows(10_000.0) == (60_000, 240_000)
        quiet, longest = schedule.windows(17.0)
        assert quiet <= schedule.MAX_QUIET_MS and longest <= schedule.MAX_DEFERRAL_MS
    finally:
        schedule.deleteLater()


def test_expensive_save_still_has_a_maximum_deferral(qtbot, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(
        "screen_selector.selector.persistence.autosave_schedule.monotonic", lambda: now[0]
    )
    called = []
    schedule = FocusAutosaveSchedule(lambda: called.append(True))
    try:
        schedule.request(17.0)
        assert schedule.timer.interval() == 60_000
        now[0] += 239.9  # continuous selection, just short of the deferral limit
        schedule.request(17.0)
        assert 99 <= schedule.timer.interval() <= 101
        now[0] += 1
        schedule.request(17.0)
        qtbot.waitUntil(lambda: bool(called))
        assert not schedule.pending
    finally:
        schedule.cancel()
        schedule.deleteLater()


def test_manager_measures_autosave_cost_and_resets_it_for_a_new_project(
    qtbot, tmp_path, monkeypatch
):
    manager = DataManager(
        SimpleNamespace(elements_map={}, graph_manager=None),
        auto_save_base_dir=str(tmp_path),
    )
    monkeypatch.setattr(manager, "capture_auto_save_snapshot", lambda: "snapshot")
    outcome = [True]

    def slow_save(*_args, **_kwargs):
        sleep(0.3)
        return outcome[0]

    monkeypatch.setattr(manager, "save_annotations_from_snapshot", slow_save)
    try:
        assert manager._last_autosave_seconds == 0.0
        manager.schedule_focus_auto_save()
        assert manager._focus_autosave_schedule.timer.interval() == 750

        manager.trigger_auto_save()
        qtbot.waitUntil(lambda: not manager._autosave_running, timeout=5000)
        measured = manager._last_autosave_seconds
        assert measured >= 0.25  # the worker sleeps 0.3 s; timers are coarse
        assert manager.last_autosave_at is not None

        manager.schedule_focus_auto_save()
        expected = int(measured * 1000 * FocusAutosaveSchedule.COST_QUIET_FACTOR)
        assert manager._focus_autosave_schedule.timer.interval() == expected > 750
        manager._cancel_focus_autosave()

        outcome[0] = False  # a failed save says nothing about the next one
        manager.trigger_auto_save()
        qtbot.waitUntil(lambda: not manager._autosave_running, timeout=5000)
        assert manager._last_autosave_seconds == measured

        manager.reset_for_new_project()
        assert manager._last_autosave_seconds == 0.0
        assert manager.last_autosave_at is None  # the copy holds the previous project
    finally:
        manager.stop_auto_save()
        QThreadPool.globalInstance().waitForDone(3000)
        if manager._focus_autosave_schedule is not None:
            manager._focus_autosave_schedule.deleteLater()
