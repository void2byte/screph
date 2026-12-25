"""Interruptions preserve the displayed pose and release their finite ownership."""

import math

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QLineEdit, QWidget
from shiboken6 import delete

from screph_character.robot_actor import RobotActor


PHASES = [("approach", .35), ("forward", 1.5), ("hold", 2.2), ("back", 3.7)]
FRAME_STEPS = [1/30, 1/60, .1, .25]


@pytest.fixture
def recovery_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    source = QLineEdit("live source", window)
    source.setGeometry(320, 130, 160, 36)
    actor = RobotActor(window)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    actor.place(QPointF(150, 500))
    actor.advance_frame(0)
    yield window, actor, source
    actor.stop()


def advance(actor, seconds, dt=1/60):
    remaining = seconds
    while remaining > 1e-10:
        step = min(dt, remaining)
        actor.advance_frame(step)
        remaining -= step


def displayed(actor):
    robot = actor.robot
    transform = robot.transform()
    values = [robot.x(), robot.y(), robot.scale(), robot.body_yaw, robot.head_yaw,
              robot.face_tilt, robot.thrust, robot.jet_vector.x(), robot.jet_vector.y(),
              transform.m11(), transform.m12(), transform.m21(), transform.m22(),
              transform.dx(), transform.dy()]
    values.extend(robot.angles.get(key, 0) for key in ("la", "lf", "ra", "rf", "ll", "lk", "rl", "rk"))
    return values


def effective_palms(actor):
    """The actual palm rotation drawn at each wrist, including contact overrides."""
    robot = actor.robot
    result = {}
    for side in ("l", "r"):
        _, elbow, wrist = robot._arm_points(side)
        forearm = wrist-elbow
        natural = math.degrees(math.atan2(forearm.y(), forearm.x()))
        result[side] = robot.hand_angles.get(side, natural)
    return result


def assert_palms_close(previous, current, *, tolerance):
    for side in ("l", "r"):
        circular_delta = (current[side]-previous[side]+180)%360-180
        assert abs(circular_delta) < tolerance, (side, previous[side], current[side])


def assert_detached(item):
    assert item.scene() is None
    assert item.parentItem() is None
    assert not item.isVisible()


def assert_released(actor):
    controller = actor.presentation
    assert controller.state == "idle" and not controller.busy
    assert controller.session is None and controller.recovery is None
    assert controller.item is None and not controller.hands.isVisible()
    assert not controller.hosts
    assert not actor.robot.holding and actor.robot.hand_angles == {}
    assert actor.robot.scale() == pytest.approx(actor.character_scale)
    assert controller.zoom == pytest.approx(1)


def assert_finite_and_in_scene(actor):
    assert all(math.isfinite(value) for value in displayed(actor))
    assert actor.character_scale <= actor.robot.scale() <= actor.character_scale*4
    assert 0 <= actor.robot.thrust <= 1
    bounds = actor.robot.sceneBoundingRect()
    scene = actor.sceneRect().adjusted(-1e-6, -1e-6, 1e-6, 1e-6)
    assert scene.contains(bounds), (scene, bounds)


@pytest.mark.parametrize("phase,when", PHASES)
@pytest.mark.parametrize("dt", FRAME_STEPS)
def test_cancel_has_no_pose_jump_and_finishes_for_sparse_frames(recovery_surface, phase, when, dt):
    window, actor, source = recovery_surface
    plane_position = actor.motion.position
    assert actor.present_widget(source, hold=1.5, scale=2.5)
    advance(actor, when)
    assert actor.presentation.state == phase
    item = actor.presentation.item
    before = displayed(actor)
    was_visible = item.isVisible()
    actor.cancel_presentation()
    assert actor.presentation.state == "recover" and actor.busy
    assert displayed(actor) == pytest.approx(before, abs=1e-9)
    assert item.isVisible() == was_visible
    assert actor.motion.position == plane_position

    previous = QPointF(actor.robot.pos())
    elapsed = 0
    release_observed = False
    while actor.presentation.busy and elapsed < .85:
        actor.advance_frame(dt)
        elapsed += dt
        assert_finite_and_in_scene(actor)
        movement = actor.robot.pos()-previous
        assert math.hypot(movement.x(), movement.y()) <= 1800*dt+1
        previous = QPointF(actor.robot.pos())
        if elapsed >= .1-1e-9:
            assert actor.presentation.item is None
            assert not actor.robot.holding
            release_observed = True
    assert release_observed
    assert elapsed <= .6+dt+1e-9
    assert_released(actor)
    assert_detached(item)
    assert actor.motion.position == plane_position
    home = QPointF(plane_position.x, plane_position.y-actor.FOOT_Y*actor.character_scale)
    assert actor.robot.pos() == home
    assert source.text() == "live source" and source.geometry().getRect() == (320, 130, 160, 36)
    actor.advance_frame(.5)
    assert_released(actor)


def test_recover_keeps_both_wrists_on_the_carried_item_until_release(recovery_surface):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    item = actor.presentation.item
    actor.cancel_presentation()
    for _ in range(3):
        actor.advance_frame(.025)
        assert item.isVisible() and actor.robot.holding
        assert actor.presentation.hands.isVisible()
        assert actor.robot.body_yaw == pytest.approx(0)
        rect = item.rect
        for side, x in (("l", rect.left()-6), ("r", rect.right()+6)):
            wrist = actor.robot.mapToScene(actor.robot.wrist(side))
            contact = actor.robot.mapToScene(QPointF(x, rect.center().y()))
            delta = wrist-contact
            assert math.hypot(delta.x(), delta.y()) < .05
    actor.advance_frame(.026)  # Cross the release marker without landing on it.
    assert actor.presentation.item is None and not actor.robot.holding
    assert_detached(item)
    actor.advance_frame(.6)
    assert_released(actor)


def test_both_palms_keep_contact_orientation_then_relax_without_a_release_jump(recovery_surface):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    contact_palms = effective_palms(actor)
    actor.cancel_presentation()
    assert_palms_close(contact_palms, effective_palms(actor), tolerance=1e-8)
    actor.advance_frame(.0999)
    assert actor.robot.holding and actor.presentation.item is not None
    before_release = effective_palms(actor)
    assert_palms_close(contact_palms, before_release, tolerance=1e-8)
    actor.advance_frame(.0002)
    assert not actor.robot.holding and actor.presentation.item is None
    assert_palms_close(before_release, effective_palms(actor), tolerance=1)
    actor.advance_frame(.6)
    assert_released(actor)
    assert actor.robot.hand_angles == {}


@pytest.mark.parametrize("replacement", ["depth", "wave"])
def test_replacement_preserves_effective_palms_and_releases_overrides(recovery_surface, replacement):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    previous = effective_palms(actor)
    if replacement == "depth":
        assert actor.approach_viewer(hold=.1)
    else:
        actor.wave(seconds=1.5)
    assert not actor.robot.holding
    assert_palms_close(previous, effective_palms(actor), tolerance=1e-8)
    actor.advance_frame(.001)
    assert_palms_close(previous, effective_palms(actor), tolerance=1)
    advance(actor, .8)
    assert actor.robot.hand_angles == {}
    if replacement == "wave":
        assert_released(actor)
        assert actor.mode == "wave" and "wave" in actor.robot.hands.values()
        palms = effective_palms(actor)
        actor.advance_frame(.07)
        assert effective_palms(actor) != palms
    else:
        advance(actor, 5)
        assert_released(actor)


@pytest.mark.parametrize("when", [1.5, 3.7])
def test_free_flight_velocity_survives_cancel_boundary(recovery_surface, when):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    epsilon = .0001
    advance(actor, when-epsilon)
    previous = (actor.robot.x(), actor.robot.y(), actor.robot.scale())
    actor.advance_frame(epsilon)
    current = (actor.robot.x(), actor.robot.y(), actor.robot.scale())
    actor.cancel_presentation()
    actor.advance_frame(epsilon)
    following = (actor.robot.x(), actor.robot.y(), actor.robot.scale())
    before_velocity = [(b-a)/epsilon for a, b in zip(previous, current)]
    after_velocity = [(b-a)/epsilon for a, b in zip(current, following)]
    assert before_velocity[:2] == pytest.approx(after_velocity[:2], abs=3)
    assert before_velocity[2] == pytest.approx(after_velocity[2], abs=.02)


def test_repeated_cancel_does_not_extend_the_original_deadline(recovery_surface):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    actor.cancel_presentation()
    transition = actor.presentation.recovery
    elapsed = 0
    while actor.presentation.busy and elapsed < .7:
        actor.advance_frame(.025)
        elapsed += .025
        if actor.presentation.busy:
            before = displayed(actor)
            actor.cancel_presentation()
            assert actor.presentation.recovery is transition
            assert displayed(actor) == pytest.approx(before)
    assert elapsed <= .625
    assert_released(actor)
    assert actor.presentation.last_reason == "cancelled"


@pytest.mark.parametrize("recovering", [False, True])
def test_replacement_starts_from_the_visible_pose_and_disconnects_old_source(recovery_surface, recovering):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    old_item = actor.presentation.item
    if recovering:
        actor.cancel_presentation()
        actor.advance_frame(.05)
    previous = displayed(actor)
    plane_position = actor.motion.position
    replacement = QLineEdit("replacement", window)
    replacement.setGeometry(660, 240, 150, 35)
    replacement.show()
    assert actor.present_widget(replacement, hold=.1)
    assert displayed(actor) == pytest.approx(previous, abs=1e-9)
    assert_detached(old_item)
    assert actor.presentation.item is not old_item
    delete(source)
    actor.advance_frame(.001)
    assert actor.presentation.busy and actor.presentation.state == "approach"
    assert math.hypot(actor.robot.x()-previous[0], actor.robot.y()-previous[1]) < 2
    advance(actor, 5)
    assert_released(actor)
    assert actor.motion.position == plane_position


@pytest.mark.parametrize("recovering", [False, True])
def test_failed_replacement_keeps_existing_visual_owner(recovery_surface, recovering):
    window, actor, source = recovery_surface
    assert actor.present_widget(source)
    advance(actor, 2.2)
    if recovering:
        actor.cancel_presentation()
        actor.advance_frame(.05)
    session, recovery, item = actor.presentation.session, actor.presentation.recovery, actor.presentation.item
    before = displayed(actor)
    invalid = QLineEdit("hidden", window)
    assert not actor.present_widget(invalid)
    assert actor.presentation.session is session and actor.presentation.recovery is recovery
    assert actor.presentation.item is item
    assert displayed(actor) == before


@pytest.mark.parametrize("when", [1.5, 2.2])
def test_depth_replacement_keeps_current_depth_until_viewer_and_returns_to_inherited_home(recovery_surface, when):
    window, actor, source = recovery_surface
    plane_position = actor.motion.position
    plane_home = QPointF(plane_position.x, plane_position.y-actor.FOOT_Y*actor.character_scale)
    assert actor.present_widget(source, scale=2.5)
    advance(actor, when)
    entry = QPointF(actor.robot.pos())
    entry_scale = actor.robot.scale()
    initial_distance = math.hypot((entry-plane_home).x(), (entry-plane_home).y())
    assert initial_distance > 200 and entry_scale > actor.character_scale*1.5
    previous = displayed(actor)
    assert actor.approach_viewer(scale=3, hold=.2)
    assert displayed(actor) == pytest.approx(previous, abs=1e-9)
    for _ in range(126):
        actor.advance_frame(1/60)
        from_home = actor.robot.pos()-plane_home
        assert math.hypot(from_home.x(), from_home.y()) > initial_distance*.7
        assert actor.robot.scale() >= entry_scale*.9
    assert actor.presentation.state == "hold"
    assert actor.presentation.zoom == pytest.approx(3)
    assert actor.motion.position == plane_position
    advance(actor, 3)
    assert_released(actor)
    assert actor.motion.position == plane_position
    assert actor.robot.pos() == plane_home


@pytest.mark.parametrize("command", ["wave", "walk", "jump"])
@pytest.mark.parametrize("recovering", [False, True])
def test_actor_command_retargets_current_pose_while_base_animation_advances(recovery_surface, command, recovering):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    old_item = actor.presentation.item
    if recovering:
        actor.cancel_presentation()
        actor.advance_frame(.05)
    before = displayed(actor)
    target = QPointF(750, 500)
    if command == "wave":
        actor.wave(seconds=1.5)
    elif command == "walk":
        actor.walk_to(target, speed=150)
    else:
        actor.jump_to(target, seconds=1)
    assert displayed(actor) == pytest.approx(before, abs=1e-9)
    assert_detached(old_item)
    assert actor.presentation.item is None
    actor.advance_frame(.001)
    assert math.hypot(actor.robot.x()-before[0], actor.robot.y()-before[1]) < 2
    advance(actor, .4)
    assert_released(actor)
    if command == "wave":
        assert actor.mode == "wave"
        assert "wave" in actor.robot.hands.values()
        angles = dict(actor.robot.angles)
        actor.advance_frame(.1)
        assert actor.robot.angles != angles
    else:
        assert actor.motion.busy
        position = actor.motion.position
        actor.advance_frame(.1)
        assert actor.motion.position != position


@pytest.mark.parametrize("corner", [QPointF(20, 20), QPointF(880, 20), QPointF(20, 680), QPointF(880, 680)])
def test_recovery_respects_scene_edges_and_revalidates_plane_home(recovery_surface, corner):
    window, actor, source = recovery_surface
    actor.place(corner)
    assert actor.present_widget(source, scale=4)
    advance(actor, 1.5)
    actor.cancel_presentation()
    for _ in range(7):
        actor.advance_frame(.1)
        assert_finite_and_in_scene(actor)
    assert_released(actor)
    actor.advance_frame(.1)
    assert_finite_and_in_scene(actor)
    position = actor.motion.position
    assert actor.robot.pos() == QPointF(position.x, position.y-actor.FOOT_Y*actor.character_scale)


def test_source_deleted_after_release_cannot_interrupt_the_remaining_recovery(recovery_surface):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    actor.cancel_presentation()
    actor.advance_frame(.15)
    assert actor.presentation.item is None and actor.presentation.busy
    delete(source)
    assert actor.presentation.state == "recover"
    actor.advance_frame(.6)
    assert_released(actor)
    assert actor.presentation.last_reason == "cancelled"


@pytest.mark.parametrize("teardown", ["stop", "hide", "power", "target-deleted", "target-hidden", "host-hidden"])
def test_teardown_during_recovery_releases_immediately_and_cannot_resume(recovery_surface, teardown):
    window, actor, source = recovery_surface
    assert actor.present_widget(source, scale=2.5)
    advance(actor, 2.2)
    item = actor.presentation.item
    actor.cancel_presentation()
    actor.advance_frame(.05)
    assert actor.presentation.busy and item.isVisible()
    if teardown == "stop":
        actor.stop()
    elif teardown == "hide":
        actor.hide()
    elif teardown == "power":
        actor.set_power(False)
    elif teardown == "target-deleted":
        delete(source)
    elif teardown == "target-hidden":
        source.hide()
        actor.advance_frame(0)
    else:
        window.hide()
    assert_released(actor)
    assert_detached(item)
    actor.advance_frame(.7)
    assert_released(actor)
