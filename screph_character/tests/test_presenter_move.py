"""Real offscreen actor movement with explicitly synthetic playback receipts."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPointF, QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QLineEdit, QListWidget,
                              QListWidgetItem, QWidget)
from shiboken6 import isValid

from screph_character.demos.robot_demo_state import DemoUiState
from screph_character.demos.robot_presenter_move import PresenterMoveId
from screph_character.demos.robot_scenario import (INTRO, LOGGING, TRAY, RobotCursor,
                                                 RobotDemoExecution, Wait)
from screph_character.robot_actor import RobotActor


class SyntheticPlayer:
    """No media backend or native speech qualification is implied."""

    def __init__(self, path):
        self.path, self.position_ms = path, 0
        self.state = QMediaPlayer.PlaybackState.PlayingState

    def source(self):
        return QUrl.fromLocalFile(str(self.path))

    def position(self):
        return self.position_ms

    def playbackState(self):
        return self.state


class SyntheticNarration:
    def __init__(self, player, execution):
        self.audio = SimpleNamespace(player=player)
        self.execution, self.busy, self.error = execution, True, ""
        self.stop_receipts = []

    def stop(self):
        self.stop_receipts.append(self.execution.movement_events[-1]["phase"]
                                  if self.execution.movement_events else None)
        self.busy = False
        self.audio.player.state = QMediaPlayer.PlaybackState.StoppedState


class InputEvents(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.events = []

    def eventFilter(self, _widget, event):
        if event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                            QEvent.Type.KeyPress, QEvent.Type.KeyRelease}:
            self.events.append(event.type())
        return False


@pytest.fixture
def presenter(qtbot, tmp_path, monkeypatch):
    host = QWidget()
    # Keep restoration inside the offscreen plugin's default screen. The real
    # 1280px settings composition is qualified by the consumer component test.
    host.resize(740, 680)
    host.move(30, 40)
    qtbot.addWidget(host)
    host.nav_list = QListWidget(host)
    host.nav_list.setGeometry(0, 265, 190, 140)
    rows = tuple(QListWidgetItem(name, host.nav_list) for name in ("Initial", "Tray"))
    host.nav_list.setCurrentRow(0)
    host.tray_app_tab = QWidget(host)
    page = host.tray_app_tab
    page.setGeometry(450, 500, 270, 150)
    page.autostart_checkbox = QCheckBox("Autostart", page)
    page.autostart_checkbox.setChecked(True)
    page.save_dir_edit = QLineEdit("original-folder", page)
    page.save_dir_edit.setGeometry(0, 50, 260, 30)
    events = InputEvents(host)
    for widget in (host.nav_list.viewport(), page.autostart_checkbox, page.save_dir_edit):
        widget.installEventFilter(events)
    context = SimpleNamespace(workspace_root=tmp_path,
                              application=SimpleNamespace(main_window=host))
    execution = RobotDemoExecution(context)
    execution.output.mkdir()
    host.show()
    qtbot.waitExposed(host)
    execution.ui_state = DemoUiState(host)
    actor = RobotActor(host)
    actor.timer.stop()
    cursor = RobotCursor(host)
    execution.actor, execution.cursor = actor, cursor
    actor.show()
    qtbot.waitExposed(host)
    qtbot.waitExposed(actor)
    actor.place(QPointF(320, 200))
    actor.advance_frame(0)
    clock = SimpleNamespace(now=0.)
    execution.clock = SimpleNamespace(elapsed=lambda: clock.now)
    path = tmp_path / "synthetic-tray.no-audio"
    player = SyntheticPlayer(path)
    narration = SyntheticNarration(player, execution)
    execution.demo_narration = narration
    monkeypatch.setattr("screph_character.demos.robot_scenario.narration_asset", lambda *_a, **_kw: path)
    surface = SimpleNamespace(host=host, page=page, rows=rows, execution=execution, actor=actor,
                              cursor=cursor, clock=clock, player=player, narration=narration,
                              events=events, flows=[])
    try:
        yield surface
    finally:
        for flow in surface.flows:
            flow.close()
        execution.timer.stop()
        execution._cleanup_timer.stop()
        if isValid(actor):
            actor.stop()
        if isValid(cursor):
            cursor.stop()
        execution.deleteLater()


def start_walk(surface):
    flow = surface.execution._move_presenter()
    surface.flows.append(flow)
    wait = next(flow)
    assert isinstance(wait, Wait) and not wait.predicate()
    assert surface.actor.motion.goal is None
    surface.player.position_ms = 10
    surface.clock.now = .01
    assert wait.predicate()
    return flow, next(flow)


def frame(surface, seconds=.1):
    surface.clock.now += seconds
    if surface.player.state == QMediaPlayer.PlaybackState.PlayingState:
        surface.player.position_ms += round(seconds * 1000)
    surface.actor.advance_frame(seconds)


def arrive(surface, wait):
    for _ in range(150):
        if wait.predicate():
            return
        frame(surface)
    pytest.fail("Accepted presenter leg did not arrive")


def test_walk_waits_for_actual_audio_then_accepts_exact_route_and_arrives(presenter):
    flow, wait = start_walk(presenter)
    move = presenter.execution._presenter_move
    assert presenter.actor.motion.busy and move.path
    assert move.path[0]["start"]["x"] == 320
    assert move.path[-1]["end"]["x"] == 640
    assert presenter.actor.motion.speed == 100
    assert not presenter.actor.motion.prefer_jump
    assert presenter.actor.robot.pos() == QPointF(320, 200)
    arrive(presenter, wait)
    with pytest.raises(StopIteration) as finished:
        next(flow)
    assert finished.value.value == PresenterMoveId(1)
    assert presenter.actor.robot.pos() == QPointF(640, 200)
    assert presenter.actor.motion.reached and not presenter.actor.motion.busy
    assert move.phase == "reached" and not move.active
    assert len(move.witness) == 2
    before, after = move.witness
    assert before["position"] != after["position"] and before["time"] < after["time"]
    assert before["audio"]["file"] == after["audio"]["file"]
    assert Path(before["audio"]["file"]) == presenter.player.path
    assert before["audio"]["state"] == after["audio"]["state"] == "PlayingState"
    assert before["audio"]["position_ms"] < after["audio"]["position_ms"]
    assert before["engine_busy"] and after["engine_busy"]
    assert presenter.events.events == [] and presenter.page.autostart_checkbox.isChecked()
    assert presenter.page.save_dir_edit.text() == "original-folder"
    assert presenter.execution.pointing_events == presenter.execution.observation_events == []
    assert len(presenter.execution.movement_events) == 5
    assert presenter.execution.interaction_events == presenter.execution.movement_events
    terminal = json.loads((presenter.execution.output / "active-presenter-move.json").read_text())
    assert terminal["phase"] == "reached" and terminal["actual_goal_reached"]
    assert terminal["motion_speech_witness"] and not terminal["cancel_ready"]
    assert all(event["kind"] == "presenter_move" for event in presenter.execution.movement_events)


def test_live_cancel_ready_requires_witness_and_current_motion(presenter):
    _flow, wait = start_walk(presenter)
    first = json.loads((presenter.execution.output / "active-presenter-move.json").read_text())
    assert first["engine_busy"] and not first["cancel_ready"]
    frame(presenter, .15)
    assert not wait.predicate()
    ready = json.loads((presenter.execution.output / "active-presenter-move.json").read_text())
    assert ready["phase"] == "moving" and ready["engine_busy"]
    assert ready["motion_speech_witness"] and ready["cancel_ready"]


@pytest.mark.parametrize("loss", ["paused", "stopped", "different-clip"])
def test_live_cancel_ready_does_not_outlive_current_tray_playback(presenter, loss):
    flow, wait = start_walk(presenter)
    frame(presenter, .15)
    assert not wait.predicate()
    before = json.loads((presenter.execution.output / "active-presenter-move.json").read_text())
    assert before["cancel_ready"]
    if loss == "different-clip":
        presenter.player.path = presenter.player.path.with_name("superseding-clip.no-audio")
        with pytest.raises(RuntimeError, match="narration_superseded"):
            wait.predicate()
        flow.close()
    else:
        presenter.player.state = (QMediaPlayer.PlaybackState.PausedState if loss == "paused"
                                  else QMediaPlayer.PlaybackState.StoppedState)
        assert not wait.predicate()
    after = json.loads((presenter.execution.output / "active-presenter-move.json").read_text())
    assert after["motion_speech_witness"] and not after["cancel_ready"]


@pytest.mark.parametrize("failure", ["blocked", "clamped", "wrong-entry"])
def test_initial_movement_rejects_unaccepted_goal_or_scene_entry(presenter, qtbot, failure):
    if failure == "blocked":
        wall = QFrame(presenter.host)
        wall.setProperty("robotObstacle", True)
        wall.setGeometry(480, 0, 70, 756)
        wall.show()
    elif failure == "clamped":
        presenter.host.resize(500, 756)
        qtbot.waitUntil(lambda: presenter.actor.width() == 500)
    else:
        presenter.actor.place(QPointF(330, 200))
    flow = presenter.execution._move_presenter()
    presenter.flows.append(flow)
    wait = next(flow)
    presenter.player.position_ms = 10
    assert wait.predicate()
    reason = {"blocked": "blocked", "clamped": "goal_adjusted", "wrong-entry": "scene_entry_not_reached"}[failure]
    with pytest.raises(RuntimeError, match=reason):
        next(flow)
    assert presenter.execution.movement_events[-1]["phase"] == "rejected"
    assert not presenter.actor.motion.busy
    assert presenter.events.events == []


@pytest.mark.parametrize("failure", ["superseded", "same-goal-superseded", "stopped", "timeout"])
def test_movement_detects_lost_motion_ownership_and_timeout(presenter, failure):
    flow, wait = start_walk(presenter)
    if failure == "superseded":
        presenter.actor.walk_to(QPointF(700, 200))
    elif failure == "same-goal-superseded":
        presenter.actor.walk_to(QPointF(640, 200))
    elif failure == "stopped":
        presenter.actor.motion.stop()
    else:
        presenter.clock.now += 21
    reason = {"superseded": "goal_superseded", "same-goal-superseded": "path_superseded",
              "stopped": "stopped", "timeout": "movement_timeout"}[failure]
    with pytest.raises(RuntimeError, match=reason):
        wait.predicate()
    flow.close()
    assert not presenter.actor.motion.busy
    assert presenter.execution.movement_events[-1]["reason"] == reason
    assert presenter.events.events == []


@pytest.mark.parametrize("failure", ["stopped", "wrong-clip", "error", "timeout"])
def test_audio_must_be_the_started_tray_clip_before_movement(presenter, failure):
    flow = presenter.execution._move_presenter()
    presenter.flows.append(flow)
    wait = next(flow)
    if failure == "stopped":
        presenter.narration.busy = False
        presenter.player.state = QMediaPlayer.PlaybackState.StoppedState
    elif failure == "wrong-clip":
        presenter.player.path = presenter.player.path.with_name("different-clip.no-audio")
    elif failure == "error":
        presenter.narration.error = "synthetic playback failure"
    else:
        presenter.clock.now = 11.
    with pytest.raises(RuntimeError, match="narration_"):
        wait.predicate()
    flow.close()
    assert presenter.actor.robot.pos() == QPointF(320, 200)
    assert not presenter.actor.motion.busy and presenter.events.events == []


def test_arrival_without_two_actual_in_motion_audio_samples_remains_unproven(presenter):
    flow, wait = start_walk(presenter)
    presenter.player.state = QMediaPlayer.PlaybackState.StoppedState
    presenter.narration.busy = False
    for _ in range(100):
        frame(presenter)
        if not presenter.actor.motion.busy:
            break
    assert presenter.actor.robot.pos() == QPointF(640, 200)
    with pytest.raises(RuntimeError, match="motion_speech_unproven"):
        wait.predicate()
    flow.close()
    terminal = presenter.execution.movement_events[-1]
    assert terminal["actual_goal_reached"] and not terminal["motion_speech_witness"]
    assert terminal["phase"] == "rejected" and not terminal["cancel_ready"]


@pytest.mark.parametrize("stage", ["waiting-audio", "walking"])
def test_actual_execution_cancel_records_before_audio_dispose_and_restores_ui(presenter, qtbot, stage):
    if stage == "walking":
        flow, wait = start_walk(presenter)
        frame(presenter, .2)
        assert not wait.predicate()
    else:
        flow = presenter.execution._move_presenter()
        presenter.flows.append(flow)
        next(flow)
    execution = presenter.execution
    execution.flow = flow
    presenter.host.nav_list.setCurrentRow(1)
    presenter.host.resize(1000, 700)
    failed = []
    execution.failed.connect(lambda *_args: failed.append(True))
    execution.cancel()
    assert execution.movement_events[-1]["phase"] == "cancelled"
    assert presenter.narration.stop_receipts == ["cancelled"]
    assert not presenter.actor.motion.busy
    assert not presenter.actor.timer.isActive() and not presenter.cursor.isVisible()
    assert presenter.events.events == []
    qtbot.waitUntil(lambda: bool(failed), timeout=2000)
    assert not isValid(presenter.actor) and not isValid(presenter.cursor)
    report = execution.final_evidence
    assert report["status"] == "failed" and report["error"] == "Demonstration cancelled"
    assert report["cleanup"]["status"] == "passed" and not report["cleanup_errors"]
    assert report["ui_state"]["restored"] and not report["ui_state"]["differences"]
    assert not report["settings_changed"] and presenter.host.nav_list.currentRow() == 0
    assert report["acceptance_contract"] == "S0-budgeted-character-v2"
    assert report["expected_interactions"] == {
        "strict_navigation": 2,
        "read_only_fields": 3,
        "scene_crt_transitions": 2,
    }
    trace = json.loads((execution.output / "movement-events.json").read_text())
    assert trace["events"][-1]["phase"] == "cancelled"


def test_journal_failure_during_flow_close_still_stops_motion(presenter, monkeypatch):
    flow, _wait = start_walk(presenter)
    monkeypatch.setattr(presenter.execution._presenter_move, "_publish",
                        lambda _receipt: (_ for _ in ()).throw(OSError("synthetic receipt disk failure")))
    flow.close()
    assert not presenter.actor.motion.busy
    assert "synthetic receipt disk failure" in presenter.execution._pointing_errors[-1]


@pytest.mark.parametrize("failure", ["empty-path", "false-arrival"])
def test_empty_route_or_reached_flag_without_actual_arrival_cannot_complete(presenter, monkeypatch, failure):
    if failure == "empty-path":
        walk = presenter.actor.walk_to

        def empty_path(*args, **kwargs):
            walk(*args, **kwargs)
            presenter.actor.motion.segments.clear()

        monkeypatch.setattr(presenter.actor, "walk_to", empty_path)
        flow = presenter.execution._move_presenter()
        presenter.flows.append(flow)
        wait = next(flow)
        presenter.player.position_ms = 10
        assert wait.predicate()
        with pytest.raises(RuntimeError, match="empty_path"):
            next(flow)
    else:
        flow, wait = start_walk(presenter)
        presenter.actor.motion.segments.clear()
        presenter.actor.motion.reached = True
        with pytest.raises(RuntimeError, match="goal_not_reached"):
            wait.predicate()
        flow.close()
    assert presenter.actor.robot.pos() == QPointF(320, 200)
    assert presenter.execution.movement_events[-1]["phase"] == "rejected"
    assert not presenter.actor.motion.busy


def test_movement_failure_retains_original_reason_when_terminal_receipt_write_fails(presenter, monkeypatch):
    flow, wait = start_walk(presenter)
    monkeypatch.setattr(presenter.execution._presenter_move, "_publish",
                        lambda _receipt: (_ for _ in ()).throw(OSError("synthetic receipt disk failure")))
    presenter.actor.walk_to(QPointF(700, 200))
    with pytest.raises(RuntimeError, match="goal_superseded") as failure:
        wait.predicate()
    assert "synthetic receipt disk failure" in " ".join(failure.value.__notes__)
    flow.close()
    assert not presenter.actor.motion.busy


def test_journey_waits_for_one_presenter_leg_before_read_only_fields(presenter, monkeypatch):
    """Narrow media/navigation collaborators expose the real generator order."""
    execution = presenter.execution
    events, observed = [], []
    gate = SimpleNamespace(reached=False)
    tray = presenter.page
    for name in ("autostart_label", "save_dir_label", "hotkey_label", "save_dir_button"):
        setattr(tray, name, QWidget(tray))
    combo = QComboBox(presenter.host)
    combo.addItem("Info")
    logging = SimpleNamespace(root_level_combo=combo, root_level_label=QWidget(presenter.host),
                              log_to_file_checkbox=QCheckBox(presenter.host),
                              console_enabled_checkbox=QCheckBox(presenter.host))

    class Recording:
        def __init__(self, *_args, **_kwargs):
            pass

        def start_step(self, *_args, **_kwargs):
            pass

    def play(text):
        events.append(("play", text))

    def navigate(attr):
        events.append(("navigate", attr))
        if False:
            yield
        return tray if attr == "tray_app_tab" else logging

    def move():
        events.append(("move", None))
        yield Wait(lambda: gate.reached, float("inf"))

    def observe(widget, _rectangle=None, *, avoid=(), target_name=""):
        observed.append(widget)
        events.append(("observe", target_name))
        if False:
            yield

    def voice():
        if False:
            yield

    monkeypatch.setattr("screph_character.demos.robot_scenario.RobotActor", lambda _host: presenter.actor)
    monkeypatch.setattr("screph_character.demos.robot_scenario.RobotCursor", lambda *_a, **_kw: presenter.cursor)
    monkeypatch.setattr("screph_character.demos.robot_scenario.RobotRecording", Recording)
    monkeypatch.setattr("screph_character.demos.robot_scenario.DemoNarration", lambda *_a, **_kw: presenter.narration)
    monkeypatch.setattr(presenter.actor, "bind_audio", lambda *_args: None)
    monkeypatch.setattr(presenter.narration, "play", play, raising=False)
    monkeypatch.setattr(execution, "_navigate", navigate)
    monkeypatch.setattr(execution, "_move_presenter", move)
    monkeypatch.setattr(execution, "_observe", observe)
    monkeypatch.setattr(execution, "_wait_voice", voice)
    monkeypatch.setattr(execution, "_capture", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(execution, "_settle", lambda _seconds: Wait(lambda: True, float("inf")))
    flow = execution._journey()
    presenter.flows.append(flow)
    for _ in range(10):
        wait = next(flow)
        if not wait.predicate():
            break
    else:
        pytest.fail("Journey did not wait at the presenter leg")
    assert events == [("play", INTRO), ("navigate", "tray_app_tab"), ("play", TRAY), ("move", None)]
    assert observed == []
    gate.reached = True
    for _ in range(10):
        next(flow)
        if len(observed) == 3:
            break
    assert observed == [tray.autostart_checkbox, tray.save_dir_edit, combo]
    assert events.count(("move", None)) == 1
    assert events[-3:] == [("navigate", "logging_settings_tab"), ("play", LOGGING),
                           ("observe", "logging_settings_tab.root_level_combo")]
    flow.close()
    execution.intro.deleteLater()
    execution.intro = None
