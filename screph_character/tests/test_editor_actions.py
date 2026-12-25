"""Finite manual gestures share the rig and cannot move the editor anchor."""
import pytest
from PySide6.QtCore import QPoint, QPointF
from PySide6.QtWidgets import QLineEdit, QWidget
from shiboken6 import isValid

from screph_character.activity_following import ActivityFollower
from screph_character.presentation.recovery import PoseSample
from screph_character.robot_actor import RobotActor


@pytest.fixture
def action_actor(qtbot):
    host = QWidget()
    host.resize(900, 700)
    qtbot.addWidget(host)
    source = QLineEdit("Work", host)
    source.setGeometry(650, 120, 160, 36)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(200, 450))
    yield host, actor, source
    if isValid(actor):
        actor.stop()


@pytest.mark.parametrize("name", ["wave", "celebrate", "thumbs_up", "peace"])
def test_finite_editor_action_preserves_anchor_and_blocks_activity(action_actor, name):
    host, actor, source = action_actor
    position, scale = QPointF(actor.robot.pos()), actor.robot.scale()
    follower = ActivityFollower(lambda: actor, lambda: 20.)
    follower.begin(source)
    assert actor.play_editor_action(name, seconds=.4)
    assert actor.editor_action_busy and actor.busy and actor.editor_position_owned
    actor.advance_frame(.15)
    assert actor.robot.x() == position.x() and actor.robot.scale() == scale
    # A celebratory hop is a visual displacement; the durable editor anchor
    # and motion controller must not travel to a different work point.
    assert abs(actor.robot.y()-position.y()) < 12
    assert actor.presentation.external is actor.editor_action
    assert (name in actor.robot.hands.values()) if name != "celebrate" else actor.robot.hands == {"l": "open", "r": "peace"}
    follower.advance()
    assert not actor.relocation.active and not follower.records
    actor.advance_frame(.25)
    assert not actor.editor_action_busy and not actor.presentation.busy
    assert not actor.editor_position_owned
    assert actor.robot.pos() == position and actor.robot.scale() == scale
    assert actor.robot.hands == {"l": "relaxed", "r": "relaxed"}
    follower.reset()


@pytest.mark.parametrize("terminal", ["cancel", "power", "hide", "stop"])
def test_editor_action_teardown_releases_owner_without_late_pose(action_actor, terminal):
    host, actor, source = action_actor
    assert actor.replay_presenter_path([(.3, .5)], seconds=.1)
    actor.advance_frame(.1)
    assert actor.editor_position_owned
    position = QPointF(actor.robot.pos())
    assert actor.play_editor_action("wave", seconds=2.)
    actor.advance_frame(.2)
    if terminal == "cancel":
        assert actor.cancel_editor_action()
        assert not actor.cancel_editor_action()
        # Logical ownership is released immediately; the same clock retires
        # the visible hand pose without snapping on an ordinary cancellation.
        assert actor.presentation.recovery is not None
        actor.advance_frame(.31)
    elif terminal == "power":
        actor.set_power(False)
    elif terminal == "hide":
        host.hide()
    else:
        actor.stop()
    assert not actor.editor_action_busy and actor.presentation.external is None
    assert actor.editor_position_owned
    assert actor.robot.pos() == position
    assert actor.robot.hands == {"l": "relaxed", "r": "relaxed"}


def test_editor_action_replacement_and_public_rig_hit_test(action_actor):
    host, actor, source = action_actor
    point = actor.viewport().mapToGlobal(actor.mapFromScene(actor.robot.pos()))
    assert actor.presenter_contains(point)
    assert not actor.presenter_contains(host.mapToGlobal(QPoint(800, 650)))
    assert actor.play_editor_action("wave")
    assert actor.play_editor_action("peace", seconds=.2)
    actor.advance_frame(.1)
    assert "peace" in actor.robot.hands.values()
    actor.gesture("thumbs_up", seconds=.2)
    assert not actor.editor_action_busy and actor.presentation.external is None
    with pytest.raises(ValueError):
        actor.play_editor_action("arbitrary")
    with pytest.raises(ValueError):
        actor.play_editor_action("wave", seconds=float("nan"))
    host.hide()
    assert not actor.presenter_contains(point)


def test_manual_gesture_progresses_with_paused_scenario_clock(qtbot, monkeypatch):
    from types import SimpleNamespace
    import screph_character.demos.companion as companion_module
    from screph_character.tests.test_demonstration_integration import WaitingDemo

    wall = [0.]
    monkeypatch.setattr(companion_module, "monotonic", lambda: wall[0])
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    execution = WaitingDemo(host, parameters={})
    companion = companion_module.attach_character(execution)
    companion.timer.stop()
    execution.start()
    for _ in range(30):
        wall[0] += .1
        companion._tick()
    actor = companion.director.actor
    execution.clock.pause()
    execution.demo_editor = SimpleNamespace(replay_paused=False, waiting_for_character=False)
    elapsed, position = companion._elapsed, QPointF(actor.robot.pos())
    assert actor.play_editor_action("celebrate", seconds=.25)
    wall[0] += .1
    companion._tick()
    assert actor.editor_action_busy and actor.robot.hands == {"l": "open", "r": "peace"}
    frozen_position = QPointF(actor.robot.pos())
    # The same finite owner now represents a saved replay. Pausing the replay
    # freezes both its rig and character clock, even while wall time advances.
    execution.demo_editor.replay_paused = True
    frozen_time, frozen_pose, frozen_power = actor.robot.time, PoseSample.capture(actor), actor.power.frame
    for _ in range(10):
        wall[0] += .5
        companion._tick()
    assert actor.editor_action_busy
    assert actor.robot.time == frozen_time and actor.power.frame == frozen_power
    pose = PoseSample.capture(actor)
    assert pose.values == frozen_pose.values and pose.hands == frozen_pose.hands
    assert actor.robot.pos() == frozen_position and companion._elapsed == elapsed
    # Resume consumes only this tick, never the five-second paused interval.
    execution.demo_editor.replay_paused = False
    wall[0] += .1
    companion._tick()
    assert actor.editor_action_busy
    wall[0] += .1
    companion._tick()
    assert not actor.editor_action_busy
    assert companion._elapsed == elapsed and actor.robot.pos() == position
    assert not companion._closed
    execution._finish()


def test_paused_editor_wait_completes_character_power_on_without_advancing_scenario(qtbot, monkeypatch):
    from types import SimpleNamespace
    import screph_character.demos.companion as companion_module
    from screph_character.tests.test_demonstration_integration import WaitingDemo

    wall = [0.]
    monkeypatch.setattr(companion_module, "monotonic", lambda: wall[0])
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    host.show()
    qtbot.waitExposed(host)
    execution = WaitingDemo(host, parameters={})
    companion = companion_module.attach_character(execution)
    companion.timer.stop()
    execution.clock.pause()
    execution.start()
    actor = companion.director.actor
    assert actor.power.busy
    frozen = actor.power.frame
    wall[0] += .1
    companion._tick()
    assert actor.power.frame == frozen
    execution.demo_editor = SimpleNamespace(waiting_for_character=True, replay_paused=True)
    wall[0] += .1
    companion._tick()
    assert actor.power.frame == frozen
    execution.demo_editor.replay_paused = False
    for _ in range(20):
        wall[0] += .1
        companion._tick()
        if actor.power.powered and not actor.power.busy:
            break
    assert actor.power.powered and not actor.power.busy
    assert companion._elapsed == 0. and execution.clock.paused
    assert not companion.activity.records and companion.evidence["greetings"] == 0
    execution.demo_editor.waiting_for_character = False
    assert actor.play_editor_action("wave", seconds=.2)
    for _ in range(2):
        wall[0] += .1
        companion._tick()
    assert not actor.editor_action_busy and companion._elapsed == 0.
    execution._finish()
