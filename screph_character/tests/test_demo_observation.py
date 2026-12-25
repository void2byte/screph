"""Read-only demo fields retain live presentation without authorizing input."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QWidget
from shiboken6 import delete, isValid

from screph_character.demos.robot_scenario import RobotCursor, RobotDemoExecution, Wait
from screph_character.demos.robot_demo_evidence import stopped_resources
from screph_character.observation import ObservationId
from screph_character.robot_actor import RobotActor


class InputEvents(QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.events = []
        widget.installEventFilter(self)

    def eventFilter(self, _widget, event):
        if event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                            QEvent.Type.KeyPress, QEvent.Type.KeyRelease}:
            self.events.append(event.type())
        return False


@pytest.fixture(params=["autostart_checkbox", "save_dir_edit", "root_level_combo"])
def observation_surface(qtbot, tmp_path, request):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    if request.param == "autostart_checkbox":
        target = QCheckBox("Autostart", host)
        target.setChecked(True)
        value = target.isChecked
    elif request.param == "save_dir_edit":
        target = QLineEdit("original-folder", host)
        value = target.text
    else:
        target = QComboBox(host)
        target.addItems(["Info", "Debug"])
        value = target.currentIndex
    target.setObjectName(request.param)
    target.setGeometry(470, 100, 180, 30)
    avoid = QLabel("Protected label", host)
    avoid.setGeometry(470, 140, 180, 30)
    events = InputEvents(target)
    actor = RobotActor(host)
    actor.timer.stop()
    cursor = RobotCursor(host)
    context = SimpleNamespace(workspace_root=tmp_path,
                              application=SimpleNamespace(main_window=host))
    execution = RobotDemoExecution(context)
    execution.actor, execution.cursor = actor, cursor
    execution._settle = lambda _seconds: Wait(lambda: True, float("inf"))
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(320, 400))
    actor.advance_frame(0)
    surface = SimpleNamespace(host=host, target=target, avoid=avoid, actor=actor,
                              cursor=cursor, execution=execution, events=events,
                              value=value, initial_value=value(), flows=[])
    try:
        yield surface
    finally:
        for flow in surface.flows:
            flow.close()
        if isValid(actor):
            actor.stop()
        cursor.stop()
        if execution._observation_presentation is not None:
            execution._observation_presentation.close()
        execution.deleteLater()


def start_observation(surface, rectangle=None):
    flow = surface.execution._observe(surface.target, rectangle,
                                      avoid=(surface.avoid,), target_name=surface.target.objectName())
    surface.flows.append(flow)
    wait = next(flow)
    assert isinstance(wait, Wait)
    return flow, wait


def complete_observation(surface):
    flow, wait = start_observation(surface)
    for _ in range(90):
        if wait.predicate():
            break
        surface.actor.advance_frame(1 / 60)
    assert wait.predicate()
    assert surface.actor.observation_state.phase == "observed"
    # The production cursor owns wall-clock travel. This fixture owns pauses,
    # while exercising the same generator boundaries and real actor frames.
    for _ in range(3):
        try:
            assert isinstance(next(flow), Wait)
        except StopIteration as done:
            assert done.value == surface.actor.observation_state.command_id
            return done.value
    pytest.fail("Read-only observation did not finish its bounded gesture")


def test_fields_observe_without_strict_attempt_input_or_placement(observation_surface, monkeypatch):
    surface = observation_surface

    def forbidden(*_args, **_kwargs):
        pytest.fail("Read-only field attempted physical pointing")

    monkeypatch.setattr(surface.actor, "approach_and_point", forbidden)
    monkeypatch.setattr(surface.actor, "point_at", forbidden)
    position = QPointF(surface.actor.robot.pos())
    token = complete_observation(surface)
    assert isinstance(token, ObservationId) and not isinstance(token, int)
    assert not surface.actor.observation_state.contact
    assert not surface.actor.approach_state.point_ready
    assert surface.actor.point_target is None and not surface.actor._point_rendered
    assert surface.actor.robot.pos() == position and not surface.actor.motion.busy
    assert surface.events.events == [] and surface.value() == surface.initial_value
    assert surface.cursor.pointer_mode == "read_only_observation"
    assert surface.cursor.isVisible() and surface.cursor._has_position
    assert surface.cursor._highlight_timer.isActive()
    assert not surface.cursor._held_buttons and not surface.cursor._held_keys
    assert surface.execution.pointing_events == []
    for sample in surface.execution.interaction_events:
        assert sample["kind"] == "read_only_observation"
        assert "finger_error" not in sample and "point_ready" not in sample["command"]
        assert not sample["command"]["contact"]
        assert sample["command"]["command_id"] == sample["expected_command_id"] == {"serial": token.serial}
        assert not sample["motion_busy"]
    assert surface.execution.interaction_events == surface.execution.observation_events


@pytest.mark.parametrize("stage", ["acquiring", "observed"])
@pytest.mark.parametrize("loss", ["stop", "hidden", "destroyed", "reparented", "host-hidden",
                                  "power-off", "superseded"])
def test_observation_terminal_signal_immediately_stops_cursor(observation_surface, stage, loss):
    surface = observation_surface
    if stage == "observed":
        complete_observation(surface)
    else:
        start_observation(surface)
    assert surface.cursor.isVisible() and surface.cursor._highlight_timer.isActive()
    # Do not advance the demo, actor or event loop after the lifecycle action:
    # the signal must synchronously remove the cursor and all frame resolvers.
    if loss == "stop":
        surface.actor.stop()
    elif loss == "hidden":
        surface.target.hide()
    elif loss == "destroyed":
        delete(surface.target)
    elif loss == "reparented":
        surface.target.setParent(surface.avoid)
    elif loss == "host-hidden":
        surface.host.hide()
    elif loss == "power-off":
        surface.actor.set_power(False)
    else:
        surface.actor.command("idle")
    assert surface.actor.observation_state.phase in {"cancelled", "target_unavailable"}
    assert not surface.cursor.isVisible()
    assert surface.cursor.resolve is None and surface.cursor._highlight_resolve is None
    assert not surface.cursor.timer.isActive() and not surface.cursor._highlight_timer.isActive()
    assert not surface.cursor._animation_timer.isActive()
    assert not surface.cursor._visible_frames()
    assert not surface.cursor._held_buttons and not surface.cursor._held_keys
    assert surface.events.events == []
    assert surface.execution.observation_events[-1]["event"] == "terminal"
    assert not surface.execution._pointing_errors


def test_cursor_uses_cached_actor_snapshot_without_extra_region_resolution(observation_surface):
    surface = observation_surface
    calls = []

    def region():
        calls.append(True)
        return QRectF(surface.target.rect())

    start_observation(surface, region)
    count = len(calls)
    for _ in range(10):
        surface.cursor._refresh()
        surface.cursor._refresh_highlight()
    assert len(calls) == count
    surface.actor.advance_frame(.02)
    assert len(calls) == count + 1


def test_failed_observation_clears_presentation_without_a_contact_fallback(observation_surface, monkeypatch):
    surface = observation_surface
    surface.actor.place(QPointF(550, 150))
    surface.actor.advance_frame(0)
    assert surface.actor.robot.sceneBoundingRect().intersects(QRectF(surface.target.geometry()))
    monkeypatch.setattr(surface.actor, "approach_and_point",
                        lambda *_args, **_kwargs: pytest.fail("Contact fallback is forbidden"))
    flow = surface.execution._observe(surface.target, avoid=(surface.avoid,))
    with pytest.raises(RuntimeError, match="protected_overlap"):
        next(flow)
    assert surface.events.events == [] and surface.value() == surface.initial_value
    assert not surface.cursor.isVisible()
    assert surface.execution.pointing_events == []
    assert surface.execution.observation_events[0]["command"]["reason"] == "protected_overlap"


def test_stopped_resource_receipt_includes_observation_inactive(observation_surface):
    surface = observation_surface
    complete_observation(surface)
    assert stopped_resources(surface.actor, surface.cursor, None)["actor"]["observation_active"]
    surface.actor.stop()
    receipt = stopped_resources(surface.actor, surface.cursor, None)
    assert not receipt["actor"]["observation_active"]
    assert not any(receipt["actor"].values()) and not any(receipt["cursor"].values())


def test_direct_actor_destruction_immediately_stops_sibling_cursor(observation_surface):
    surface = observation_surface
    complete_observation(surface)
    presentation = surface.execution._observation_presentation
    assert surface.cursor.isVisible() and presentation.command_id is not None
    delete(surface.actor)
    assert not isValid(surface.actor) and isValid(surface.cursor)
    assert presentation.command_id is None
    assert not surface.cursor.isVisible()
    assert surface.cursor.resolve is None and surface.cursor._highlight_resolve is None
    assert not surface.cursor.timer.isActive() and not surface.cursor._highlight_timer.isActive()
    assert not surface.cursor._animation_timer.isActive() and not surface.cursor._visible_frames()
    assert surface.events.events == []


@pytest.mark.parametrize("replacement", ["observation", "strict"])
def test_stale_observation_receipt_does_not_borrow_replacement_geometry(observation_surface, replacement):
    surface = observation_surface
    token = complete_observation(surface)
    if replacement == "observation":
        command = surface.actor.observe_widget(surface.target, avoid=(surface.avoid,))
        assert command.command_id != token and command.phase == "acquiring"
    else:
        command = surface.actor.approach_and_point(surface.target)
        assert command.accepted
    assert surface.actor.target_snapshot.available
    # The old demo context still names the same widget, so identity alone is
    # insufficient. The receipt must retain its expected typed command token.
    surface.execution._record_observation("interrupted")
    sample = surface.execution.observation_events[-1]
    assert sample["expected_command_id"] == {"serial": token.serial}
    assert not sample["target_available"]
    assert sample["target_scene_rect"] is None and sample["target_point"] is None
    assert "finger_error" not in sample and "point_ready" not in sample["command"]
    assert surface.events.events == [] and surface.value() == surface.initial_value
