"""Free pointing pose lowers smoothly without recovering the actor's position."""
import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QLineEdit, QPushButton, QWidget
from shiboken6 import delete

from screph_character.presentation.recovery import ARM_CHANNELS, PoseSample
from screph_character.robot_actor import RobotActor


@pytest.fixture
def transition_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    target = QPushButton("Strict control", window)
    target.setGeometry(650, 130, 120, 36)
    field = QLineEdit("Read-only field", window)
    field.setReadOnly(True)
    field.setGeometry(300, 300, 140, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    actor.place(QPointF(150, 520))
    actor.advance_frame(0)
    yield window, actor, target, field
    actor.stop()


def strict_ready(actor, target):
    assert actor.approach_and_point(target, speed=180).accepted
    for _ in range(1600):
        actor.advance_frame(.02)
        if actor.approach_state.point_ready:
            return
        assert actor.approach_state.outcome is None
    pytest.fail(f"Strict approach did not settle: {actor.approach_state}")


def no_position_recovery(actor, monkeypatch):
    for method in ("_sync_motion", "_fit"):
        monkeypatch.setattr(actor.presentation, method,
                            lambda *args, **kwargs: pytest.fail("Cosmetic transition recovered position"))
    monkeypatch.setattr(actor.motion, "advance",
                        lambda *args: pytest.fail("Observation advanced contact recovery"))


@pytest.mark.parametrize("place_before_observe", [False, True])
def test_visible_strict_pose_is_continuous_and_cosmetic_until_gaze_ready(
        transition_surface, monkeypatch, place_before_observe):
    _, actor, target, field = transition_surface
    strict_ready(actor, target)
    if place_before_observe:
        actor.place(QPointF(actor.robot.pos()))
        assert not actor.approach_state.point_ready
    before = PoseSample.capture(actor)
    position, anchor, scale = actor.motion.position, QPointF(actor.robot.pos()), actor.robot.scale()
    geometry, parent = field.geometry(), field.parentWidget()
    no_position_recovery(actor, monkeypatch)
    state = actor.observe_widget(field)
    assert state.phase == "acquiring" and state.contact is False
    recovery = actor.presentation.recovery
    assert recovery is actor.observation._pose_handoff
    assert recovery.pose_only and recovery.follows_base and not recovery.contact
    assert not actor.presentation.owns_motion
    assert PoseSample.capture(actor).values == pytest.approx(before.values, abs=1e-9)
    assert actor.robot.hands == before.hands
    assert not actor.approach_state.point_ready and actor.point_target is None
    assert not actor._point_rendered
    actor.drawForeground(None, actor.sceneRect())
    actor.advance_frame(0)
    assert PoseSample.capture(actor).values == pytest.approx(before.values, abs=1e-9)
    assert actor.robot.hands == before.hands
    actor.advance_frame(.15)
    middle = PoseSample.capture(actor)
    assert any(abs(middle.values[key]-before.values[key]) > 1 for key in ARM_CHANNELS)
    # Settled strict arms have zero entry velocity: each angle follows the
    # shortest circular arc halfway toward the neutral rig at half duration.
    from screph_character.presentation.recovery import NEUTRAL_ANGLES
    for key in ARM_CHANNELS:
        initial = before.values[key]
        delta = (NEUTRAL_ANGLES[key]-initial+180) % 360-180
        actual_delta = (middle.values[key]-initial+180) % 360-180
        assert actual_delta == pytest.approx(delta*.5, abs=1e-7)
    assert actor.observation_state.phase == "acquiring"
    actor.advance_frame(.15)
    assert recovery.finished and actor.presentation.recovery is None
    assert actor.observation_state.phase == "acquiring"
    assert actor.attention.identity == ("widget", id(field))
    assert actor.target_snapshot.available
    assert actor.robot.hands == {"l": "relaxed", "r": "relaxed"}
    actor.advance_frame(.16)
    assert actor.observation_state.phase == "observed"
    assert actor.robot.look != QPointF()
    assert actor.attention.identity == ("widget", id(field))
    assert actor.motion.position == position
    assert actor.robot.pos() == anchor and actor.robot.scale() == scale
    assert field.geometry() == geometry and field.parentWidget() is parent


@pytest.mark.parametrize("elapsed", [0., .15, .3, .46])
@pytest.mark.parametrize("loss", ["cancel", "stop", "power", "hide", "target"])
def test_pose_handoff_and_gaze_release_synchronously_without_resurrection(
        transition_surface, monkeypatch, elapsed, loss):
    window, actor, target, field = transition_surface
    strict_ready(actor, target)
    no_position_recovery(actor, monkeypatch)
    state = actor.observe_widget(field)
    recovery = actor.presentation.recovery
    actor.advance_frame(elapsed)
    position, anchor = actor.motion.position, QPointF(actor.robot.pos())
    if loss == "cancel":
        actor.cancel_observation(state.command_id)
    elif loss == "stop":
        actor.stop()
    elif loss == "power":
        actor.set_power(False)
    elif loss == "hide":
        window.hide()
    else:
        delete(field)
    assert not actor.observation.active
    assert actor.observation._pose_handoff is None
    assert actor.presentation.recovery is None
    assert actor.point_target is None and not actor._point_rendered
    assert actor.attention.identity is None
    elapsed_at_cancel = recovery.elapsed
    actor.advance_frame(.8)
    assert recovery.elapsed == elapsed_at_cancel
    assert not actor.observation.active and actor.presentation.recovery is None
    assert not actor.target_snapshot.available
    assert actor.motion.position == position and actor.robot.pos() == anchor


def test_full_target_overlap_rejects_pose_handoff_without_fitting(transition_surface, monkeypatch):
    _, actor, target, field = transition_surface
    strict_ready(actor, target)
    position, anchor = actor.motion.position, QPointF(actor.robot.pos())
    no_position_recovery(actor, monkeypatch)
    result = actor.observe_widget(target)
    assert result.outcome == "cancelled" and result.reason == "protected_overlap"
    assert actor.presentation.recovery is None and actor.observation._pose_handoff is None
    assert not actor.approach_state.point_ready
    assert actor.motion.position == position and actor.robot.pos() == anchor


def test_recover_signal_stop_releases_bound_owner_before_return(transition_surface, monkeypatch):
    _, actor, target, field = transition_surface
    strict_ready(actor, target)
    no_position_recovery(actor, monkeypatch)
    signals = []

    def stop_on_recovery(state):
        signals.append(state)
        if state == "recover":
            actor.stop()

    actor.presentationChanged.connect(stop_on_recovery)
    receipt = actor.observe_widget(field)
    assert receipt.phase == "cancelled" and receipt.reason == "stopped"
    assert receipt.command_id == actor.observation_state.command_id
    assert signals == ["recover", "idle"]
    assert not actor.observation.active and actor.observation._pose_handoff is None
    assert actor.presentation.recovery is None
    assert actor.point_target is None and not actor._point_rendered
    assert not actor.approach_state.point_ready
    actor.advance_frame(.8)
    assert not actor.observation.active and actor.presentation.recovery is None
    assert not actor.target_snapshot.available


def test_held_presentation_is_rejected_without_changing_its_visible_owner(transition_surface):
    _, actor, target, field = transition_surface
    assert actor.present_widget(target, hold=3)
    actor.advance_frame(2.2)
    before = PoseSample.capture(actor)
    session, item = actor.presentation.session, actor.presentation.item
    result = actor.observe_widget(field)
    assert result.outcome == "cancelled" and result.reason == "presentation_busy"
    assert actor.presentation.session is session and actor.presentation.item is item
    assert actor.robot.holding and item.isVisible()
    assert PoseSample.capture(actor).values == before.values
    assert actor.robot.hands == before.hands


def test_pose_only_completion_preserves_unrelated_returning_host(transition_surface):
    _, actor, target, field = transition_surface

    class ReturningHost(QWidget):
        def __init__(self):
            super().__init__()
            self.busy = True
            self.resets = self.frames = 0

        def advance(self, seconds):
            self.frames += 1

        def reset(self):
            self.resets += 1

    host = ReturningHost()
    actor.presentation.hosts.add(host)
    actor.observe_widget(field)
    actor.advance_frame(.3)
    assert actor.presentation.recovery is None
    assert host in actor.presentation.hosts and host.resets == 0 and host.frames == 1
    actor.advance_frame(.2)
    assert host.resets == 0 and host.frames == 2
    actor.presentation.hosts.clear()
    delete(host)


def test_actor_destruction_releases_owned_cosmetic_residual(transition_surface):
    window, actor, target, field = transition_surface
    other = RobotActor(window)
    other.timer.stop()
    other.show()
    other.place(QPointF(150, 520))
    other.observe_widget(field)
    observation, presentation = other.observation, other.presentation
    assert presentation.recovery is observation._pose_handoff
    delete(other)
    assert not observation.active and observation._pose_handoff is None
    assert presentation.recovery is None
