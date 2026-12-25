"""Bounded diagnostic lifecycle; component Qt only, never native Screph."""
import json
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent
from shiboken6 import delete

from screph_character.demos.robot_navigation_profile import NavigationProfile
from screph_character.demos.robot_logging_diagnostic import LoggingDiagnostic
from screph_character.demos.robot_scenario import Wait
from screph_character.tests.test_demo_navigation_guard import navigation  # noqa: F401
from screph_character.tests.test_robot_demo_cleanup import demo as cleanup_demo, wait_for_terminal  # noqa: F401


def synthetic_gesture(*, fail_release=False):
    len([])
    sorted(None if fail_release else [2, 1])


def profiler():
    return NavigationProfile(mouse_press=len, mouse_release=sorted,
                             gesture_code=synthetic_gesture.__code__)


@pytest.fixture(autouse=True)
def preserve_profile():
    previous = sys.getprofile()
    # The diagnostic rejects occupied slots; this suite also makes a leaked
    # observer visible without allowing it to affect subsequent pytest code.
    assert previous is None
    yield
    leaked = sys.getprofile()
    sys.setprofile(previous)
    assert leaked is previous


@pytest.mark.parametrize("fail_release", [False, True])
def test_real_c_boundaries_stop_before_caller_resumes(fail_release):
    profile = profiler()
    profile.start()
    try:
        if fail_release:
            with pytest.raises(TypeError):
                synthetic_gesture(fail_release=True)
        else:
            synthetic_gesture()
        assert sys.getprofile() is None
        assert not profile.active
        report = profile.report()
        assert report["reason"] == ("release_exception" if fail_release else "release_return")
        assert [(item["name"], item["event"]) for item in report["mouse_calls"]] == [
            ("mousePress", "c_call"), ("mousePress", "c_return"),
            ("mouseRelease", "c_call"), ("mouseRelease", "c_exception" if fail_release else "c_return")]
        assert report["wall_ns"] >= report["mouse_calls"][-1]["wall_ns"] > 0
        assert report["observer_wall_ns"] > 0
        rows = report["functions"]
        assert any(row["kind"] == "native" and row["name"] == "sorted" and row["completed"] == 1 for row in rows)
        assert any(row["name"] == "synthetic_gesture" and row["incomplete"] == 1 for row in rows)
        for row in rows:
            assert row["calls"] == row["completed"] + row["incomplete"]
            assert 0 <= row["own_wall_ns"] <= row["cumulative_wall_ns"]
            assert 0 <= row["own_cpu_ns"] <= row["cumulative_cpu_ns"]
    finally:
        profile.stop("test_finally")


def test_generator_segments_and_nested_self_time():
    profile = profiler()

    def leaf():
        return sum(range(25))

    def parent():
        yield leaf()
        yield leaf()

    profile.start()
    try:
        list(parent())
    finally:
        profile.stop("test_finished")
    rows = profile.report()["functions"]
    parent_row = next(row for row in rows if row["name"].endswith(".<locals>.parent"))
    leaf_row = next(row for row in rows if row["name"].endswith(".<locals>.leaf"))
    assert parent_row["calls"] == parent_row["completed"] == 3
    assert leaf_row["calls"] == leaf_row["completed"] == 2
    assert parent_row["cumulative_wall_ns"] >= leaf_row["cumulative_wall_ns"] > 0
    assert parent_row["own_wall_ns"] < parent_row["cumulative_wall_ns"]
    assert profile.unmatched_returns > 0  # start() predates installation


@pytest.mark.parametrize("limit,reason", [("MAX_EVENTS", "event_limit"),
                                         ("MAX_FUNCTIONS", "function_limit"),
                                         ("MAX_DEPTH", "depth_limit")])
def test_hard_caps_restore_hook_and_bound_retained_data(limit, reason):
    profile = profiler()
    setattr(profile, limit, 1)
    profile.start()
    try:
        synthetic_gesture()
    finally:
        profile.stop("test_finished")
    assert profile.reason == reason
    assert not profile.stack
    assert len(profile.functions) <= profile.MAX_FUNCTIONS
    assert len(profile.boundaries) <= 4
    assert sys.getprofile() is None


def test_existing_profile_is_never_replaced_or_suspended():
    seen = []

    def existing(frame, event, arg):
        if event == "c_call" and arg is len:
            seen.append(event)

    profile = profiler()
    sys.setprofile(existing)
    try:
        with pytest.raises(RuntimeError, match="occupied"):
            profile.start()
        assert sys.getprofile() is existing
        len([])
        assert seen
        profile.stop("cleanup")
        assert sys.getprofile() is existing
    finally:
        sys.setprofile(None)


def test_observer_failure_does_not_escape_application():
    profile = profiler()

    def broken(*args):
        raise RuntimeError("observer failed")

    profile._event = broken
    profile.start()
    assert not profile.active and sys.getprofile() is None
    assert profile.reason == "observer_error"
    assert "observer failed" in profile.error


def configure_navigation(surface):
    execution = surface.execution
    execution.output.mkdir(exist_ok=True)
    diagnostic = LoggingDiagnostic(execution)
    execution.logging_diagnostic = diagnostic
    execution.cursor.show()

    def point(*args, **kwargs):
        assert diagnostic.profile.active  # arm before approach enters
        yield Wait(lambda: True, float("inf"))
        return 17

    # This fixture isolates diagnostic wiring from the already qualified
    # approach planner. Input still uses the unmodified shared Qt gesture.
    execution._point = point
    execution._require_point_ready = lambda *_: None
    execution._capture = lambda *args, **kwargs: None
    flow = execution._click_navigation(surface.viewport, surface.region,
                                       target_name=diagnostic.TARGET)
    surface.flows.append(flow)
    return diagnostic, flow


def test_opt_in_consumer_profiles_real_qtest_and_defers_save(navigation):
    diagnostic, flow = configure_navigation(navigation)

    def on_selected(_row):
        sum(range(100))

    navigation.nav.currentRowChanged.connect(on_selected)
    next(flow)  # approach
    next(flow)  # before click
    next(flow)  # actual mousePress, held click
    assert diagnostic.profile.active
    assert navigation.observer.events[0][0] == QEvent.Type.MouseButtonPress
    with diagnostic.capture_phase("actor_tick"):
        sum(range(50))
    next(flow)  # actual mouseRelease, revoke only, feedback
    assert not diagnostic.profile.active and sys.getprofile() is None
    assert not diagnostic.saved and diagnostic.closed
    assert not diagnostic.path.exists()
    assert len(navigation.clicked) == 1
    with pytest.raises(StopIteration):
        next(flow)
    # Component-only serializer exercise. Live consumer calls this solely
    # from its existing _complete_cleanup after runtime/input teardown.
    diagnostic.save_after_cleanup()
    document = json.loads(diagnostic.path.read_text(encoding="utf-8"))
    assert document["reason"] == "release_return"
    assert [event["event"] for event in document["mouse_calls"]] == ["c_call", "c_return", "c_call", "c_return"]
    assert any(row["name"].endswith(".<locals>.on_selected") for row in document["functions"])
    assert {row["name"] for row in document["recorder_phases"]["metrics"]} == {
        "robot.logging.actor_tick", "robot.logging.actor_tick.cpu"}


@pytest.mark.parametrize("stage", ["approach", "held", "host_close"])
def test_consumer_close_restores_hook_without_leaving_pressed_input(navigation, stage):
    diagnostic, flow = configure_navigation(navigation)
    next(flow)
    if stage == "held":
        next(flow)
        next(flow)
    if stage == "host_close":
        navigation.host.close()
    flow.close()
    assert not diagnostic.profile.active and sys.getprofile() is None
    assert not diagnostic.saved and not diagnostic.path.exists()
    assert not navigation.cursor._held_buttons
    assert navigation.clicked == []


def test_execution_destruction_stops_profile(navigation):
    from screph_character.demos.robot_scenario import RobotDemoExecution

    owner = RobotDemoExecution(navigation.execution.context,
                               parameters={"profile_logging_navigation": True})
    owner.output.mkdir()
    diagnostic = owner.logging_diagnostic
    diagnostic.start()
    delete(owner)
    assert sys.getprofile() is None and not diagnostic.profile.active
    assert not diagnostic.saved and not diagnostic.path.exists()
    assert not diagnostic.save_attempted and diagnostic.profile.reason == "owner_closed"


def test_stop_writer_runs_only_after_held_input_and_resources_cleanup(cleanup_demo, qtbot, monkeypatch):
    surface = cleanup_demo
    surface.flows = []
    diagnostic, flow = configure_navigation(surface)
    surface.execution.flow = flow
    next(flow)
    next(flow)
    next(flow)
    assert surface.cursor._held_buttons
    writes = []
    original_write = Path.write_bytes

    def write_after_stops(path, payload):
        if path == diagnostic.path:
            writes.append(True)
            assert sys.getprofile() is None and not diagnostic.profile.active
            assert [event[0] for event in surface.observer.events] == [
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
            assert not surface.cursor._held_buttons
            assert surface.voice.calls == ["stop"]
            assert surface.recording.calls == ["close"]
            assert surface.execution.actor is surface.execution.cursor is None
            stopped = surface.execution._cleanup["stopped_resources"]
            assert not any(stopped["actor"].values())
            assert not any(stopped["cursor"].values())
            assert not stopped["intro_visible"]
        return original_write(path, payload)

    monkeypatch.setattr(Path, "write_bytes", write_after_stops)
    surface.execution.cancel()
    assert sys.getprofile() is None and not diagnostic.profile.active
    assert not surface.cursor._held_buttons
    assert writes == []  # no serializer/I/O in cancellation or flow.close
    report = wait_for_terminal(surface, qtbot)
    assert writes == [True]
    assert report["logging_diagnostic"]["reason"] == "scenario_finish"
    assert report["logging_diagnostic"]["saved"]
    assert report["status"] == "failed" and report["error"] == "Demonstration cancelled"
    profile_report = json.loads(diagnostic.path.read_text(encoding="utf-8"))
    assert not profile_report["complete_interval"]
    assert [item["name"] for item in profile_report["mouse_calls"]] == ["mousePress", "mousePress"]
    assert surface.clicked == []


def test_cutoff_aggregation_failure_never_escapes_hook(navigation):
    diagnostic, flow = configure_navigation(navigation)
    next(flow)

    def broken(*args, **kwargs):
        raise RuntimeError("aggregation failed")

    diagnostic.profile._pop = broken
    sum(range(10))  # force an observer aggregation failure
    assert sys.getprofile() is None and not diagnostic.profile.active
    flow.close()
    diagnostic.save_after_cleanup()
    assert diagnostic.closed and diagnostic.saved
    assert "Cutoff aggregation failed" in diagnostic.profile.error


def test_save_marks_phase_open_during_nested_close(navigation):
    diagnostic, flow = configure_navigation(navigation)
    next(flow)
    with diagnostic.capture_phase("actor_tick"):
        diagnostic.revoke("nested_close")
        assert not diagnostic.save_attempted and not diagnostic.path.exists()
    flow.close()
    diagnostic.save_after_cleanup()
    document = json.loads(diagnostic.path.read_text(encoding="utf-8"))
    assert document["recorder_phases_incomplete_at_revoke"] == {"actor_tick": 1}
    assert document["recorder_phase_samples_crossing_cutoff"] == {"actor_tick": 1}
    assert document["recorder_phases_incomplete_at_save"] == {}
    assert document["recorder_phases"]["metrics"] == []


def test_save_failure_restores_before_io_and_is_reported(navigation, monkeypatch):
    diagnostic, flow = configure_navigation(navigation)
    next(flow)
    observed = []

    def failed_write(path, payload):
        observed.append(sys.getprofile())
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_bytes", failed_write)
    flow.close()
    assert observed == []
    diagnostic.save_after_cleanup()
    assert observed == [None]
    assert not diagnostic.saved and diagnostic.closed
    assert "disk full" in diagnostic.receipt()["error"]


def test_default_mode_installs_no_hook_and_phase_limit_is_bounded(navigation, monkeypatch):
    assert navigation.execution.logging_diagnostic is None
    calls = []
    monkeypatch.setattr(sys, "setprofile", lambda value: calls.append(value))
    # Constructor/default lifecycle does not need a diagnostic hook.
    navigation.execution._click_navigation(navigation.viewport, navigation.region, target_name="nav.other").close()
    assert calls == []
    diagnostic = LoggingDiagnostic(navigation.execution)
    diagnostic.profile.active = True  # phase recorder only, no actual hook
    diagnostic.MAX_CAPTURES = 2
    for _ in range(4):
        for name in ("actor_tick", "viewport_repaint", "capture"):
            with diagnostic.capture_phase(name):
                pass
    diagnostic.profile.active = False
    assert diagnostic.phase_frames_dropped == 2
    assert all(row["count"] == 2 for row in diagnostic.performance.report()["metrics"])
    diagnostic.revoke("not_started")
