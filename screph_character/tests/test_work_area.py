"""Semantic work moves a settled rig aside without hiding it or delaying input."""
from types import SimpleNamespace
from weakref import ref

import pytest
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QGraphicsView, QPlainTextEdit, QWidget

from screph_character.activity_following import ActivityFollower
from screph_character.demos.cursor_attention import forecast_work_rect
from screph_character.presentation.zoom import ElementZoom
from screph_character.robot_interactions.geometry import Point, Rect, body_rect
from screph_character.work_area_geometry import visible_envelope
from screph_character.tests.test_cursor_attention import scene
from screph_character.tests.test_activity_following import work_surface


def domain(rect):
    return Rect(rect.left(), rect.top(), rect.right(), rect.bottom())


def point_at(s, target, *, kind="click", duration=.5):
    if kind == "key":
        s.cursor.plan_action(kind, target, action_seconds=duration)
        return
    with s.cursor.intent(kind, action_seconds=duration):
        s.cursor.point(lambda: target, 1, reduced_motion=True, adaptive=False)


def test_large_control_is_protected_synchronously_before_input(scene, qtbot):
    s = scene
    s.target.setGeometry(270, 410, 300, 170)
    clicked = []
    s.target.clicked.connect(lambda: clicked.append(True))
    point_at(s, s.target)
    guard = s.actor.work_area
    assert guard.overlapping and s.actor.robot.opacity() == 1
    assert domain(guard.regions[0]) == domain(QRectF(s.target.geometry()))
    qtbot.mouseClick(s.target, Qt.MouseButton.LeftButton)
    assert clicked == [True]  # The source remains enabled and receives ordinary input.
    s.now[0] += 10
    s.director.advance()
    assert guard.regions  # Explanation/highlight outlives the finite press budget.
    assert s.actor.robot.opacity() == 1
    s.cursor.stop()
    assert not guard.overlapping and s.actor.robot.opacity() == 1


def test_hand_only_overlap_is_detected_even_when_physical_body_is_clear(scene):
    s = scene
    envelope = visible_envelope(s.actor)
    body = body_rect(s.actor.motion.position, s.actor.body)
    s.target.setGeometry(round(envelope.left+4), round(body.top+8), 14, 20)
    assert not body.intersects(domain(QRectF(s.target.geometry())))
    point_at(s, s.target)
    assert s.actor.work_area.overlapping
    assert visible_envelope(s.actor).intersects(domain(s.actor.work_area.regions[0]))


def test_target_relayout_is_resolved_live_while_clock_is_paused(scene):
    s = scene
    point_at(s, s.target, kind="key")
    assert not s.actor.work_area.overlapping
    elapsed = s.now[0]
    s.target.setGeometry(300, 450, 210, 90)
    s.actor._update_foreground()
    assert s.actor.work_area.overlapping and s.now[0] == elapsed
    s.target.move(760, 75)
    s.actor._update_foreground()
    assert not s.actor.work_area.overlapping


def test_authored_prop_or_scale_overlap_is_detected_without_hiding(scene):
    s = scene
    bounds = visible_envelope(s.actor)
    rect = QRectF(bounds.left+25, bounds.top-17, 18, 10)
    s.actor.work_area.protect("explanation", lambda: (rect,))
    assert not s.actor.work_area.overlapping
    s.actor.robot.set_action_props(("question",))
    s.actor._update_foreground()
    assert s.actor.work_area.overlapping
    assert s.actor.robot.opacity() == 1
    s.actor.robot.set_action_props(())
    s.actor._update_foreground()
    assert not s.actor.work_area.overlapping
    s.actor.robot.setScale(s.actor.character_scale*1.5)
    s.actor._update_foreground()
    assert s.actor.work_area.overlapping
    s.actor.work_area.clear()
    assert not s.actor.work_area.overlapping and s.actor.robot.opacity() == 1


def test_endpoint_geometry_is_stable_while_live_guard_includes_flight_exhaust(scene):
    s = scene
    goal = Point(650, 440)
    settled = visible_envelope(s.actor, goal, settled=True)
    s.actor.robot.set_boost_level(.9)
    s.actor.robot.setTransform(QTransform().rotate(55).scale(1, .85))
    assert visible_envelope(s.actor, goal, settled=True) == settled
    current = visible_envelope(s.actor)
    rectangle = QRectF(current.left+5, current.top+5, 10, 10)
    s.actor.work_area.protect("flight-work", lambda: (rectangle,))
    assert s.actor.work_area.overlapping
    assert s.actor.robot.opacity() == 1


def test_flight_crosses_cursor_work_without_disappearing_or_changing_course(scene):
    s = scene
    rectangle = QRectF(450, 420, 85, 155)
    s.actor.work_area.protect("crossed-control", lambda: (rectangle,))
    assert s.actor.relocate_to(QPointF(700, 480), seconds=1., style="boost")
    overlap_frames = 0
    previous_x = s.actor.motion.position.x
    for _ in range(50):
        s.actor.advance_frame(.02)
        overlap_frames += s.actor.work_area.overlapping
        assert s.actor.robot.isVisible() and s.actor.robot.opacity() == 1
        assert s.actor.power.powered
        assert s.actor.motion.position.x >= previous_x
        previous_x = s.actor.motion.position.x
    assert overlap_frames > 0
    assert s.actor.motion.position.x == pytest.approx(700)
    assert not s.actor.relocation.active
    assert not any(r["event"] == "avoidance_started" for r in s.actor.work_area.records)


def test_settled_overlap_moves_aside_smoothly_and_finishes_after_highlight_clear(scene):
    s = scene
    rectangle = QRectF(s.actor.robot.sceneBoundingRect())
    guard = s.actor.work_area
    guard.protect("covered-control", lambda: (rectangle,))
    origin = s.actor.motion.position
    s.actor.advance_frame(0.)
    assert s.actor.motion.position == origin and not guard.avoiding
    for _ in range(13):
        s.actor.advance_frame(.05)
    assert guard.avoiding and s.actor.relocation.phase == "local"
    assert s.actor.robot.boost_level == 0.
    record = next(r for r in guard.records if r["event"] == "avoidance_started")
    assert .9 <= record["duration_s"] <= 2.
    goal = s.actor.relocation.goal
    s.actor.advance_frame(.1)
    assert s.actor.motion.position != origin and s.actor.motion.position != goal
    guard.clear()
    assert guard.avoiding  # Releasing the UI region cannot snap the walk to a halt.
    for _ in range(40):
        s.actor.advance_frame(.05)
        assert s.actor.robot.opacity() == 1
    assert s.actor.motion.position == goal and not guard.avoiding
    assert not visible_envelope(s.actor).intersects(domain(rectangle).expanded(9.6))
    finished = next(r for r in guard.records if r["event"] == "avoidance_finished")
    assert finished["status"] == "reached"
    assert finished["work_identity"] == "covered-control"
    assert finished["duration_s"] == pytest.approx(record["duration_s"], abs=.05)
    assert s.actor.relocation.accepted_auto_moves == 0


def test_overlap_respects_manual_ownership_and_cooldown_instead_of_chasing(scene):
    s = scene
    rectangles = [QRectF(s.actor.robot.sceneBoundingRect())]
    guard = s.actor.work_area
    guard.protect("moving-work", lambda: rectangles)
    s.actor.editor_drag.position_owned = True
    for _ in range(30):
        s.actor.advance_frame(.05)
    assert not guard.avoiding and s.actor.robot.opacity() == 1
    s.actor.editor_drag.position_owned = False
    for _ in range(54):
        s.actor.advance_frame(.05)
    assert len([r for r in guard.records if r["event"] == "avoidance_started"]) == 1
    rectangles[0] = QRectF(s.actor.robot.sceneBoundingRect())
    for _ in range(20):
        s.actor.advance_frame(.05)
    assert guard.overlapping and not guard.avoiding
    assert len([r for r in guard.records if r["event"] == "avoidance_started"]) == 1
    assert s.actor.robot.opacity() == 1


def test_no_safe_local_stop_stays_visible_and_records_reason(scene):
    s = scene
    rectangle = QRectF(s.host.rect())
    guard = s.actor.work_area
    guard.protect("whole-window", lambda: (rectangle,))
    for _ in range(40):
        s.actor.advance_frame(.05)
        assert s.actor.robot.opacity() == 1
    assert guard.overlapping and not s.actor.relocation.active
    assert any(r["event"] == "avoidance_unavailable" and r["reason"] == "no_local_safe_pose"
               for r in guard.records)


def test_shutdown_records_interrupted_avoidance_without_retaining_motion(scene):
    s = scene
    guard = s.actor.work_area
    rectangle = QRectF(s.actor.robot.sceneBoundingRect())
    guard.protect("shutdown-work", lambda: (rectangle,))
    for _ in range(13):
        s.actor.advance_frame(.05)
    assert guard.avoiding
    s.actor.stop()
    assert not s.actor.relocation.active and guard._pending is None
    finished = [r for r in guard.records if r["event"] == "avoidance_finished"]
    assert len(finished) == 1 and finished[0]["status"] == "interrupted"


def test_held_input_keeps_protection_and_only_its_zoom_source_can_be_exempt(scene):
    s = scene
    s.target.setGeometry(300, 430, 140, 60)
    point_at(s, s.target, duration=.1)
    s.cursor._held_keys[Qt.Key.Key_Control] = (s.target, Qt.KeyboardModifier.ControlModifier)
    s.now[0] += 1
    zoom = ElementZoom(s.host, s.actor)
    assert zoom.start(s.target, interactive=True)
    s.actor.advance_frame(.01)
    assert s.actor.work_area.overlapping
    assert zoom.item.isVisible() and zoom.item.effectiveOpacity() > 0
    s.cursor._held_keys.clear()
    s.actor.advance_frame(.01)
    assert not s.actor.work_area.overlapping and s.actor.robot.opacity() == 1
    assert zoom.item.isVisible() and zoom.item.effectiveOpacity() > 0
    zoom.dispose("cancelled")
    s.actor._update_foreground()
    assert s.actor.work_area.overlapping  # Original work exclusion returns with ownership.
    s.cursor.stop()
    assert not s.actor.work_area.overlapping
    zoom.close()


def test_zoom_exempts_its_source_without_exempting_another_active_control(scene):
    s = scene
    s.target.setGeometry(300, 430, 140, 60)
    point_at(s, s.target, duration=.1)
    s.now[0] += 1
    other = QWidget(s.host)
    other.setGeometry(600, 150, 100, 50)
    other.show()
    zoom = ElementZoom(s.host, s.actor)
    assert zoom.start(other, interactive=True)
    s.actor._update_foreground()
    assert s.actor.work_area.overlapping
    zoom.close()


def test_canvas_exclusion_uses_authored_frame_and_drag_tracks_current_region(scene):
    s = scene
    canvas = QGraphicsView(s.host)
    canvas.setGeometry(10, 10, 800, 600)
    canvas.show()
    local = QRectF(30, 40, 25, 15)
    forecast = dict(id=1, kind="drag", target_rect=local, work_widget=ref(canvas),
                    work_full_widget=False, work_local_rect=local)
    cursor = SimpleNamespace(rect=lambda: s.host.rect(), mapFromGlobal=s.host.mapFromGlobal,
                             tracing=True, frame_rect=QRectF(240, 220, 40, 30))
    rect = forecast_work_rect(cursor, forecast)
    assert rect.contains(cursor.frame_rect)
    assert rect.width() < canvas.width() and rect.height() < canvas.height()
    cursor.frame_rect = QRectF(450, 350, 20, 20)
    assert forecast_work_rect(cursor, forecast).contains(cursor.frame_rect)
    forecast["kind"] = "key"
    assert forecast_work_rect(cursor, forecast).size() == local.size()


def test_large_keyboard_editor_and_button_keep_full_control_exclusion(scene):
    s = scene
    editor = QPlainTextEdit(s.host)
    editor.setGeometry(100, 100, 700, 500)
    editor.show()
    s.cursor.point(lambda: s.target, 1, reduced_motion=True)
    s.cursor.plan_action("key", editor, position=QPoint(140, 140), action_seconds=1.)
    assert s.cursor.action_forecast["work_full_widget"]
    assert forecast_work_rect(s.cursor, s.cursor.action_forecast) == QRectF(editor.geometry())
    s.target.setGeometry(100, 100, 700, 500)
    s.target.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    s.cursor.plan_action("key", s.target, action_seconds=1.)
    assert s.cursor.action_forecast["work_full_widget"]
    assert forecast_work_rect(s.cursor, s.cursor.action_forecast) == QRectF(s.target.geometry())


def strict_follow(actor, clock):
    return ActivityFollower(lambda: actor, clock, proximity_fraction=.2,
        move=lambda anchor, *, seconds: actor.relocate_to(anchor, seconds=.2, style="teleport"))


def test_nearest_stop_excludes_full_large_control_and_records_local_hover(work_surface):
    actor, _, clock, target, _, _ = work_surface
    target.setGeometry(550, 300, 300, 160)
    follower = strict_follow(actor, clock)
    follower.begin(target, kind="typing", region=lambda: QRectF(149, 84, 2, 2),
                   protected=lambda: QRectF(target.rect()))
    follower.advance()
    goal = actor.relocation.goal
    assert goal is not None
    work = domain(QRectF(target.geometry()))
    assert not visible_envelope(actor, goal).intersects(work.expanded(9.6))
    record = follower.records[-1]
    assert record["within_range"] and record["stop_choice"] == "landing"
    assert record["actual_stop"] == "hover" and record["stop_fallback"] == "no_local_safe_platform"
    actor.advance_frame(.25)
    clock.now += .25
    follower.advance()
    actor.advance_frame(.04)
    assert actor.support.frame.phase == "hover" and actor.robot.thrust > 0
    follower.reset()


def test_scope_relayout_revokes_unsafe_pending_pose_without_changing_stop_choice(work_surface):
    actor, _, clock, target, _, _ = work_surface
    follower = strict_follow(actor, clock)
    token = follower.begin(target, kind="click")
    follower.advance()
    first = follower.records[-1]
    goal = actor.relocation.goal
    target.setGeometry(round(goal.x-30), round(goal.y-60), 150, 100)
    follower.advance()
    assert first["status"] == "cancelled"
    assert follower._scopes[token].stop_choice == "landing"
    if follower._pending is not None:
        assert not visible_envelope(actor, actor.relocation.goal).intersects(domain(QRectF(target.geometry())).expanded(9.6))
    follower.end(token)
    assert follower._pending is None and not actor.relocation.active
    follower.reset()


def test_balanced_semantic_choices_are_stable_across_refinement_and_reflow(work_surface):
    actor, _, clock, target, _, _ = work_surface
    follower = strict_follow(actor, clock)
    choices = []
    for index in range(8):
        token = follower.begin(target, kind="click")
        choice = follower._scopes[token].stop_choice
        follower.retarget(token, kind="drag")
        target.move(target.x()+1, target.y())
        follower._refresh(token, follower._scopes[token], clock())
        assert follower._scopes[token].stop_choice == choice
        choices.append(choice)
        follower.end(token)
    assert choices == ["landing", "hover"]*4
    follower.reset()


def test_already_near_next_semantic_hover_releases_platform_once(work_surface):
    actor, _, clock, target, _, platform = work_surface
    actor.place(QPointF(750, platform.y()-actor.FOOT_Y*actor.character_scale))
    actor.advance_frame(.1)
    assert actor.support.landing is not None
    follower = strict_follow(actor, clock)
    first = follower.begin(target, kind="click")
    follower.advance()
    assert actor.support.landing is not None
    follower.end(first)
    second = follower.begin(target, kind="click")
    follower.advance()
    assert follower._scopes[second].stop_choice == "hover"
    assert actor.support.landing is None and actor.support.frame.thrust > 0
    actor.advance_frame(.1)
    assert actor.robot.thrust > 0
    receipts = len(follower.records)
    for _ in range(5):
        follower.advance()
        actor.advance_frame(.1)
    assert len(follower.records) == receipts and actor.support.landing is None
    assert not actor.relocation.active
    assert actor.editor_action.start("explain", seconds=.3)
    for _ in range(12):
        actor.advance_frame(.05)
    assert not actor.editor_action.busy
    assert actor.support.landing is None and actor.support.frame.phase == "hover" and actor.robot.thrust > 0
    follower.reset()


def test_impossible_safe_pose_is_explicit_and_cancel_restores_rig(scene):
    s = scene
    s.target.setGeometry(0, 0, s.host.width(), s.host.height())
    point_at(s, s.target)
    follower = strict_follow(s.actor, lambda: s.now[0])
    follower.begin(s.target, kind="click")
    follower.advance()
    assert follower.records[-1]["stop_fallback"] == "no_visible_safe_pose"
    assert not s.actor.relocation.active and s.actor.work_area.overlapping
    follower.reset()
    s.cursor.stop()
    assert s.actor.robot.opacity() == 1 and not s.actor.work_area.overlapping
