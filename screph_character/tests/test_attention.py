"""One target observation drives gaze, finite pointing preparation and paint."""

import math

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtWidgets import QLineEdit, QWidget
from shiboken6 import delete

from screph_character.attention import MAX_HEAD_PITCH
from screph_character.robot_actor import RobotActor


@pytest.fixture
def attention_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    source = QLineEdit("live target", window)
    source.setGeometry(650, 130, 160, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    actor.place(QPointF(350, 500))
    actor.advance_frame(0)
    yield window, actor, source
    actor.stop()


def advance(actor, seconds, dt=1/60):
    remaining = seconds
    while remaining > 1e-10:
        step = min(dt, remaining)
        actor.advance_frame(step)
        remaining -= step


def reachable(actor, direction):
    return actor.robot.mapToScene(QPointF(direction*95, -40))


def arm_angles(actor):
    return [actor.robot.angles[key] for key in ("la", "lf", "ra", "rf")]


def gaze(actor):
    robot = actor.robot
    return [robot.look.x(), robot.look.y(), robot.head_yaw, robot.face_tilt]


def distance(a, b):
    delta = a-b
    return math.hypot(delta.x(), delta.y())


def assert_unbound(actor):
    assert actor.point_target is None
    assert not actor.target_snapshot.available
    assert actor.target_snapshot.point is None
    assert actor.attention.identity is None


def assert_exact_point(actor, point, side):
    assert actor.robot.body_yaw == 0
    assert actor.robot.hands[side] == "point"
    assert distance(actor.robot.finger_tip(side), point) < .05


def assert_held_contacts(actor):
    robot = actor.robot
    item = actor.presentation.item
    assert actor.presentation.state == "hold"
    assert item is not None and item.isVisible() and robot.holding
    assert robot.body_yaw == 0
    assert robot.hands == {"l": "grip", "r": "grip"}
    for side, x in (("l", item.rect.left()-6), ("r", item.rect.right()+6)):
        wrist = robot.mapToScene(robot.wrist(side))
        contact = robot.mapToScene(QPointF(x, item.rect.center().y()))
        assert distance(wrist, contact) < .05


@pytest.mark.parametrize("direction,side", [(-1, "l"), (1, "r")])
def test_eyes_lead_head_and_hand_then_pointing_settles_exactly(attention_surface, direction, side):
    _, actor, _ = attention_surface
    target = reachable(actor, direction)
    initial_arms = arm_angles(actor)
    actor.point_at(lambda: target)
    actor.advance_frame(.04)
    assert actor.robot.look.x()*direction > 0
    assert actor.robot.head_yaw == pytest.approx(0, abs=1e-9)
    assert arm_angles(actor) == pytest.approx(initial_arms)
    assert actor.robot.hands[side] == "relaxed"

    actor.advance_frame(.12)
    assert actor.robot.head_yaw*direction > 0
    assert arm_angles(actor) == pytest.approx(initial_arms)
    actor.advance_frame(.10)
    assert arm_angles(actor) != pytest.approx(initial_arms)
    assert actor.robot.hands[side] != "point"
    advance(actor, .35)
    assert_exact_point(actor, target, side)


@pytest.mark.parametrize("dx,dy", [(0, -300), (0, 300), (-250, -300),
                                  (250, -300), (-250, 300), (250, 300)])
def test_gaze_orients_the_whole_head_vertically_and_diagonally(attention_surface, dx, dy):
    _, actor, _ = attention_surface
    target = actor.robot.mapToScene(QPointF(dx, -85+dy))
    before = arm_angles(actor)
    actor.look_at(lambda: target)
    assert arm_angles(actor) == pytest.approx(before)
    actor.advance_frame(.04)
    assert actor.robot.look.y()*dy > 0
    assert actor.robot.head_pitch == 0
    advance(actor, 1.)
    robot = actor.robot
    assert robot.head_pitch*dy > 0
    assert 18 < abs(robot.head_pitch) <= MAX_HEAD_PITCH
    if dx:
        assert robot.head_yaw*dx > 0
    else:
        assert abs(robot.head_yaw) < 1e-9
    projection = robot.head_projection()
    neck = projection.point(0, -35)
    front = projection.point(0, -35, 13)-neck
    assert front.y()*dy > 0
    assert front.x()*dx >= 0
    # The front plane tilts in depth; it is not an eye-only shift or a flat roll.
    matrix = projection.plane(13)
    assert matrix.m22() < .96
    if dx:
        assert abs(matrix.m21()) > .1
    assert actor.point_target is None


def test_vertical_gaze_angle_varies_continuously_with_target(attention_surface):
    _, actor, _ = attention_surface
    target = [actor.robot.mapToScene(QPointF(150, -85))]
    actor.look_at(lambda: target[0])
    advance(actor, 1.)
    pitches = []
    for dy in (0, 60, 120, 180, 240, 300):
        target[0] = actor.robot.mapToScene(QPointF(150, -85+dy))
        previous = actor.robot.head_pitch
        actor.advance_frame(.001)
        assert abs(actor.robot.head_pitch-previous) < .05
        advance(actor, 1.)
        pitches.append(actor.robot.head_pitch)
    assert pitches[0] == pytest.approx(0, abs=1e-6)
    assert all(a < b for a, b in zip(pitches, pitches[1:]))
    assert all(b-a < 8 for a, b in zip(pitches, pitches[1:]))


class ForegroundRecorder:
    def __init__(self):
        self.targets = []

    def setPen(self, pen):
        pass

    def setBrush(self, brush):
        pass

    def drawLine(self, start, end):
        self.targets.append(QPointF(end))

    def drawEllipse(self, center, rx, ry):
        self.targets.append(QPointF(center))


def test_fresh_actor_first_command_preserves_hand_lead(qtbot):
    window = QWidget()
    window.resize(800, 600)
    qtbot.addWidget(window)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    actor.place(QPointF(350, 350))
    before = arm_angles(actor)
    point = reachable(actor, -1)
    actor.point_at(lambda: point)
    actor.advance_frame(.04)
    assert actor.robot.look.x() < 0
    assert arm_angles(actor) == pytest.approx(before)
    assert actor.robot.hands['l'] == 'relaxed'
    advance(actor, .5)
    assert_exact_point(actor, point, 'l')
    actor.stop()


def test_resolver_runs_once_per_frame_and_paint_uses_that_same_observation(attention_surface):
    _, actor, _ = attention_surface
    observations = []

    def resolve():
        point = reachable(actor, 1)+QPointF(len(observations), 0)
        observations.append(QPointF(point))
        return point

    actor.point_at(resolve)
    assert observations == []
    actor.advance_frame(.05)
    assert len(observations) == 1
    assert actor.target_snapshot.point == observations[0]
    assert actor.target_snapshot.identity is resolve
    painter = ForegroundRecorder()
    actor.drawForeground(painter, actor.sceneRect())
    actor.drawForeground(painter, actor.sceneRect())
    assert len(observations) == 1
    assert painter.targets and all(point == observations[0] for point in painter.targets)
    actor.advance_frame(.05)
    assert len(observations) == 2
    assert actor.target_snapshot.point == observations[-1]


def test_repeating_same_callable_keeps_the_original_preparation(attention_surface):
    _, actor, _ = attention_surface
    target = reachable(actor, -1)
    resolve = lambda: target
    actor.point_at(resolve)
    actor.advance_frame(.18)
    age = actor.attention.age
    before = gaze(actor)
    actor.point_at(resolve)
    assert actor.attention.age == pytest.approx(age)
    assert gaze(actor) == pytest.approx(before)
    advance(actor, .35)
    assert_exact_point(actor, target, "l")


def test_explicit_identity_keeps_preparation_when_resolver_is_refreshed(attention_surface):
    _, actor, _ = attention_surface
    identity = object()
    target = reachable(actor, 1)
    actor.point_at(lambda: target, identity=identity)
    actor.advance_frame(.18)
    age = actor.attention.age
    actor.point_at(lambda: target, identity=identity)
    actor.advance_frame(.05)
    assert actor.target_snapshot.identity is identity
    assert actor.attention.age == pytest.approx(age+.05)
    advance(actor, .35)
    assert_exact_point(actor, target, "r")


def test_small_target_motion_preserves_preparation_and_tracks_exact_settled_ik(attention_surface):
    _, actor, _ = attention_surface
    target = [reachable(actor, 1)]
    actor.point_at(lambda: target[0])
    advance(actor, .6)
    age = actor.attention.age
    for _ in range(5):
        target[0] += QPointF(-.2, -.15)
        actor.advance_frame(.02)
        assert actor.attention.age > age
        assert actor.target_snapshot.point == target[0]
        assert_exact_point(actor, target[0], "r")
        age = actor.attention.age


@pytest.mark.parametrize("replacement", ["identity", "jump"])
def test_target_reacquisition_starts_from_displayed_pose_without_snapping(attention_surface, replacement):
    _, actor, _ = attention_surface
    target = [reachable(actor, -1)]
    resolve = lambda: target[0]
    actor.point_at(resolve)
    advance(actor, .7)
    previous_arms, previous_gaze = arm_angles(actor), gaze(actor)
    if replacement == "identity":
        new_target = reachable(actor, 1)
        actor.point_at(lambda: new_target)
        assert arm_angles(actor) == pytest.approx(previous_arms)
        assert gaze(actor) == pytest.approx(previous_gaze)
    else:
        target[0] += QPointF(180, 0)
    actor.advance_frame(.001)
    assert actor.attention.age < .01
    assert arm_angles(actor) == pytest.approx(previous_arms, abs=1)
    assert gaze(actor) == pytest.approx(previous_gaze, abs=.15)
    advance(actor, .7)
    assert all(math.isfinite(value) for value in arm_angles(actor)+gaze(actor))
    if replacement == "identity":
        assert_exact_point(actor, new_target, "r")


def test_callable_none_releases_target_and_does_not_resolve_from_paint(attention_surface):
    _, actor, _ = attention_surface
    calls = []
    target = [reachable(actor, 1)]

    def resolve():
        calls.append(True)
        return target[0]

    actor.point_at(resolve)
    advance(actor, .6)
    target[0] = None
    actor.advance_frame(.02)
    assert_unbound(actor)
    count = len(calls)
    painter = ForegroundRecorder()
    actor.drawForeground(painter, actor.sceneRect())
    actor.advance_frame(.2)
    assert len(calls) == count and painter.targets == []
    assert actor.mode != "point"
    assert all(math.isfinite(value) for value in arm_angles(actor)+gaze(actor))


def test_jump_across_small_character_reacquires_even_below_hundred_scene_pixels(attention_surface):
    _, actor, _ = attention_surface
    target = [reachable(actor, -1)]
    actor.point_at(lambda: target[0])
    advance(actor, .7)
    before = arm_angles(actor)
    old_point = target[0]
    target[0] = reachable(actor, 1)
    assert 30 < distance(old_point, target[0]) < 100
    actor.advance_frame(0)
    assert actor.attention.age == 0
    assert arm_angles(actor) == pytest.approx(before)
    advance(actor, .6)
    assert_exact_point(actor, target[0], "r")


@pytest.mark.parametrize("coordinate", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_callable_target_is_rejected_without_poisoning_pose(attention_surface, coordinate):
    _, actor, _ = attention_surface
    actor.point_at(lambda: QPointF(coordinate, 40))
    with pytest.raises(ValueError):
        actor.advance_frame(.02)
    assert_unbound(actor)
    assert all(math.isfinite(value) for value in arm_angles(actor)+gaze(actor))
    painter = ForegroundRecorder()
    actor.drawForeground(painter, actor.sceneRect())
    assert painter.targets == []


def test_resolver_exception_releases_binding_before_propagating(attention_surface):
    _, actor, _ = attention_surface

    def resolve():
        raise RuntimeError("caller failed")

    actor.point_at(resolve)
    with pytest.raises(RuntimeError, match="caller failed"):
        actor.advance_frame(.02)
    assert_unbound(actor)


def test_widget_anchor_receives_a_copy_of_current_scene_bounds(attention_surface):
    _, actor, source = attention_surface
    anchors = []

    def anchor(rect):
        assert isinstance(rect, QRectF)
        anchors.append(QRectF(rect))
        point = rect.topRight()
        rect.setLeft(rect.left()-500)
        return point

    actor.point_at(source, anchor=anchor)
    assert anchors == []
    actor.advance_frame(.1)
    assert len(anchors) == 1
    assert actor.target_snapshot.rect == anchors[0]
    assert actor.target_snapshot.point == anchors[0].topRight()
    age = actor.attention.age
    source.move(source.x()+3, source.y()+2)
    actor.advance_frame(.05)
    assert len(anchors) == 2
    assert anchors[1].topLeft() == anchors[0].topLeft()+QPointF(3, 2)
    assert actor.target_snapshot.rect == anchors[1]
    assert actor.attention.age > age


@pytest.mark.parametrize("loss", ["deleted", "hidden", "reparented", "host-hidden"])
def test_widget_lifecycle_clears_observed_target_immediately(attention_surface, loss, qtbot):
    window, actor, source = attention_surface
    actor.point_at(source)
    actor.advance_frame(.1)
    assert actor.target_snapshot.available
    if loss == "deleted":
        delete(source)
    elif loss == "hidden":
        source.hide()
    elif loss == "reparented":
        other = QWidget()
        qtbot.addWidget(other)
        source.setParent(other)
    else:
        window.hide()
    assert_unbound(actor)
    actor.advance_frame(.05)
    assert_unbound(actor)
    if loss == "hidden":
        source.show()
        actor.advance_frame(.05)
        assert_unbound(actor)


@pytest.mark.parametrize("interrupt", ["stop", "hide", "power"])
def test_actor_lifecycle_releases_callable_without_an_extra_resolve(attention_surface, interrupt):
    _, actor, _ = attention_surface
    calls = []

    def resolve():
        calls.append(True)
        return reachable(actor, 1)

    actor.point_at(resolve)
    actor.advance_frame(.1)
    count = len(calls)
    if interrupt == "stop":
        actor.stop()
    elif interrupt == "hide":
        actor.hide()
    else:
        actor.set_power(False)
    assert_unbound(actor)
    assert len(calls) == count


def test_held_item_gaze_glances_at_viewer_while_contacts_stay_exact(attention_surface):
    _, actor, source = attention_surface
    assert actor.present_widget(source, hold=1.5, scale=2.5)
    advance(actor, 2.15)
    assert_held_contacts(actor)
    early = QPointF(actor.robot.look)
    advance(actor, .50)
    assert_held_contacts(actor)
    viewer = QPointF(actor.robot.look)
    advance(actor, .55)
    assert_held_contacts(actor)
    resumed = QPointF(actor.robot.look)
    assert distance(early, QPointF()) > .05
    assert distance(viewer, QPointF()) < distance(early, QPointF())*.5
    assert distance(resumed, QPointF()) > distance(viewer, QPointF())+.05


@pytest.mark.parametrize("loss", ["deleted", "hidden", "reparented"])
def test_target_loss_during_entry_releases_from_visible_gaze(attention_surface, qtbot, loss):
    _, actor, source = attention_surface
    assert actor.present_widget(source)
    advance(actor, .15)
    before = gaze(actor)
    if loss == "deleted":
        delete(source)
    elif loss == "hidden":
        source.hide()
    else:
        other = QWidget()
        qtbot.addWidget(other)
        source.setParent(other)
    assert actor.presentation.state == "idle"
    assert not actor.target_snapshot.available
    assert gaze(actor) == pytest.approx(before, abs=1e-9)
    actor.advance_frame(.001)
    assert gaze(actor) == pytest.approx(before, abs=.04)


@pytest.mark.parametrize("when", [1.5, 2.2, 3.7])
def test_presentation_cancel_preserves_gaze_and_recovers_continuously(attention_surface, when):
    _, actor, source = attention_surface
    assert actor.present_widget(source, hold=1.5, scale=2.5)
    advance(actor, when)
    before = gaze(actor)
    actor.cancel_presentation()
    assert actor.presentation.state == "recover"
    assert gaze(actor) == pytest.approx(before, abs=1e-9)
    actor.advance_frame(.001)
    assert gaze(actor) == pytest.approx(before, abs=.15)
    advance(actor, .7)
    assert actor.presentation.state == "idle"
    assert all(math.isfinite(value) for value in gaze(actor))
    assert distance(actor.robot.look, QPointF()) < .01
