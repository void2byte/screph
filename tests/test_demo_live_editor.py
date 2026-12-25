"""Real Qt input, persistence and repeat playback for editor demonstrations."""
from copy import deepcopy
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QAction, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QPushButton, QWidget

from application_test_lab.demo_authoring import ScriptStore, default_scene, validate_script
from application_test_lab.demo_choreography import validate_gesture, widget_identity, widget_target
from application_test_lab.demo_editor import DemoEditorSession
from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.execution import ScenarioExecution
from application_test_lab.guided_tour.clock import ActiveClock
from application_test_lab.guided_tour.overlay import TourCursor
from application_test_lab.ui.demo_script_editor import DemoScriptEditor
from application_test_lab.ui.demonstrations_panel import DemonstrationsPanel


SCENARIO = "demo.program-overview"


class Execution(ScenarioExecution):
    def __init__(self, host, cursor, *, editor=True, actor=None):
        super().__init__()
        self.parameters = {"editor_mode": editor, "character_enabled": actor is not None}
        self.scenario_id, self.host, self.cursor = SCENARIO, host, cursor
        self.clock = cursor.clock.active_clock
        self.final_evidence = {}
        self.advancing = self.done = self.cancel_requested = False
        self.waiting = None
        self.events = []
        self.presentation_event.connect(self.events.append)
        if actor is not None:
            self.demonstration_character = NS(director=NS(actor=actor),
                                               scene_actions=NS(cancel=lambda _reason: None))

    def cancel(self):
        self.cancel_requested = self.done = True
        self.finishing.emit()


def setup(qtbot, *, character=False, editor=True):
    host = QWidget()
    host.setObjectName("editorTestHost")
    host.resize(900, 640)
    button = QPushButton("Target", host)
    button.setObjectName("editorTarget")
    button.setGeometry(110, 110, 130, 45)
    host.show()
    qtbot.addWidget(host)
    clock = ActiveClock()
    cursor = TourCursor(host, active_clock=clock)
    cursor.position, cursor._has_position = QPointF(180, 135), True
    cursor.show()
    actor = None
    if character:
        from screph_character.robot_actor import RobotActor
        actor = RobotActor(host)
        actor.show()
    ex = Execution(host, cursor, editor=editor, actor=actor)
    session = DemoEditorSession(ex)
    card = scene_cards(SCENARIO)[0]
    scene = NS(key=card.key, values=default_scene(card))
    session.enter_scene(scene)
    session.timer.stop()  # Tests advance the same owner explicitly except replay.
    return host, button, cursor, actor, ex, session, scene


def move(host, point):
    global_point = host.mapToGlobal(point)
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(global_point),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QCoreApplication.sendEvent(host, event)


def gesture(host, *, kind="cursor"):
    return {"id": uuid4().hex, "kind": kind, "at_seconds": 0., "seconds": .15,
            "host": widget_identity(host), "points": [{"t": 0., "x": .2, "y": .3},
                                                        {"t": .5, "x": .6, "y": .4},
                                                        {"t": 1., "x": .8, "y": .7}]}


def test_space_takeover_records_real_pointer_and_autosaves_for_replay(qtbot, tmp_path):
    host, button, cursor, _, ex, session, scene = setup(qtbot)
    editor = DemoScriptEditor(store=ScriptStore(tmp_path))
    qtbot.addWidget(editor)
    editor.set_scenario(SCENARIO)
    ex.presentation_event.connect(lambda event: editor.record_gesture({**event, "scenario_id": SCENARIO})
                                 if event["event"] == "demo_editor_gesture" else None)
    original = editor.document_for(SCENARIO)
    clicks = []
    button.clicked.connect(lambda: clicks.append(True))
    ex.advancing = True
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    ex.advancing = False
    assert clicks == [True]
    qtbot.keyClick(host, Qt.Key.Key_Space)
    assert ex.clock.paused and session.blocking()
    qtbot.mouseClick(host, Qt.MouseButton.LeftButton, pos=QPoint(180, 135))
    assert host.property("demoCursorRecording") is True
    move(host, QPoint(410, 240))
    move(host, QPoint(720, 420))
    qtbot.keyClick(host, Qt.Key.Key_Space)
    assert not ex.clock.paused and not session.blocking()
    assert clicks == [True]
    document = editor.store.load(SCENARIO)
    recorded = document["scenes"][scene.key]["gestures"]
    assert len(recorded) == 1 and recorded[0]["points"][-1]["x"] == .8
    assert original["scenes"] == {}  # The launch snapshot stays independent.
    editor.record_gesture({**ex.final_evidence["demo_editor_gestures"][0], "scenario_id": SCENARIO})
    assert len(editor.store.load(SCENARIO)["scenes"][scene.key]["gestures"]) == 1
    session.close()

    host.resize(1000, 700)
    replay = DemoEditorSession(Execution(host, cursor, editor=False))
    replay.enter_scene(NS(key=scene.key, values=document["scenes"][scene.key]))
    qtbot.waitUntil(lambda: bool(replay.ex.final_evidence.get("demo_gestures")), timeout=3000)
    assert cursor.position == QPointF(800, recorded[0]["points"][-1]["y"] * 700)
    evidence = replay.ex.final_evidence["demo_gestures"][0]
    assert evidence["status"] == "completed" and evidence["position_matches"]
    assert evidence["final_point"] == pytest.approx([cursor.position.x() / host.width(), cursor.position.y() / host.height()])
    replay.close()


@pytest.mark.parametrize("character", [False, True])
def test_ctrl_wheel_zoom_returns_real_widget_and_records_target(qtbot, character):
    host, button, cursor, actor, ex, session, scene = setup(qtbot, character=character)
    before = button.geometry()
    point = button.rect().center()
    wheel = QWheelEvent(QPointF(point), QPointF(button.mapToGlobal(point)), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QCoreApplication.sendEvent(button, wheel)
    assert ex.clock.paused and session.zoom.busy
    zoom = session.zoom
    if actor is None:
        zoom.set_live(False)
    for _ in range(160):
        (actor.advance_frame if actor else zoom.advance_frame)(1 / 30)
        if zoom.state == "hold":
            break
    assert zoom.state == "hold"
    assert (zoom.element_rect.center() - QPointF(host.rect().center())).manhattanLength() <= 2.
    assert zoom.current_scale == pytest.approx(1.25)
    assert button.geometry() == before
    session.restore_zoom()
    for _ in range(160):
        (actor.advance_frame if actor else zoom.advance_frame)(1 / 30)
        session._tick()
        if not zoom.busy:
            break
    assert not zoom.busy and button.geometry() == before and button.isVisible()
    assert not ex.clock.paused
    recorded = ex.final_evidence["demo_editor_gestures"][-1]["gesture"]
    assert recorded["target"] == widget_target(host, button)
    assert recorded["scale"] == 1.25
    session.close()


def test_context_menu_is_target_specific_and_character_actions_are_recorded(qtbot):
    host, button, cursor, actor, ex, session, scene = setup(qtbot, character=True)
    qtbot.mouseClick(button, Qt.MouseButton.RightButton)
    menu = session._menu
    assert menu.objectName() == "demoElementMenu"
    names = {action.objectName() for action in menu.actions()}
    assert {"demoElementFocus", "demoElementPress", "demoElementCharacterZoom"} <= names
    menu.close()
    center = actor.mapFromScene(actor.robot.sceneBoundingRect().center())
    point = actor.viewport().mapToGlobal(center)
    session._context_menu(button, QPointF(point))
    assert session._menu.objectName() == "demoCharacterMenu"
    action = session._menu.findChild(QAction, "demoCharacterAction_thumbs_up")
    assert action is not None
    action.trigger()
    assert actor.editor_action_busy and ex.clock.paused
    actor.advance_frame(2.1)
    session._tick()
    assert not actor.editor_action_busy
    assert ex.final_evidence["demo_editor_gestures"][-1]["gesture"]["action"] == "thumbs_up"
    assert ex.final_evidence["demo_gestures"][-1]["status"] == "completed"
    session.close()
    assert not ex.clock.paused


def test_character_disabled_skips_only_character_path_and_plays_cursor(qtbot):
    host, button, cursor, _, ex, session, scene = setup(qtbot, editor=False)
    session.leave_scene(scene)
    scene.values["gestures"] = [gesture(host, kind="character"), gesture(host)]
    session.enter_scene(scene)
    qtbot.waitUntil(lambda: len(ex.final_evidence.get("demo_gestures", [])) == 2, timeout=3000)
    assert [row["status"] for row in ex.final_evidence["demo_gestures"]] == ["skipped", "completed"]
    assert cursor.position == QPointF(host.width() * .8, host.height() * .7)
    session.close()


@pytest.mark.parametrize("interruption", ["cancel", "replace", "target_hidden"])
def test_saved_character_action_cannot_report_an_interruption_as_completion(qtbot, interruption):
    host, button, cursor, actor, ex, session, scene = setup(qtbot, character=True)
    saved = gesture(host, kind="character_action")
    saved.pop("points")
    saved.update(action="point_both", seconds=2., target=widget_target(host, button))
    session._start_replay(saved)
    token = actor.editor_action.run_id
    actor.advance_frame(.3)
    if interruption == "cancel":
        actor.cancel_editor_action()
    elif interruption == "replace":
        actor.play_editor_action("coffee")
    else:
        button.hide()
    session._tick()
    row = ex.final_evidence["demo_gestures"][-1]
    assert row["status"] == "interrupted" and row["action_run_id"] == token
    assert row["reason"] in {"cancelled", "replaced", "target-unavailable"}
    assert row["actor_seconds"] == pytest.approx(.3)
    assert ex.final_evidence["demo_editor_errors"] and not ex.clock.paused
    session.close()


@pytest.mark.parametrize("invalid_action", [[], {}, None])
def test_script_validation_rejects_non_string_character_actions(qtbot, invalid_action):
    host, _, _, _, _, session, _ = setup(qtbot)
    saved = gesture(host, kind="character_action")
    saved.pop("points")
    saved["action"] = invalid_action
    with pytest.raises(ValueError, match="действие персонажа"):
        validate_gesture(saved)
    session.close()


@pytest.mark.parametrize("interruption", ["cancel", "target_hidden", "host_resize"])
def test_saved_zoom_cannot_report_an_interruption_as_completion(qtbot, interruption):
    host, button, cursor, _, ex, session, scene = setup(qtbot)
    saved = gesture(host, kind="zoom")
    saved.pop("points")
    saved.update(seconds=.5, hold_seconds=.2, scale=1.5, target=widget_target(host, button))
    session._start_replay(saved)
    session.zoom.set_live(False)
    session.zoom.advance_frame(.3)
    if interruption == "cancel":
        session.zoom.dispose("cancelled")
    elif interruption == "target_hidden":
        button.hide()
    else:
        host.resize(920, 650)
    session._tick()
    row = ex.final_evidence["demo_gestures"][-1]
    assert row["status"] == "interrupted"
    assert row["reason"] in {"cancelled", "target_unavailable", "unavailable", "host_changed", "geometry_changed"}
    assert ex.final_evidence["demo_editor_errors"] and not session.pending
    assert not ex.clock.paused and session.zoom is None
    session.close()


def test_context_action_failure_is_logged_and_releases_pause(qtbot, monkeypatch):
    from screph_character.presentation.zoom import ElementZoom
    host, button, cursor, _, ex, session, scene = setup(qtbot)
    monkeypatch.setattr(ElementZoom, "start", lambda *_args, **_kwargs: False)
    qtbot.mouseClick(button, Qt.MouseButton.RightButton)
    assert ex.clock.paused
    action = next(action for action in session._menu.actions() if action.objectName() == "demoElementZoom2.0")
    action.trigger()
    assert not ex.clock.paused and session.zoom is None
    assert ex.final_evidence["demo_editor_errors"] == ["Не удалось увеличить выбранный элемент"]
    assert any(event["event"] == "demo_editor_error" for event in ex.events)
    with pytest.raises(RuntimeError, match="Не удалось увеличить"):
        session.blocking()
    session.close()


@pytest.mark.parametrize("kind", ["cursor", "zoom"])
def test_space_pauses_saved_gesture_and_allows_pointer_takeover(qtbot, kind):
    host, button, cursor, _, ex, session, scene = setup(qtbot)
    saved = gesture(host)
    if kind == "zoom":
        saved.pop("points")
        saved.update(kind="zoom", target=widget_target(host, button), scale=1.5, hold_seconds=.1)
    session._start_replay(saved)
    qtbot.keyClick(host, Qt.Key.Key_Space)
    assert session.replay_paused and ex.clock.paused
    position = QPointF(cursor.position)
    zoom_center = QPointF(session.zoom.element_rect.center()) if session.zoom else None
    qtbot.wait(120)
    session._tick()
    assert cursor.position == position and not ex.final_evidence.get("demo_gestures")
    if session.zoom:
        assert session.zoom.element_rect.center() == zoom_center and session.zoom.current_scale == 1.
    qtbot.mouseClick(host, Qt.MouseButton.LeftButton, pos=position.toPoint())
    assert host.property("demoCursorRecording")
    move(host, QPoint(720, 420))
    qtbot.keyClick(host, Qt.Key.Key_Space)
    assert not session.replay_paused and not ex.clock.paused
    assert ex.final_evidence["demo_editor_gestures"][-1]["gesture"]["points"][-1]["x"] == .8
    session.timer.start()
    qtbot.waitUntil(lambda: bool(ex.final_evidence.get("demo_gestures")), timeout=5000)
    row = ex.final_evidence["demo_gestures"][0]
    assert row["duration_matches"] and row.get("position_matches", True)
    assert row["manual_pause_seconds"] >= .1
    assert row["wall_seconds"] - row["actual_seconds"] == pytest.approx(row["manual_pause_seconds"], abs=.002)
    session.close()


def test_editor_launch_snapshots_all_motion_and_ordinary_launch_disables_capture(qtbot, tmp_path):
    panel = DemonstrationsPanel(script_store=ScriptStore(tmp_path))
    qtbot.addWidget(panel)
    plans = []
    panel.plan_requested.connect(plans.append)
    panel.editor_run_selected.click()
    scenario = panel.current_id()
    assert plans[-1].parameters[scenario]["editor_mode"] is True
    panel.run_selected.click()
    assert plans[-1].parameters[scenario]["editor_mode"] is False
    panel.set_running(True)
    assert not panel.editor_run_selected.isEnabled() and not panel.editor.buttons["preview"].isEnabled()


@pytest.mark.parametrize("mutation", [lambda value: value.update(seconds=float("nan")),
                                       lambda value: value.update(kind=[]),
                                       lambda value: value["points"][-1].update(x=2.),
                                       lambda value: value.update(method="eval"),
                                       lambda value: value.update(id="../../file")])
def test_bad_motion_never_enters_script(qtbot, mutation):
    host = QWidget()
    qtbot.addWidget(host)
    value = gesture(host)
    mutation(value)
    with pytest.raises(ValueError):
        validate_gesture(value)
