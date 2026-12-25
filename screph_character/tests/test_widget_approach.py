"""Widget approach owns a finite route and exposes physical pointing readiness."""

from dataclasses import FrozenInstanceError
import math

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath, QPainterPathStroker, QTransform
from PySide6.QtWidgets import QPushButton, QScrollArea, QWidget
from shiboken6 import delete

from screph_character.robot_actor import RobotActor
from screph_character.presentation.targets import WidgetTarget


@pytest.fixture
def approach_surface(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    parent = QWidget(window)
    parent.setGeometry(600, 100, 260, 160)
    target = QPushButton("Live target", parent)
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


def settle(actor, *, limit=1800, dt=.02):
    frames = []
    phases = []
    for _ in range(limit):
        actor.advance_frame(dt)
        frames.append(actor.motion_frame)
        state = actor.approach_state
        phases.append(state.phase)
        if state.point_ready:
            return frames, phases
        assert state.outcome is None, state
    pytest.fail(f"Approach did not become ready: {actor.approach_state}")


def assert_released(actor, outcome):
    state = actor.approach_state
    assert state.phase == "cancelled"
    assert state.outcome == outcome
    assert not state.point_ready
    assert not actor.motion.busy
    assert actor.motion.goal is None
    assert actor.point_target is None
    assert not actor.target_snapshot.available
    assert actor.attention.identity is None
    position = actor.motion.position
    actor.advance_frame(.25)
    assert actor.motion.position == position
    assert actor.point_target is None


def scene_bounds(actor, widget):
    target = WidgetTarget(widget, actor, capture_required=False)
    try:
        return target.scene_rect()
    finally:
        target.close()
        target.deleteLater()


def assert_contact_and_clearance(actor, target, avoid=()):
    snapshot = actor.target_snapshot
    assert snapshot.available
    assert snapshot.rect.contains(snapshot.point)
    assert actor.motion.reached and not actor.motion.busy
    assert actor.robot.body_yaw == 0
    assert actor.attention.age >= actor.attention.HAND_LEAD + actor.attention.HAND_BLEND - 1e-9
    assert actor._point_rendered
    side = "r" if actor.approach_state.side == "left" else "l"
    assert actor.robot.hands[side] == "point"
    tip = actor.robot.finger_tip(side)
    assert math.hypot((tip-snapshot.point).x(), (tip-snapshot.point).y()) < .05
    # Head and torso are independently conservative; the extended pointing
    # finger is allowed to touch the target while neither solid covers it.
    solids = [actor.robot.mapRectToScene(QRectF(-57, -122, 114, 89)),
              actor.robot.mapRectToScene(QRectF(-34, -27, 68, 74))]
    target_rect = scene_bounds(actor, target)
    avoids = [scene_bounds(actor, widget) for widget in avoid]
    for rect in [target_rect, *avoids]:
        assert not any(solid.intersects(rect) for solid in solids)
    # Include both arms and their painted capsule widths around the settled
    # rig, instead of proving clearance only from a collision-body rectangle.
    stroker = QPainterPathStroker()
    stroker.setWidth(13)
    for side in ("l", "r"):
        shoulder, elbow, wrist = actor.robot._arm_points(side)
        path = QPainterPath(shoulder)
        path.lineTo(elbow)
        path.lineTo(wrist)
        path.lineTo(actor.robot.mapFromScene(actor.robot.finger_tip(side)))
        silhouette = actor.robot.mapToScene(stroker.createStroke(path))
        for rect in avoids:
            assert not silhouette.intersects(rect)


def test_acceptance_is_immutable_and_real_flight_precedes_exact_pointing(approach_surface):
    _, actor, target = approach_surface
    geometry = target.geometry()
    parent = target.parentWidget()
    clicks = []
    target.clicked.connect(lambda: clicks.append(True))
    position = actor.motion.position
    accepted = actor.approach_and_point(target, speed=160)
    assert accepted.accepted and accepted.phase == "moving"
    assert accepted.outcome is None and not accepted.point_ready
    assert actor.motion.position == position
    with pytest.raises(FrozenInstanceError):
        accepted.phase = "ready"
    frames, phases = settle(actor)
    assert {"ignite", "accelerate", "brake", "settle"} <= {frame.flight_phase for frame in frames}
    assert any(frame.thrust > 0 and frame.airborne for frame in frames)
    assert any(math.hypot(frame.velocity.x, frame.velocity.y) > 0 for frame in frames)
    assert "settling" in phases
    assert actor.approach_state.phase == "ready" and actor.approach_state.outcome == "ready"
    assert actor.approach_state.command_id == accepted.command_id
    assert accepted.phase == "moving" and not accepted.point_ready
    assert_contact_and_clearance(actor, target)
    assert target.geometry() == geometry and target.parentWidget() is parent
    assert target.isEnabled() and clicks == []


def test_blocked_left_pose_chooses_right_pose_and_keeps_arms_clear(approach_surface):
    window, actor, target = approach_surface
    target.parentWidget().move(410, 100)
    avoid = QWidget(window)
    avoid.setGeometry(0, 0, 440, 700)
    avoid.show()
    actor.place(QPointF(800, 520))
    geometry = avoid.geometry()
    accepted = actor.approach_and_point(target, avoid=(avoid,), speed=180)
    assert accepted.accepted and accepted.side == "right"
    settle(actor)
    assert_contact_and_clearance(actor, target, (avoid,))
    assert avoid.geometry() == geometry


def test_initial_scaled_view_uses_scene_geometry_for_route_and_contact(approach_surface):
    _, actor, target = approach_surface
    actor.setTransform(QTransform().scale(1.25, 1.25))
    actor.place(QPointF(150, 450))
    expected = scene_bounds(actor, target)
    obstacle = next(item for item in actor.world.snapshot().obstacles
                    if actor.world.widget_for(item.key) is target)
    assert (obstacle.rect.left, obstacle.rect.top, obstacle.rect.right, obstacle.rect.bottom) == pytest.approx(
        (expected.left(), expected.top(), expected.right(), expected.bottom()))
    assert actor.approach_and_point(target, speed=180).accepted
    settle(actor)
    assert_contact_and_clearance(actor, target)


def test_no_feasible_side_rejects_without_moving(approach_surface):
    window, actor, target = approach_surface
    target.parentWidget().move(360, 100)
    target.resize(100, 36)
    left, right = QWidget(window), QWidget(window)
    left.setGeometry(0, 0, 400, 700)
    right.setGeometry(500, 0, 400, 700)
    left.show()
    right.show()
    position = actor.motion.position
    accepted = actor.approach_and_point(target, avoid=(left, right))
    assert not accepted.accepted
    assert accepted.phase == "rejected" and accepted.outcome == "blocked"
    assert not accepted.point_ready and accepted.side is None
    assert actor.motion.position == position and not actor.motion.busy
    assert actor.point_target is None
    actor.advance_frame(1)
    assert actor.motion.position == position


@pytest.mark.parametrize("when", ["moving", "ready"])
@pytest.mark.parametrize("change", ["move", "resize", "ancestor", "avoid", "region", "transform", "scene"])
def test_geometry_changes_release_the_committed_route_and_point(approach_surface, when, change):
    window, actor, target = approach_surface
    avoid = QWidget(window)
    avoid.setGeometry(20, 20, 80, 30)
    avoid.show()
    region = [QRectF(0, 0, target.width(), target.height())]
    result = actor.approach_and_point(target, region=lambda: QRectF(region[0]), avoid=(avoid,), speed=180)
    assert result.accepted
    if when == "ready":
        settle(actor)
    else:
        actor.advance_frame(.2)
        assert actor.approach_state.phase == "moving"
    if change == "move":
        target.move(target.x()+5, target.y())
    elif change == "resize":
        target.resize(target.width()+5, target.height())
    elif change == "ancestor":
        target.parentWidget().move(605, 100)
    elif change == "avoid":
        avoid.move(21, 20)
    elif change == "region":
        region[0].setWidth(region[0].width()-5)
    elif change == "transform":
        actor.setTransform(QTransform().scale(1.05, 1.05))
    else:
        actor.setSceneRect(actor.sceneRect().adjusted(-5, 0, 0, 0))
    actor.advance_frame(0)
    assert_released(actor, "geometry_changed")


@pytest.mark.parametrize("which", ["target", "ancestor", "avoid"])
@pytest.mark.parametrize("loss", ["hide", "delete", "reparent"])
def test_unavailable_widgets_stop_owned_motion_before_another_frame(approach_surface, qtbot, which, loss):
    window, actor, target = approach_surface
    avoid = QWidget(window)
    avoid.setGeometry(20, 20, 80, 30)
    avoid.show()
    assert actor.approach_and_point(target, avoid=(avoid,)).accepted
    watched = {"target": target, "ancestor": target.parentWidget(), "avoid": avoid}[which]
    if loss == "hide":
        watched.hide()
    elif loss == "delete":
        delete(watched)
    else:
        other = QWidget()
        qtbot.addWidget(other)
        watched.setParent(other)
    assert_released(actor, "target_unavailable")


def test_scroll_content_geometry_cancels_the_route(approach_surface):
    window, actor, original = approach_surface
    original.hide()
    scroll = QScrollArea(window)
    scroll.setGeometry(560, 80, 300, 420)
    content = QWidget()
    content.resize(280, 850)
    target = QPushButton("Scrolled target", content)
    target.setGeometry(80, 180, 120, 36)
    scroll.setWidget(content)
    scroll.show()
    assert actor.approach_and_point(target).accepted
    actor.advance_frame(.1)
    scroll.verticalScrollBar().setValue(20)
    actor.advance_frame(0)
    assert_released(actor, "geometry_changed")


def test_cancel_and_stale_ids_do_not_cancel_a_replacement(approach_surface):
    _, actor, target = approach_surface
    first = actor.approach_and_point(target)
    actor.advance_frame(.2)
    second = actor.approach_and_point(target)
    assert second.accepted and second.command_id > first.command_id
    assert not actor.cancel_approach(first.command_id)
    assert actor.approach_state.command_id == second.command_id
    assert actor.approach_state.phase == "moving" and actor.motion.busy
    assert actor.cancel_approach(second.command_id)
    assert_released(actor, "cancelled")
    assert not actor.cancel_approach(second.command_id)


def test_new_walk_resumes_motion_after_a_geometry_cancel(approach_surface):
    _, actor, target = approach_surface
    assert actor.approach_and_point(target, speed=180).accepted
    settle(actor)
    actor.setTransform(QTransform().scale(1.05, 1.05))
    actor.advance_frame(0)
    assert_released(actor, "geometry_changed")
    position = actor.motion.position
    actor.walk_to(QPointF(160, 430), speed=180)
    assert actor.motion.goal is not None
    for _ in range(100):
        actor.advance_frame(.02)
        if actor.motion.position != position:
            break
    assert actor.motion.position != position
    assert actor.point_target is None
    assert not actor.approach_state.point_ready


@pytest.mark.parametrize("when", ["moving", "ready"])
@pytest.mark.parametrize("interrupt,outcome", [("wave", "superseded"), ("power", "powered_off"),
                                               ("host-hide", "host_hidden"), ("host-close", "host_hidden"),
                                               ("stop", "stopped")])
def test_public_interruptions_release_motion_and_point(approach_surface, when, interrupt, outcome):
    window, actor, target = approach_surface
    assert actor.approach_and_point(target, speed=180).accepted
    if when == "ready":
        settle(actor)
    else:
        actor.advance_frame(.2)
    if interrupt == "wave":
        actor.wave()
    elif interrupt == "power":
        actor.set_power(False)
    elif interrupt == "host-hide":
        window.hide()
    elif interrupt == "host-close":
        window.close()
    else:
        actor.stop()
    assert_released(actor, outcome)


def test_busy_presentation_rejects_without_stealing_its_palms_or_session(approach_surface):
    _, actor, target = approach_surface
    assert actor.present_widget(target, hold=3)
    actor.advance_frame(2.1)
    session, item = actor.presentation.session, actor.presentation.item
    hands, palms = dict(actor.robot.hands), dict(actor.robot.hand_angles)
    position = actor.motion.position
    rejected = actor.approach_and_point(target)
    assert not rejected.accepted and rejected.phase == "rejected"
    assert rejected.outcome == "presentation_busy"
    assert actor.presentation.session is session and actor.presentation.item is item
    assert actor.presentation.busy and actor.robot.holding
    assert actor.robot.hands == hands and actor.robot.hand_angles == palms
    assert actor.motion.position == position
    actor.advance_frame(.02)
    assert actor.presentation.session is session and actor.robot.holding


def test_region_is_resolved_once_per_frame_and_never_during_paint(approach_surface):
    _, actor, target = approach_surface
    calls = []

    def region():
        calls.append(True)
        return QRectF(0, 0, target.width(), target.height())

    assert actor.approach_and_point(target, region=region).accepted
    count = len(calls)
    actor.advance_frame(.02)
    assert len(calls) == count+1

    class Painter:
        def setPen(self, *args):
            pass

        def setBrush(self, *args):
            pass

        def drawLine(self, *args):
            pass

        def drawEllipse(self, *args):
            pass

    actor.drawForeground(Painter(), actor.sceneRect())
    actor.drawForeground(Painter(), actor.sceneRect())
    assert len(calls) == count+1
    actor.advance_frame(.02)
    assert len(calls) == count+2


def test_stalled_motion_has_a_finite_failure_and_never_claims_readiness(approach_surface, monkeypatch):
    _, actor, target = approach_surface
    assert actor.approach_and_point(target).accepted
    position = actor.motion.position
    monkeypatch.setattr(actor.motion, "advance", lambda seconds, world, **kwargs: actor.motion.frame)
    for _ in range(600):
        actor.advance_frame(.1)
        assert not actor.approach_state.point_ready
        if actor.approach_state.outcome is not None:
            break
    assert actor.motion.position == position
    assert_released(actor, "blocked")


def test_late_intermediate_wall_does_not_block_vertical_jetpack_approach(approach_surface):
    window, actor, target = approach_surface
    assert actor.approach_and_point(target).accepted
    actor.advance_frame(.1)
    wall = QPushButton("New full-height obstacle", window)
    wall.setObjectName("lateIntermediateWall")
    wall.setGeometry(300, 0, 40, 700)
    wall.show()
    geometry = target.geometry(), wall.geometry()
    settle(actor)
    assert actor.approach_state.point_ready
    assert_contact_and_clearance(actor, target)
    assert (target.geometry(), wall.geometry()) == geometry
    assert any(entry.get("interaction", {}).get("action") == "brush"
               and "lateIntermediateWall" in entry["interaction"]["obstacle"]
               for entry in actor.records)


def test_preset_sealed_wall_does_not_invoke_ground_planning_for_jetpack_approach(
        approach_surface, monkeypatch):
    import screph_character.robot_interactions.approach_geometry as geometry
    import screph_character.robot_interactions.engine as engine

    window, actor, target = approach_surface
    wall = QPushButton("Existing full-height wall", window)
    wall.setObjectName("presetWall")
    wall.setGeometry(300, 0, 40, 700)
    wall.show()

    def no_ground(*args, **kwargs):
        pytest.fail("Vertical jetpack approach read a whole-window ground route")

    monkeypatch.setattr(actor.world, "snapshot", no_ground)
    monkeypatch.setattr(geometry, "plan_route", no_ground)
    monkeypatch.setattr(engine, "plan_route", no_ground)
    assert actor.approach_and_point(target, speed=180).accepted
    assert len(actor.motion.segments) == 1 and actor.motion.frame.airborne
    settle(actor)
    assert_contact_and_clearance(actor, target)


def test_sealed_wall_still_blocks_ground_approach_and_reads_full_route_once(
        approach_surface, monkeypatch):
    window, actor, target = approach_surface
    bounds = scene_bounds(actor, target)
    actor.place(QPointF(150, bounds.center().y()+10*actor.character_scale))
    wall = QPushButton("Ground wall", window)
    wall.setGeometry(300, 0, 40, 700)
    wall.show()
    original = actor.world.snapshot
    calls = []

    def full_route():
        calls.append(True)
        return original()

    monkeypatch.setattr(actor.world, "snapshot", full_route)
    result = actor.approach_and_point(target)
    assert not result.accepted and result.outcome == "blocked"
    assert calls == [True]


def test_late_final_pose_obstruction_still_prevents_jetpack_point_readiness(approach_surface):
    window, actor, target = approach_surface
    assert actor.approach_and_point(target, speed=180).accepted
    goal = actor.approach.candidate.feet
    actor.advance_frame(.1)
    wall = QPushButton("Final pose obstacle", window)
    wall.setGeometry(round(goal.x-10), round(goal.y-45), 20, 40)
    wall.show()
    for _ in range(600):
        actor.advance_frame(.02)
        assert not actor.approach_state.point_ready
        if actor.approach_state.outcome is not None:
            break
    assert_released(actor, "blocked")
