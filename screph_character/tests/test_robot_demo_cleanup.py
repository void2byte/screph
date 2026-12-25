"""Stopping a demo releases input and destroys its real Qt presentation objects."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QLineEdit,
                               QListWidget, QListWidgetItem, QWidget)
from shiboken6 import delete, isValid

from application_test_lab.demo_gestures import click_widget
from screph_character.demos.robot_demo_state import DemoUiState
from screph_character.demos.robot_scenario import RobotCursor, RobotDemoExecution, Wait
from screph_character.robot_actor import RobotActor


class ControlledPause(Wait):
    def __init__(self, seconds):
        super().__init__(lambda: True, float("inf"))
        self.seconds = seconds


class MouseEvents(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.events = []

    def eventFilter(self, _widget, event):
        if event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease}:
            self.events.append((event.type(), event.position().toPoint(), event.buttons()))
        return False


class CleanupCollaborator:
    """Audio/encoder fixture; presentation ownership stays with real Qt objects."""

    def __init__(self, error=""):
        self.error = error
        self.calls = []

    def stop(self):
        self.calls.append("stop")
        if self.error:
            raise RuntimeError(self.error)

    def close(self):
        self.calls.append("close")
        if self.error:
            raise RuntimeError(self.error)


@pytest.fixture
def demo(qtbot, tmp_path):
    host = QWidget()
    host.setObjectName("robotCleanupHost")
    host.setGeometry(30, 40, 740, 680)
    # This fixture owns destruction because one case deliberately deletes the
    # host during a held click. pytest-qt must not close that stale wrapper later.
    host.nav_list = QListWidget(host)
    nav = host.nav_list
    nav.setGeometry(450, 120, 250, 190)
    rows = tuple(QListWidgetItem(text, nav) for text in ("First", "Target row", "Last"))
    rows[1].setSizeHint(QSize(180, 32))
    nav.setCurrentRow(0)
    viewport = nav.viewport()
    host.tray_app_tab = QWidget(host)
    tray = host.tray_app_tab
    tray.setGeometry(30, 40, 260, 140)
    tray.autostart_checkbox = QCheckBox("Autostart", tray)
    tray.save_dir_edit = QLineEdit("original-folder", tray)
    tray.save_dir_edit.setGeometry(0, 40, 230, 30)
    host.logging_settings_tab = QWidget(host)
    logging = host.logging_settings_tab
    logging.setGeometry(30, 500, 260, 150)
    logging.root_level_combo = QComboBox(logging)
    logging.root_level_combo.addItem("Info", "INFO")
    logging.root_level_combo.addItem("Debug", "DEBUG")
    logging.log_to_file_checkbox = QCheckBox("File", logging)
    logging.log_to_file_checkbox.move(0, 40)
    logging.console_enabled_checkbox = QCheckBox("Console", logging)
    logging.console_enabled_checkbox.move(0, 80)
    host.show()
    host.activateWindow()
    nav.setFocus()
    qtbot.waitExposed(host)

    context = SimpleNamespace(workspace_root=tmp_path,
                              application=SimpleNamespace(main_window=host))
    execution = RobotDemoExecution(context)
    execution.output.mkdir()
    execution.ui_state = DemoUiState(host)
    execution._settle = ControlledPause
    actor = RobotActor(host)
    actor.timer.stop()
    actor.place(QPointF(350, 450))
    actor.show()
    cursor = RobotCursor(host, timing=execution.timing)
    intro = QFrame(host)
    intro.setObjectName("robotDemoIntroduction")
    intro.setGeometry(20, 250, 160, 80)
    intro.show()
    execution.actor, execution.cursor, execution.intro = actor, cursor, intro
    voice, recording = CleanupCollaborator(), CleanupCollaborator()
    voice.busy = False
    voice.audio = SimpleNamespace(player=QMediaPlayer(execution))
    execution.demo_narration, execution.recording = voice, recording
    observer = MouseEvents(host)
    viewport.installEventFilter(observer)
    clicked = []
    nav.itemClicked.connect(clicked.append)
    calls = []

    def region():
        calls.append(True)
        return nav.visualItemRect(rows[1])

    owned = {"actor": actor, "cursor": cursor, "intro": intro}
    signals = []

    def terminal(kind, *payload):
        signals.append({"kind": kind, "payload": payload,
                        "valid_objects": {name: isValid(widget)
                                          for name, widget in owned.items()}})

    execution.completed.connect(lambda report: terminal("completed", report))
    execution.failed.connect(lambda error, details: terminal("failed", error, details))
    surface = SimpleNamespace(host=host, nav=nav, viewport=viewport, rows=rows,
                              execution=execution, actor=actor, cursor=cursor, intro=intro,
                              voice=voice, recording=recording, observer=observer,
                              clicked=clicked, region=region, resolver_calls=calls,
                              owned=owned, signals=signals)
    try:
        yield surface
    finally:
        # Failed assertions must also release a suspended physical gesture.
        if execution.flow is not None:
            execution.flow.close()
        execution.timer.stop()
        if isValid(cursor):
            cursor.stop()
        if isValid(actor):
            actor.stop()
        if isValid(host):
            host.close()
            delete(host)
        execution.deleteLater()


def advance_until_ready(actor, wait):
    for _ in range(1800):
        if wait.predicate():
            assert actor.approach_state.point_ready
            return
        actor.advance_frame(1 / 60)
    pytest.fail("The real robot did not reach its target")


def point_at_real_row(demo):
    flow = demo.execution._point(demo.viewport, demo.region)
    try:
        advance_until_ready(demo.actor, next(flow))
        assert isinstance(next(flow), ControlledPause)
        with pytest.raises(StopIteration):
            next(flow)
    finally:
        flow.close()
    assert demo.actor.point_target is not None
    assert demo.actor.target_snapshot.available
    assert demo.cursor._highlight_timer.isActive()
    demo.actor.timer.start()


def hold_real_row_click(demo):
    def move(widget):
        yield from demo.execution._point(widget, demo.region)

    flow = click_widget(demo.execution, demo.viewport, move=move,
                        position=lambda: demo.region().center())
    demo.execution.flow = flow
    advance_until_ready(demo.actor, next(flow))
    assert 0 < next(flow).seconds <= demo.execution.timing.pointer_move
    assert next(flow).seconds == demo.execution.timing.before_click
    assert next(flow).seconds == demo.execution.timing.click_hold
    assert demo.actor.approach_state.point_ready
    assert demo.cursor._held_buttons == {
        Qt.MouseButton.LeftButton: Qt.KeyboardModifier.NoModifier}
    assert demo.observer.events[0][0] == QEvent.Type.MouseButtonPress
    assert demo.clicked == []
    demo.actor.timer.start()
    return flow


def assert_stopped_immediately(demo):
    execution, actor, cursor = demo.execution, demo.actor, demo.cursor
    assert execution.done and not execution.timer.isActive()
    assert not actor.timer.isActive()
    assert not actor.motion.busy and not actor.approach.active
    assert not actor.presentation.busy
    assert actor.point_target is None and not actor.target_snapshot.available
    assert actor.world._app is None
    assert not actor.isVisible()
    assert not cursor.timer.isActive() and not cursor._highlight_timer.isActive()
    assert not cursor._animation_timer.isActive()
    assert cursor.resolve is None and cursor._highlight_resolve is None
    assert not cursor._held_buttons and not cursor._held_keys
    assert not cursor.isVisible() and not demo.intro.isVisible()
    assert execution.actor is execution.cursor is execution.intro is None
    assert demo.signals == []


def wait_for_terminal(demo, qtbot):
    calls = len(demo.resolver_calls)
    qtbot.waitUntil(lambda: len(demo.signals) == 1, timeout=2000)
    assert demo.signals[0]["valid_objects"] == dict.fromkeys(demo.owned, False)
    assert len(demo.resolver_calls) == calls
    assert all(not isValid(widget) for widget in demo.owned.values())
    report = json.loads((demo.execution.output / "tour-report.json").read_text(encoding="utf-8"))
    assert demo.execution.final_evidence == report
    assert report["cleanup"]["disposed"] == dict.fromkeys(demo.owned, True)
    return report


def test_finish_stops_real_presenter_and_disposes_before_completed(demo, qtbot):
    point_at_real_row(demo)
    target = demo.actor.point_target
    demo.host.resize(930, 720)
    demo.nav.setCurrentRow(2)
    demo.execution.timer.start()

    demo.execution._finish()

    assert_stopped_immediately(demo)
    assert demo.voice.calls == ["stop"] and demo.recording.calls == ["close"]
    report = wait_for_terminal(demo, qtbot)
    assert not isValid(target)
    assert demo.signals[0]["kind"] == "completed"
    assert demo.signals[0]["payload"] == (report,)
    assert report["status"] == "passed" and report["error"] == ""
    assert report["cleanup"]["status"] == "passed"
    stopped = report["cleanup"]["stopped_resources"]
    assert stopped["actor"] and not any(stopped["actor"].values())
    assert stopped["cursor"] and not any(stopped["cursor"].values())
    assert stopped["intro_visible"] is False
    assert report["settings_changed"] is False
    assert report["ui_state"]["restored"] is True
    assert report["ui_state"]["restoration_errors"] == []
    assert report["ui_state"]["differences"] == []
    assert report["ui_state"]["after"] == report["ui_state"]["before"]
    assert demo.nav.currentRow() == 0 and isValid(demo.host) and demo.host.isVisible()
    screenshot = Path(report["cleanup"]["screenshot"])
    assert screenshot.name == "restored-ui.png" and screenshot.is_file()
    assert not QImage(str(screenshot)).isNull()
    assert (demo.execution.output / "cleanup-evidence.json").is_file()


@pytest.mark.parametrize("phase", ["acquiring", "observed"])
def test_stop_read_only_flow_disposes_and_restores_without_input(demo, qtbot, phase):
    qtbot.waitExposed(demo.actor)
    # The shared strict fixture places before showing the actor, which clamps
    # to its initial tiny viewport. A stationary presenter needs a scene entry
    # after exposure, just as the real journey does.
    demo.actor.place(QPointF(350, 450))
    assert demo.actor.sceneRect().contains(demo.actor.robot.sceneBoundingRect())
    target = demo.host.tray_app_tab.save_dir_edit
    flow = demo.execution._observe(target, target_name="tray_app_tab.save_dir_edit")
    demo.execution.flow = flow
    next(flow)
    if phase == "observed":
        demo.actor.advance_frame(.5)
    assert demo.actor.observation_state.phase == phase
    binding = demo.actor.observation.target
    demo.execution.cancel()
    assert_stopped_immediately(demo)
    assert not demo.actor.observation.active
    assert demo.observer.events == [] and demo.clicked == []
    report = wait_for_terminal(demo, qtbot)
    assert not isValid(binding)
    assert report["error"] == "Demonstration cancelled" and report["status"] == "failed"
    assert report["cleanup"]["status"] == "passed" and report["cleanup_errors"] == []
    assert report["ui_state"]["restored"] and report["ui_state"]["differences"] == []
    assert not report["settings_changed"]
    assert report["acceptance_contract"] == "S0-budgeted-character-v2"
    assert demo.execution.pointing_events == []
    assert demo.execution.observation_events[-1]["command"]["outcome"] == "cancelled"
    assert demo.voice.calls == ["stop"] and demo.recording.calls == ["close"]


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_finish_closes_pressed_gesture_and_preserves_original_error(demo, qtbot, outcome):
    flow = hold_real_row_click(demo)
    demo.voice.error = "voice-stop failed"
    demo.recording.error = "recording-close failed"
    error = "Demonstration cancelled" if outcome == "cancelled" else "original demonstration error"
    details = "" if outcome == "cancelled" else "original traceback"

    if outcome == "cancelled":
        demo.execution.cancel()
    else:
        demo.execution._finish(error, details)

    assert_stopped_immediately(demo)
    with pytest.raises(StopIteration):
        next(flow)
    assert [event[0] for event in demo.observer.events] == [
        QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease]
    assert demo.observer.events[-1][1:] == (QPoint(-10, -10), Qt.MouseButton.NoButton)
    assert demo.clicked == [] and demo.nav.currentRow() == 0
    report = wait_for_terminal(demo, qtbot)
    assert demo.signals[0]["kind"] == "failed"
    assert demo.signals[0]["payload"] == (error, details)
    assert report["error"] == error and report["status"] == "failed"
    assert any("voice-stop failed" in item for item in report["cleanup_errors"])
    assert any("recording-close failed" in item for item in report["cleanup_errors"])
    assert isValid(demo.host) and demo.host.isVisible()
    # Repeated Stop cannot overwrite the first result or emit another terminal signal.
    demo.execution.cancel()
    demo.execution._finish("later error", "later traceback")
    assert len(demo.signals) == 1 and demo.execution.final_evidence == report


@pytest.mark.parametrize("deleted", ["target", "host"])
def test_finish_after_deletion_closes_pressed_gesture_without_stale_callbacks(demo, qtbot, deleted):
    flow = hold_real_row_click(demo)
    if deleted == "target":
        demo.nav.setViewport(QWidget())
        assert not isValid(demo.viewport)
    else:
        delete(demo.host)
        assert not isValid(demo.host)
    calls = len(demo.resolver_calls)

    demo.execution._finish("original deletion failure", "original traceback")

    assert not demo.execution.timer.isActive()
    assert demo.execution.actor is demo.execution.cursor is demo.execution.intro is None
    with pytest.raises(StopIteration):
        next(flow)
    if isValid(demo.cursor):
        assert not demo.cursor._held_buttons
        assert demo.cursor._highlight_resolve is None
        assert not demo.cursor._highlight_timer.isActive()
    assert demo.clicked == [] and len(demo.observer.events) == 1
    report = wait_for_terminal(demo, qtbot)
    assert len(demo.resolver_calls) == calls
    assert demo.signals[0]["payload"] == ("original deletion failure", "original traceback")
    assert report["error"] == "original deletion failure"
    if deleted == "target":
        assert isValid(demo.host) and demo.host.isVisible()
    else:
        assert report["ui_state"]["restoration_errors"]


def test_report_observes_settings_changes_instead_of_claiming_false(demo, qtbot):
    point_at_real_row(demo)
    demo.host.tray_app_tab.autostart_checkbox.setChecked(True)

    demo.execution._finish()

    report = wait_for_terminal(demo, qtbot)
    assert demo.signals[0]["kind"] == "failed"
    assert report["status"] == "failed"
    assert "UI state differs after restoration" in report["error"]
    assert report["settings_changed"] is True
    state = report["ui_state"]
    assert state["settings_changed"] is True
    path = "host.tray_app_tab.autostart_checkbox"
    assert state["before"]["settings"][path] is False
    assert state["after"]["settings"][path] is True
    assert {"path": "settings." + path, "before": False, "after": True} in state["differences"]
    assert demo.host.tray_app_tab.autostart_checkbox.isChecked()


def test_stop_releases_presenter_before_waiting_for_recording_writer(demo, qtbot):
    hold_real_row_click(demo)
    close = demo.recording.close

    def check_before_writer_close():
        assert not demo.actor.timer.isActive()
        assert not demo.actor.approach.active and demo.actor.point_target is None
        assert not demo.cursor._highlight_timer.isActive()
        assert demo.cursor._highlight_resolve is None and not demo.cursor._held_buttons
        assert demo.observer.events[-1][1] == QPoint(-10, -10)
        close()

    demo.recording.close = check_before_writer_close
    demo.execution.cancel()
    report = wait_for_terminal(demo, qtbot)
    assert report["error"] == "Demonstration cancelled"
    assert report["cleanup_errors"] == []


def test_stop_keeps_diagnostic_failure_from_generator_close(demo, qtbot, monkeypatch):
    execution = demo.execution
    execution.flow = execution._click_navigation(demo.viewport, demo.region, target_name="nav.tray_app_tab")
    advance_until_ready(demo.actor, next(execution.flow))
    next(execution.flow)  # Pointing hold.
    next(execution.flow)  # Shared before-click hold.
    next(execution.flow)  # Actual mouse press.
    assert demo.cursor._held_buttons
    record = execution._record_point

    def fail_interruption(event, **details):
        if event == "interrupted":
            raise OSError("interruption evidence unavailable")
        record(event, **details)

    monkeypatch.setattr(execution, "_record_point", fail_interruption)
    execution.cancel()
    report = wait_for_terminal(demo, qtbot)
    assert report["error"] == "Demonstration cancelled"
    assert any("interruption evidence unavailable" in error for error in report["cleanup_errors"])
    assert report["cleanup"]["status"] == "failed"
    assert demo.clicked == []
    assert demo.observer.events[-1][1] == QPoint(-10, -10)
