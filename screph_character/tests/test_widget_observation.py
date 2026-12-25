"""Noncontact observation has distinct authority and releases all UI bindings."""
from dataclasses import FrozenInstanceError

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QPushButton, QWidget
from shiboken6 import delete

from screph_character.observation import ObservationId
from screph_character.robot_actor import RobotActor


@pytest.fixture
def observation_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    parent = QWidget(window)
    parent.setGeometry(600, 100, 260, 160)
    target = QPushButton("Read-only field", parent)
    target.setGeometry(40, 60, 120, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    actor.place(QPointF(150, 520))
    actor.advance_frame(0)
    yield window, actor, target
    actor.stop()


def observed(actor):
    for _ in range(40):
        actor.advance_frame(.025)
        if actor.observation_state.phase == "observed":
            return actor.observation_state
        assert actor.observation_state.outcome is None, actor.observation_state
    pytest.fail(f"Gaze did not acquire the field: {actor.observation_state}")


def assert_released(actor, outcome):
    assert actor.observation_state.phase == outcome
    assert actor.observation_state.outcome == outcome
    assert not actor.observation.active
    assert actor.observation.target is None
    assert actor.observation._bindings == []
    assert not actor.target_snapshot.available
    assert actor.attention.identity is None
    assert not actor.motion.busy
    assert actor.motion.goal is None
    position = actor.motion.position
    actor.advance_frame(.1)
    assert actor.motion.position == position


def test_observation_is_frozen_noncontact_gaze_without_motion_or_hand_aim(observation_surface, monkeypatch):
    _, actor, target = observation_surface
    position, geometry, parent = actor.motion.position, target.geometry(), target.parentWidget()
    signals, clicks = [], []
    actor.observationChanged.connect(signals.append)
    target.clicked.connect(lambda: clicks.append(True))
    monkeypatch.setattr(actor, "_aim", lambda *args: pytest.fail("Observation aimed a hand"))
    monkeypatch.setattr(actor.motion, "advance", lambda *args: pytest.fail("Observation advanced motion"))
    result = actor.observe_widget(target)
    assert result.phase == "acquiring" and result.outcome is None
    assert isinstance(result.command_id, ObservationId)
    assert result.command_id != result.command_id.serial
    assert result.contact is False and not hasattr(result, "point_ready")
    with pytest.raises(FrozenInstanceError):
        result.contact = True
    state = observed(actor)
    assert state.outcome == "observed" and state.command_id == result.command_id
    assert result.phase == "acquiring"
    assert actor.robot.look != QPointF()
    assert actor.robot.hands == {"l": "relaxed", "r": "relaxed"}
    assert actor.point_target is None and not actor._point_rendered
    assert actor.motion.position == position
    assert target.geometry() == geometry and target.parentWidget() is parent
    assert target.isEnabled() and clicks == []
    assert [state.phase for state in signals] == ["acquiring", "observed"]
    assert actor.cancel_observation(result.command_id)
    assert [state.phase for state in signals] == ["acquiring", "observed", "cancelled"]
    assert_released(actor, "cancelled")


def test_target_region_is_resolved_once_per_frame_and_never_by_paint(observation_surface):
    _, actor, target = observation_surface
    calls = []

    def region():
        calls.append(True)
        return QRectF(10, 3, 90, 25)

    actor.observe_widget(target, region=region)
    count = len(calls)
    actor.advance_frame(.03)
    assert len(calls) == count + 1
    actor.drawForeground(None, actor.sceneRect())
    actor.drawForeground(None, actor.sceneRect())
    assert len(calls) == count + 1
    actor.advance_frame(.03)
    assert len(calls) == count + 2


@pytest.mark.parametrize("which", ["target", "ancestor", "avoid"])
@pytest.mark.parametrize("loss", ["hide", "delete", "reparent"])
def test_source_lifecycle_releases_gaze_synchronously(observation_surface, qtbot, which, loss):
    window, actor, target = observation_surface
    avoid = QWidget(window)
    avoid.setGeometry(20, 20, 80, 40)
    avoid.show()
    actor.observe_widget(target, avoid=(avoid,))
    observed(actor)
    bindings = tuple(actor.observation._bindings)
    signals = []
    actor.observationChanged.connect(signals.append)
    watched = {"target": target, "ancestor": target.parentWidget(), "avoid": avoid}[which]
    if loss == "hide":
        watched.hide()
    elif loss == "delete":
        delete(watched)
    else:
        other = QWidget()
        qtbot.addWidget(other)
        watched.setParent(other)
    assert signals[-1].outcome == "target_unavailable"
    assert all(binding._closed and binding._observers == {} for binding in bindings)
    assert_released(actor, "target_unavailable")


@pytest.mark.parametrize("interrupt,outcome", [
    ("walk", "cancelled"), ("jump", "cancelled"), ("place", "cancelled"),
    ("command", "cancelled"), ("point", "cancelled"), ("facing", "cancelled"),
    ("present", "cancelled"), ("depth", "cancelled"), ("push", "cancelled"),
    ("power", "cancelled"), ("stop", "cancelled"),
    ("hide", "target_unavailable"), ("close", "target_unavailable"),
])
def test_actor_commands_end_observation_before_return(observation_surface, interrupt, outcome):
    window, actor, target = observation_surface
    actor.observe_widget(target)
    observed(actor)
    signals = []
    actor.observationChanged.connect(signals.append)
    if interrupt == "walk":
        actor.walk_to(QPointF(180, 500))
    elif interrupt == "jump":
        actor.jump_to(QPointF(180, 500))
    elif interrupt == "place":
        actor.place(actor.robot.pos())
    elif interrupt == "command":
        actor.wave()
    elif interrupt == "point":
        actor.point_at(target)
    elif interrupt == "facing":
        actor.set_facing("right")
    elif interrupt == "present":
        actor.present_widget(target)
    elif interrupt == "depth":
        actor.approach_viewer()
    elif interrupt == "push":
        actor.push_widget(target)
    elif interrupt == "power":
        actor.set_power(False)
    elif interrupt == "stop":
        actor.stop()
    elif interrupt == "hide":
        window.hide()
    else:
        window.close()
    assert actor.observation_state.outcome == outcome
    assert not actor.observation.active and actor.observation.target is None
    assert signals[-1].outcome == outcome


def test_strict_readiness_is_invalidated_and_observation_tokens_cannot_cancel_approach(observation_surface):
    _, actor, target = observation_surface
    first = actor.approach_and_point(target, speed=180)
    for _ in range(1600):
        actor.advance_frame(.02)
        if actor.approach_state.point_ready:
            break
        assert actor.approach_state.outcome is None
    assert actor.approach_state.point_ready
    gaze = actor.observe_widget(target)
    assert not actor.approach_state.point_ready
    assert actor.approach_state.outcome == "superseded"
    assert gaze.command_id.serial == first.command_id
    assert not actor.cancel_observation(first.command_id)
    actor.place(QPointF(150, 520))
    gaze = actor.observe_widget(target)
    observed(actor)
    strict = actor.approach_and_point(target, speed=180)
    assert strict.accepted and strict.command_id == gaze.command_id.serial
    assert actor.observation_state.outcome == "cancelled"
    assert not actor.cancel_approach(gaze.command_id)
    assert actor.approach_state.command_id == strict.command_id
    assert actor.approach.active


def test_stale_observation_token_does_not_release_replacement(observation_surface):
    _, actor, target = observation_surface
    first = actor.observe_widget(target)
    second = actor.observe_widget(target)
    assert second.command_id.serial == first.command_id.serial + 1
    assert not actor.cancel_observation(first.command_id)
    assert not actor.cancel_observation(second.command_id.serial)
    observed(actor)
    assert actor.cancel_observation(second.command_id)
    assert not actor.cancel_observation(second.command_id)


@pytest.mark.parametrize("command", ["walk", "approach", "cancel", "stop", "power", "hide"])
def test_terminal_signal_cannot_acquire_gaze_during_command_handoff(observation_surface, command):
    window, actor, target = observation_surface
    first = actor.observe_widget(target)
    observed(actor)
    nested = []

    def attempt_new_gaze(state):
        if state.command_id == first.command_id and state.outcome in {"cancelled", "target_unavailable"}:
            nested.append(actor.observe_widget(target))

    actor.observationChanged.connect(attempt_new_gaze)
    if command == "walk":
        actor.walk_to(QPointF(180, 500))
    elif command == "approach":
        result = actor.approach_and_point(target, speed=180)
        assert result.accepted and actor.approach.active
    elif command == "cancel":
        assert actor.cancel_observation(first.command_id)
    elif command == "stop":
        actor.stop()
    elif command == "power":
        actor.set_power(False)
    else:
        window.hide()
    assert len(nested) == 1
    assert nested[0].outcome == "cancelled" and nested[0].reason == "command_transition"
    assert not actor.observation.active and actor.observation.target is None
    assert actor.observation_state.command_id == first.command_id
    if command in {"walk", "approach"}:
        assert actor.motion.busy and not actor.observation.motion_paused
        position = actor.motion.position
        for _ in range(80):
            actor.advance_frame(.02)
            if actor.motion.position != position:
                break
        assert actor.motion.position != position
        assert not actor.observation.active
    if command == "cancel":
        replacement = actor.observe_widget(target)
        assert replacement.command_id.serial > nested[0].command_id.serial
        assert not actor.cancel_observation(nested[0].command_id)
        assert actor.observation.active


def test_acquiring_signal_replacement_returns_original_superseded_receipt(observation_surface):
    _, actor, target = observation_surface
    replacement = QPushButton("Replacement field", target.parentWidget())
    replacement.setGeometry(40, 100, 120, 36)
    replacement.show()
    nested, initial = [], []

    def replace_acquiring(state):
        if state.phase == "acquiring" and not initial:
            initial.append(state)
            nested.append(actor.observe_widget(replacement))

    actor.observationChanged.connect(replace_acquiring)
    receipt = actor.observe_widget(target)
    assert receipt.command_id == initial[0].command_id
    assert receipt.outcome == "cancelled" and receipt.reason == "superseded"
    assert actor.observation_state.command_id == nested[0].command_id
    assert actor.observation.target.widget is replacement
    assert actor.observation.active
    observed(actor)


@pytest.mark.parametrize("during", ["start", "frame"])
@pytest.mark.parametrize("resolver_raises", [False, True])
def test_region_replacement_keeps_new_owner_even_when_old_resolver_raises(
        observation_surface, during, resolver_raises):
    _, actor, target = observation_surface
    replacement = QPushButton("Replacement field", target.parentWidget())
    replacement.setGeometry(40, 100, 120, 36)
    replacement.show()
    replace_now = [during == "start"]
    replacement_calls, states = [], []
    actor.observationChanged.connect(states.append)

    def replacement_region():
        replacement_calls.append(True)
        return QRectF(replacement.rect())

    def original_region():
        if replace_now[0]:
            replace_now[0] = False
            actor.observe_widget(replacement, region=replacement_region)
            if resolver_raises:
                raise RuntimeError("Former resolver failed after replacement")
        return QRectF(target.rect())

    if during == "frame":
        initial = actor.observe_widget(target, region=original_region)
        assert initial.phase == "acquiring"
        replace_now[0] = True
        action = lambda: actor.advance_frame(.02)
    else:
        action = lambda: actor.observe_widget(target, region=original_region)
    if resolver_raises:
        with pytest.raises(RuntimeError, match="Former resolver failed"):
            action()
    else:
        receipt = action()
        if during == "start":
            assert receipt.command_id == states[0].command_id
            assert receipt.outcome == "cancelled" and receipt.reason == "superseded"
            assert receipt.command_id != actor.observation_state.command_id
    assert len(replacement_calls) == 1
    assert actor.observation.active and actor.observation.target.widget is replacement
    assert actor.observation_state.command_id.serial == states[0].command_id.serial + 1
    assert actor.observation_state.outcome is None
    assert actor.target_snapshot.identity == ("widget", id(replacement))
    assert actor.attention.identity == actor.target_snapshot.identity
    assert [state.phase for state in states] == ["acquiring", "cancelled", "acquiring"]
    observed(actor)
    assert actor.observation.target.widget is replacement


def test_region_does_not_shrink_protected_widget_bounds(observation_surface):
    window, actor, target = observation_surface
    target.setParent(window)
    target.setGeometry(180, 510, 300, 36)
    target.show()
    position = actor.motion.position
    state = actor.observe_widget(target, region=lambda: QRectF(220, 0, 70, 30))
    assert state.outcome == "cancelled" and state.reason == "protected_overlap"
    assert actor.motion.position == position
    assert_released(actor, "cancelled")


def test_late_avoid_overlap_cancels_before_any_frame_and_keeps_position(observation_surface):
    window, actor, target = observation_surface
    avoid = QWidget(window)
    avoid.setGeometry(20, 20, 80, 40)
    avoid.show()
    actor.observe_widget(target, avoid=(avoid,))
    observed(actor)
    avoid.move(130, 500)
    assert actor.observation_state.reason == "protected_overlap"
    assert_released(actor, "cancelled")


def test_existing_world_obstacle_rejects_gaze_without_repositioning(observation_surface):
    window, actor, target = observation_surface
    position, anchor = actor.motion.position, actor.robot.pos()
    obstacle = QPushButton("Other solid control", window)
    obstacle.setGeometry(130, 500, 50, 36)
    obstacle.show()
    result = actor.observe_widget(target)
    assert result.outcome == "cancelled" and result.reason == "body_obstacle_overlap"
    assert actor.motion.position == position and actor.robot.pos() == anchor
    assert_released(actor, "cancelled")
    assert actor.robot.pos() == anchor


def test_late_world_obstacle_cancels_gaze_before_idle_contact_recovery(observation_surface):
    window, actor, target = observation_surface
    obstacle = QPushButton("Other solid control", window)
    obstacle.setGeometry(20, 20, 50, 36)
    obstacle.show()
    actor.observe_widget(target)
    observed(actor)
    position, anchor = actor.motion.position, actor.robot.pos()
    signals = []
    actor.observationChanged.connect(signals.append)
    obstacle.move(130, 500)
    actor.advance_frame(.02)
    assert actor.observation_state.reason == "body_obstacle_overlap"
    assert signals[-1].outcome == "cancelled"
    assert actor.motion.position == position and actor.robot.pos() == anchor
    assert_released(actor, "cancelled")
    assert actor.robot.pos() == anchor


@pytest.mark.parametrize("change", ["scene", "viewport"])
def test_insufficient_view_bounds_reject_without_relocation(observation_surface, change):
    _, actor, target = observation_surface
    position, anchor = actor.motion.position, actor.robot.pos()
    if change == "scene":
        actor.setSceneRect(QRectF(0, 0, 180, 700))
    else:
        actor.setTransform(QTransform().scale(2, 2))
    state = actor.observe_widget(target)
    assert state.phase == "cancelled" and state.reason == "view_bounds"
    assert actor.motion.position == position and actor.robot.pos() == anchor
    assert_released(actor, "cancelled")


def test_safe_widget_motion_retargets_gaze_without_moving_character(observation_surface):
    _, actor, target = observation_surface
    actor.observe_widget(target)
    observed(actor)
    position = actor.motion.position
    old_point = QPointF(actor.target_snapshot.point)
    target.move(60, 70)
    actor.advance_frame(.03)
    assert actor.observation.active and actor.observation_state.outcome == "observed"
    assert actor.target_snapshot.point != old_point
    assert actor.motion.position == position


def test_actor_destroy_detaches_observers(observation_surface):
    _, actor, target = observation_surface
    actor.observe_widget(target)
    bindings = tuple(actor.observation._bindings)
    # Fixture teardown owns stop(); exercise native destruction with a separate actor.
    actor.cancel_observation()
    assert all(binding._closed for binding in bindings)
    other = RobotActor(actor.parentWidget())
    other.timer.stop()
    other.show()
    other.place(QPointF(150, 520))
    other.observe_widget(target)
    bindings = tuple(other.observation._bindings)
    delete(other)
    assert all(binding._closed and binding._observers == {} for binding in bindings)
