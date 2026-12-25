"""Budgeted actor travel and guarded fast approach on an offscreen Qt host."""
import math

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QImage, QPainter, QTransform
from PySide6.QtWidgets import QPushButton, QWidget

from screph_character.robot_actor import RobotActor
from screph_character.movement_settings import MovementSettings
from screph_character.brand_robot import BrandRobot
from screph_character.crt_effect import DestinationFlare
from screph_character.robot_interactions.geometry import colliding
from screph_character.robot_power import OFF, ON, ScreenPower


@pytest.fixture
def surface(qtbot):
    host = QWidget()
    host.resize(1000, 700)
    qtbot.addWidget(host)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    actor.place(QPointF(160, 360))
    actor.advance_frame(0.)
    yield host, actor
    actor.stop()


def assert_restored(actor):
    assert not actor.relocation.active
    assert not actor.motion.busy
    assert actor.robot.scale() == actor.character_scale
    assert actor.robot.transform() == QTransform()
    assert actor.robot.boost_level == 0.
    assert 0. <= actor.robot.thrust <= .35
    if actor.robot.thrust > 0:
        assert actor.motion_frame.airborne and actor.motion_frame.flight_phase == "hover"
    assert actor.power.powered and actor.power.frame == ON
    assert actor.robot.power_frame == ON
    assert actor.relocation.destination_flare is None
    assert actor.relocation.destination_power is None
    assert not any(isinstance(item, DestinationFlare) for item in actor.stage.items())


def records(actor, event):
    return [entry["relocation"] for entry in actor.records
            if "relocation" in entry and entry["relocation"]["event"] == event]


def test_boost_has_one_direct_leg_without_visibility_search(monkeypatch):
    import screph_character.robot_interactions.engine as engine_module
    from screph_character.robot_interactions.geometry import Body, Obstacle, Point, Rect, World

    def forbidden_visibility_search(*args, **kwargs):
        pytest.fail("Fast relocation must not run the ordinary visibility search")

    monkeypatch.setattr(engine_module, "plan_route", forbidden_visibility_search)
    world = World(Rect(0, 0, 1000, 700),
                  (Obstacle("sealed", Rect(450, 0, 490, 700)),))
    engine = engine_module.MotionEngine(Body(116/3, 220/3), Point(40, 640))
    engine.request_boost(Point(960, 100), world, duration=.5)
    assert len(engine.segments) == 1
    part = engine.segments[0]
    assert part.start == Point(40, 640) and part.end == Point(960, 100)
    assert part.duration == .5
    engine.advance(.9, world)
    assert engine.position == Point(960, 100) and engine.reached
    assert not engine.busy
    assert [event["action"] for event in engine.drain_events()] == ["boost", "brush", "arrived"]


@pytest.mark.parametrize("delta", [.45, .9])
def test_horizontal_boost_consumes_large_delta_within_requested_budget(surface, delta):
    _, actor = surface
    goal = QPointF(820, 360)
    assert actor.relocate_to(goal, seconds=.45)
    assert actor.relocation.method == "boost"
    actor.advance_frame(delta)
    assert actor.motion.position == actor._feet(goal)
    assert actor.robot.pos() == goal
    assert actor.relocation.phase == "reached"
    assert actor.relocation.elapsed == pytest.approx(.45)
    assert records(actor, "terminal")[-1]["reached"]
    assert_restored(actor)


def test_boost_cruise_is_horizontal_with_active_afterburners(surface):
    _, actor = surface
    goal = QPointF(820, 360)
    assert actor.relocate_to(goal, seconds=.6, style="boost")
    actor.advance_frame(.3)
    frame = actor.motion_frame
    assert frame.action == "boost" and frame.airborne
    assert frame.progress == pytest.approx(.5)
    assert actor.robot.boost_level == 1.
    assert actor.robot.thrust == pytest.approx(2.4)
    assert abs(actor.robot.transform().m11()) < 1e-8
    assert abs(actor.robot.transform().m12()) == pytest.approx(1.)
    assert actor.robot.jet_vector == QPointF(0, 1)
    actor.advance_frame(.3)
    assert actor.robot.pos() == goal
    assert_restored(actor)


@pytest.mark.parametrize("delayed", [False, True])
def test_crt_moves_only_after_fully_off_and_finishes_within_budget(surface, monkeypatch, delayed):
    _, actor = surface
    start = actor.motion.position
    goal = QPointF(800, 140)
    seams = []
    place = actor.motion.place

    def observed_place(point, world, **kwargs):
        seams.append((actor.power.state, actor.power.frame, point))
        return place(point, world, **kwargs)

    monkeypatch.setattr(actor.motion, "place", observed_place)
    assert actor.relocate_to(goal, seconds=.5, style="teleport")
    if delayed:
        actor.advance_frame(.9)
    else:
        actor.advance_frame(.219)
        assert actor.motion.position == start and not seams
        assert actor.relocation.phase == "disappearing"
        actor.advance_frame(.002)
        assert actor.relocation.phase == "appearing"
        assert actor.motion.position == actor._feet(goal)
        assert actor.power.state == "starting"
        actor.advance_frame(.279)
    assert seams == [("off", OFF, actor._feet(goal))]
    assert actor.robot.pos() == goal
    assert actor.relocation.elapsed == pytest.approx(.5)
    assert_restored(actor)


def test_destination_and_origin_emit_light_together_without_second_body(surface):
    host, actor = surface
    start = actor.motion.position
    goal = QPointF(800, 140)
    assert actor.relocate_to(goal, seconds=.5, style="teleport")
    actor.advance_frame(.10)
    preview = actor.relocation.destination_flare
    assert preview is not None and preview.isVisible()
    assert actor.power.frame.flare_opacity > 0
    assert preview.frame.flare_opacity > 0
    assert actor.motion.position == start
    assert sum(isinstance(item, BrandRobot) for item in actor.stage.items()) == 1
    assert sum(isinstance(item, DestinationFlare) for item in actor.stage.items()) == 1
    assert preview.pos() == QPointF(actor._feet(goal).x,
        actor._feet(goal).y - (actor.FOOT_Y+78)*actor.character_scale)
    # Render the real graphics scene: both light regions produce pixels.
    image = QImage(host.size(), QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    actor.stage.render(painter, QRectF(host.rect()), QRectF(host.rect()))
    painter.end()
    origin = QPointF(actor.robot.pos().x(), actor.robot.pos().y()-78*actor.character_scale)
    for point in (origin, preview.pos()):
        x, y = round(point.x()), round(point.y())
        assert any(image.pixelColor(px, py).alpha() > 0
                   for px in range(x-12, x+13) for py in range(y-8, y+9))


def test_seam_continues_destination_startup_phase_and_removes_preview(surface):
    _, actor = surface
    goal = QPointF(800, 140)
    reference = ScreenPower(initially_on=False)
    reference.set_power(True, duration=.5)
    reference.advance(.22)
    assert actor.relocate_to(goal, seconds=.5, style="teleport")
    actor.advance_frame(.21)
    assert actor.relocation.destination_flare is not None
    actor.advance_frame(.01)
    assert actor.relocation.phase == "appearing"
    assert actor.power.frame == reference.frame
    assert actor.power.frame.shell_opacity == actor.power.frame.face_opacity == 0
    assert actor.relocation.destination_flare is None
    assert not any(isinstance(item, DestinationFlare) for item in actor.stage.items())
    actor.advance_frame(.28)
    assert_restored(actor)


@pytest.mark.parametrize("elapsed", [0., .1, .3])
def test_new_solid_at_teleport_destination_does_not_invalidate_travel(surface, elapsed):
    host, actor = surface
    goal = QPointF(800, 140)
    assert actor.relocate_to(goal, seconds=.5, style="teleport")
    actor.advance_frame(elapsed)
    phase = actor.relocation.phase
    wall = QWidget(host)
    wall.setProperty("robotObstacle", True)
    wall.setGeometry(775, 95, 60, 95)
    wall.show()
    actor.advance_frame(0.)
    assert actor.relocation.phase == phase
    actor.advance_frame(.5-elapsed)
    assert actor.robot.pos() == goal
    assert len(records(actor, "invisible_relocation")) == 1
    assert actor.relocation.elapsed == pytest.approx(.5)
    assert_restored(actor)


@pytest.mark.parametrize("style", ["boost", "teleport"])
def test_destination_outside_changed_view_cancels_and_cleans_effects(surface, style):
    _, actor = surface
    assert actor.relocate_to(QPointF(800, 140), seconds=.5, style=style)
    actor.advance_frame(.1)
    actor.setTransform(QTransform().scale(2., 2.))
    actor.advance_frame(0.)
    assert actor.relocation.phase == "cancelled"
    assert records(actor, "interrupted")[-1]["reason"] == "destination_outside_view"
    assert_restored(actor)


@pytest.mark.parametrize("phase,style,elapsed", [
    ("boost_early", "boost", .10), ("boost_late", "boost", .45),
    ("disappearing", "teleport", .10), ("appearing", "teleport", .30),
])
@pytest.mark.parametrize("interruption", ["cancel", "supersede", "stop", "host_hide"])
def test_interruption_restores_rig_and_cannot_perform_late_relocation(
        surface, phase, style, elapsed, interruption):
    host, actor = surface
    assert actor.relocate_to(QPointF(820, 360), seconds=.6, style=style)
    actor.advance_frame(elapsed)
    assert actor.relocation.active
    if phase.startswith("boost"):
        assert actor.motion_frame.action == "boost" and actor.robot.boost_level > 0.
    else:
        assert actor.relocation.phase == phase
    stopped = actor.motion.position
    if interruption == "cancel":
        assert actor.relocation.cancel()
    elif interruption == "supersede":
        actor.wave(seconds=.1)
    elif interruption == "stop":
        actor.stop()
    else:
        host.hide()
    assert actor.relocation.phase == "cancelled"
    assert_restored(actor)
    for delta in (.25, 1., 2.):
        actor.advance_frame(delta)
        assert actor.motion.position == stopped
        assert_restored(actor)
    assert not records(actor, "terminal")[-1]["reached"]


@pytest.mark.parametrize("style", ["boost", "teleport"])
def test_new_relocation_supersedes_old_destination_without_late_move(surface, style):
    _, actor = surface
    old = QPointF(820, 360)
    replacement = QPointF(300, 160)
    assert actor.relocate_to(old, seconds=.6, style=style)
    actor.advance_frame(.1)
    assert actor.relocate_to(replacement, seconds=.45, style="teleport")
    actor.advance_frame(.8)
    assert actor.robot.pos() == replacement
    actor.advance_frame(1.)
    assert actor.robot.pos() == replacement
    assert_restored(actor)
    assert [event["reached"] for event in records(actor, "terminal")] == [False, True]


@pytest.mark.parametrize("delta", [.45, .9])
def test_auto_flies_directly_through_obstructed_corridor_within_budget(surface, delta):
    host, actor = surface
    wall = QWidget(host)
    wall.setProperty("robotObstacle", True)
    wall.setGeometry(450, 200, 40, 400)
    wall.show()
    goal = QPointF(820, 360)
    assert actor.relocate_to(goal, seconds=.45)
    assert actor.relocation.method == "boost"
    assert len(actor.motion.segments) == 1
    route = tuple(actor.motion.segments)
    assert sum(part.duration for part in route) == pytest.approx(.45)
    actor.advance_frame(delta)
    assert actor.robot.pos() == goal
    assert not colliding(actor.motion.position, actor.body, actor.world.snapshot())
    assert_restored(actor)


@pytest.mark.parametrize("goal", [QPointF(160, 90), QPointF(160, 600)])
def test_vertical_boost_stays_upright_and_keeps_afterburner(surface, goal):
    _, actor = surface
    assert actor.relocate_to(goal, seconds=.5, style="boost")
    assert actor.relocation.method == "boost"
    actor.advance_frame(.25)
    assert actor.motion_frame.action == "boost" and actor.motion_frame.boost_lean == 0.
    assert actor.robot.transform() == QTransform()
    assert actor.robot.boost_level == 1.
    assert actor.robot.thrust == pytest.approx(2.4)
    assert actor.power.frame == ON
    actor.advance_frame(.25)
    assert actor.robot.pos() == goal
    assert not records(actor, "invisible_relocation")
    assert_restored(actor)


@pytest.mark.parametrize("delta", [.5, 1.])
def test_boost_departure_from_platform_uses_direct_horizontal_cruise(surface, delta):
    host, actor = surface
    platform = QWidget(host)
    platform.setProperty("robotObstacle", True)
    platform.setGeometry(80, 420, 200, 60)
    platform.show()
    actor.place(QPointF(160, 420-actor.FOOT_Y*actor.character_scale))
    goal = QPointF(820, actor.robot.pos().y())
    assert actor.relocate_to(goal, seconds=.5, style="boost")
    route = tuple(actor.motion.segments)
    assert len(route) == 1
    assert route[0].lean == 90. and route[0].end.y == route[0].start.y
    assert any(abs(part.lean) == 90. for part in route)
    actor.advance_frame(delta)
    assert actor.robot.pos() == goal
    assert records(actor, "terminal")[-1]["method"] == "boost"
    assert_restored(actor)


def test_accepted_automatic_moves_have_actual_four_to_one_methods(surface):
    _, actor = surface
    methods = []
    for index in range(10):
        goal = QPointF(820 if index % 2 == 0 else 160, 140 if index % 3 == 0 else 360)
        assert actor.relocate_to(goal, seconds=.3)
        methods.append(actor.relocation.method)
        actor.advance_frame(.4)
        assert actor.robot.pos() == goal
        assert records(actor, "terminal")[-1]["reached"]
        assert_restored(actor)
    assert methods == ["boost"]*4+["teleport"]+["boost"]*4+["teleport"]
    assert actor.relocation.accepted_auto_moves == 10
    assert [event["auto_sequence"] for event in records(actor, "request")] == list(range(1, 11))
    assert len(records(actor, "invisible_relocation")) == 2


def test_many_short_automatic_corrections_walk_without_teleport_debt(surface):
    _, actor = surface
    for index in range(20):
        goal = QPointF(180 if index % 2 == 0 else 160, 360)
        origin = actor.motion.position
        assert actor.relocate_to(goal, seconds=.3)
        assert actor.relocation.method == 'walk'
        actor.advance_frame(.15)
        assert min(origin.x, goal.x()) < actor.motion.position.x < max(origin.x, goal.x())
        actor.advance_frame(.15)
        assert actor.robot.pos() == goal
        assert_restored(actor)
    assert actor.relocation.accepted_auto_long_moves == 0
    assert actor.relocation.accepted_auto_teleports == 0
    assert not records(actor, 'invisible_relocation')
    assert all(row['auto_teleport_eligible'] is False for row in records(actor, 'request'))
    advance_to_auto_teleport(actor)
    assert actor.relocate_to(QPointF(180, 360), seconds=.3)
    assert actor.relocation.method == 'walk'
    actor.advance_frame(.3)
    assert actor.relocation.accepted_auto_long_moves == 4
    assert actor.relocate_to(QPointF(820, 360), seconds=.3)
    assert actor.relocation.method == 'teleport'
    actor.advance_frame(.3)
    assert actor.relocation.accepted_auto_long_moves == 5
    assert actor.relocation.accepted_auto_teleports == 1


@pytest.mark.parametrize('fraction,method', [(.2499, 'walk'), (.25, 'teleport'), (.26, 'teleport')])
def test_automatic_teleport_requires_a_quarter_view_transition(surface, fraction, method):
    _, actor = surface
    advance_to_auto_teleport(actor)
    width = actor.world.snapshot().bounds.width
    goal = QPointF(actor.robot.pos().x() + width*fraction, actor.robot.pos().y())
    assert actor.relocate_to(goal, seconds=.3)
    assert actor.relocation.method == method
    actor.advance_frame(.3)
    assert actor.robot.pos() == goal
    assert_restored(actor)


@pytest.mark.parametrize("style", ["auto", "boost", "teleport"])
@pytest.mark.parametrize("goal,method", [
    (QPointF(300, 360), "walk"), (QPointF(160, 300), "hover"),
    (QPointF(160, 430), "hover"), (QPointF(300, 300), "walk_hover"),
])
def test_short_relocations_use_steps_and_small_vertical_hover_for_every_style(surface, goal, method, style):
    _, actor = surface
    start = actor.motion.position
    assert actor.relocate_to(goal, seconds=.5, style=style)
    assert actor.relocation.method == method
    route = tuple(actor.motion.segments)
    assert sum(part.duration for part in route) == pytest.approx(.5)
    for part in route:
        assert part.start.y == part.end.y if part.action == "walk" else part.start.x == part.end.x
    previous = start
    seen = set()
    for _ in range(50):
        actor.advance_frame(.01)
        frame = actor.motion_frame
        seen.add(frame.action)
        assert frame.action != "boost" and actor.robot.boost_level == 0.
        assert actor.power.frame == ON and actor.relocation.destination_flare is None
        assert 0. <= actor.robot.thrust <= .35
        if frame.action == "walk":
            assert not frame.airborne and frame.position.y == start.y
        elif frame.action == "hover":
            assert frame.airborne and frame.position.x == goal.x()
            assert actor.robot.jet_vector == QPointF(0, 1)
            assert actor.robot.transform() == QTransform()
        assert math.hypot(frame.position.x-previous.x, frame.position.y-previous.y) < 12.
        previous = frame.position
    assert ("walk" in seen) == ("walk" in method)
    assert ("hover" in seen) == ("hover" in method)
    assert actor.robot.pos() == goal and actor.relocation.phase == "reached"
    assert not records(actor, "invisible_relocation")
    assert_restored(actor)


@pytest.mark.parametrize("vertical", [-1., 1.])
def test_short_vertical_leg_after_walk_keeps_hover_exhaust_down(surface, vertical):
    _, actor = surface
    assert actor.relocate_to(QPointF(360, 360+vertical), seconds=.5)
    walk, hover = actor.motion.segments
    actor.advance_frame(walk.duration+hover.duration*.25)
    assert actor.motion_frame.action == "hover"
    assert abs(actor.motion_frame.acceleration.y) > 440.
    assert actor.robot.jet_vector == QPointF(0, 1)
    assert actor.robot.thrust == .35 and actor.robot.boost_level == 0.
    actor.advance_frame(.5)
    assert_restored(actor)


@pytest.mark.parametrize("fraction,method", [(.2499, "hover"), (.25, "boost")])
def test_vertical_threshold_uses_visible_height(surface, fraction, method):
    _, actor = surface
    height = actor.world.snapshot().bounds.height
    goal = QPointF(160, 360-height*fraction)
    assert actor.relocate_to(goal, seconds=.5, style="boost")
    assert actor.relocation.method == method
    actor.advance_frame(.7)
    assert actor.robot.pos() == goal
    assert_restored(actor)


def test_movement_setting_applies_to_next_relocation_without_replanning_current(surface):
    _, actor = surface
    goal = QPointF(300, 360)
    assert actor.movement_settings.minimum_flight_fraction == .25
    assert actor.relocate_to(goal, seconds=.5)
    actor.advance_frame(.1)
    actor.movement_settings = MovementSettings(minimum_flight_fraction=.1)
    assert actor.relocation.method == "walk"
    actor.advance_frame(.4)
    assert actor.robot.pos() == goal
    assert actor.relocate_to(QPointF(160, 360), seconds=.5)
    assert actor.relocation.method == "boost"
    assert records(actor, "request")[-1]["minimum_flight_fraction"] == .1
    actor.advance_frame(.5)
    assert_restored(actor)


@pytest.mark.parametrize("value", [0., -1., 1.01, math.inf, math.nan, True, "0.25"])
def test_movement_setting_rejects_invalid_threshold(value):
    with pytest.raises(ValueError):
        MovementSettings(minimum_flight_fraction=value)


def test_short_relocation_cancel_keeps_current_position_and_no_late_hover(surface):
    _, actor = surface
    assert actor.relocate_to(QPointF(300, 300), seconds=.5)
    actor.advance_frame(.1)
    stopped = actor.motion.position
    assert actor.relocation.cancel()
    actor.advance_frame(.8)
    assert actor.motion.position == stopped
    assert actor.relocation.phase == "cancelled"
    assert_restored(actor)


@pytest.mark.parametrize("style", ["auto", "boost"])
def test_sealed_corridor_is_crossed_without_switching_to_teleport(surface, style):
    host, actor = surface
    wall = QWidget(host)
    wall.setProperty("robotObstacle", True)
    wall.setGeometry(450, 0, 40, 700)
    wall.show()
    assert actor.relocate_to(QPointF(820, 360), seconds=.45, style=style)
    assert actor.relocation.method == "boost"
    actor.advance_frame(.45)
    assert actor.robot.pos() == QPointF(820, 360)
    assert not records(actor, "invisible_relocation")
    assert actor.relocation.accepted_auto_moves == (style == "auto")
    assert_restored(actor)


def test_new_flight_obstacle_does_not_cancel_or_extend_budget(surface):
    host, actor = surface
    goal = QPointF(820, 360)
    assert actor.relocate_to(goal, seconds=.5)
    actor.advance_frame(.1)
    before = actor.motion.position
    wall = QWidget(host)
    wall.setProperty("robotObstacle", True)
    wall.setGeometry(600, 0, 40, 700)
    wall.show()
    actor.advance_frame(.1)
    assert actor.relocation.phase == "boost"
    assert actor.motion.position.x > before.x
    actor.advance_frame(.3)
    assert actor.robot.pos() == goal
    assert actor.relocation.elapsed == pytest.approx(.5)
    assert not records(actor, "interrupted")
    assert not records(actor, "invisible_relocation")
    assert_restored(actor)


def test_outside_destination_rejection_preserves_automatic_quota(surface):
    _, actor = surface
    assert not actor.relocate_to(QPointF(1200, 360), seconds=.3)
    assert actor.relocation.accepted_auto_moves == 0
    assert records(actor, "rejected")[-1]["reason"] == "destination_outside_view"
    advance_to_auto_teleport(actor)
    assert actor.relocate_to(QPointF(820, 360), seconds=.3, style="boost")
    actor.advance_frame(.3)
    assert actor.relocation.accepted_auto_moves == 4
    assert actor.relocate_to(QPointF(160, 360), seconds=.3)
    assert actor.relocation.method == "teleport"
    actor.advance_frame(.3)
    assert actor.relocation.accepted_auto_moves == 5
    assert_restored(actor)


def test_explicit_methods_do_not_consume_automatic_quota(surface):
    _, actor = surface
    for style, goal in (("boost", QPointF(820, 360)), ("teleport", QPointF(160, 360))):
        assert actor.relocate_to(goal, seconds=.3, style=style)
        actor.advance_frame(.3)
        assert actor.relocation.accepted_auto_moves == 0
    assert actor.relocate_to(QPointF(820, 140), seconds=.3)
    assert actor.relocation.method == "boost"
    actor.advance_frame(.3)
    assert actor.relocation.accepted_auto_moves == 1
    assert_restored(actor)


def test_obstacle_behind_completed_flight_does_not_cancel_remaining_sweep(surface):
    host, actor = surface
    assert actor.relocate_to(QPointF(820, 360), seconds=.5, style="boost")
    actor.advance_frame(.3)
    assert actor.motion.position.x > 600
    wall = QWidget(host)
    wall.setProperty("robotObstacle", True)
    wall.setGeometry(220, 0, 40, 700)
    wall.show()
    actor.advance_frame(.2)
    assert actor.robot.pos() == QPointF(820, 360)
    assert actor.relocation.phase == "reached"
    assert_restored(actor)


def test_auto_recovers_origin_outside_zoomed_view_and_repays_teleport_quota(surface):
    _, actor = surface
    actor.place(QPointF(820, 360))
    actor.setTransform(QTransform().scale(2., 2.))
    assert actor.relocate_to(QPointF(200, 140), seconds=.3)
    assert actor.relocation.method == "teleport"
    assert records(actor, "request")[-1]["reason"] == "origin_outside_view"
    actor.advance_frame(.3)
    assert actor.robot.pos() == QPointF(200, 140)
    assert actor.relocation.accepted_auto_moves == actor.relocation.accepted_auto_teleports == 1
    methods = ["teleport"]
    for index in range(9):
        goal = QPointF(160 if index % 2 == 0 else 200, 140)
        assert actor.relocate_to(goal, seconds=.3)
        methods.append(actor.relocation.method)
        actor.advance_frame(.3)
        assert actor.robot.pos() == goal
        assert_restored(actor)
    assert methods == ["teleport"]+["walk"]*9
    assert actor.relocation.accepted_auto_moves == 10
    assert actor.relocation.accepted_auto_long_moves == 1
    assert actor.relocation.accepted_auto_teleports == 1
    methods = []
    for index in range(9):
        goal = QPointF(400 if index % 2 == 0 else 160, 140)
        assert actor.relocate_to(goal, seconds=.3)
        methods.append(actor.relocation.method)
        actor.advance_frame(.3)
        assert actor.robot.pos() == goal
        assert_restored(actor)
    assert methods == ['boost']*8+['teleport']
    assert actor.relocation.accepted_auto_long_moves == 10
    assert actor.relocation.accepted_auto_teleports == 2


def test_explicit_boost_outside_view_rejects_without_crt_recovery(surface):
    _, actor = surface
    actor.place(QPointF(820, 360))
    actor.setTransform(QTransform().scale(2., 2.))
    start = actor.motion.position
    assert not actor.relocate_to(QPointF(200, 140), seconds=.3, style="boost")
    assert actor.relocation.phase == "rejected"
    assert actor.relocation.method == "boost"
    assert actor.motion.position == start
    assert not records(actor, "request")
    assert actor.relocation.destination_flare is None
    assert actor.relocation.accepted_auto_moves == actor.relocation.accepted_auto_teleports == 0


@pytest.mark.parametrize("style", ["boost", "teleport"])
def test_obstructed_destination_is_exact_and_does_not_snap_on_idle(surface, style):
    host, actor = surface
    wall = QWidget(host)
    wall.setProperty("robotObstacle", True)
    wall.setGeometry(770, 240, 100, 220)
    wall.show()
    goal = QPointF(820, 360)
    assert actor.relocate_to(goal, seconds=.45, style=style)
    actor.advance_frame(.45)
    assert actor.robot.pos() == goal
    assert actor.relocation.phase == "reached"
    actor.advance_frame(0.)
    assert actor.robot.pos() == goal
    assert_restored(actor)


def advance_to_auto_teleport(actor):
    """Reach four distant slots through accepted public commands."""
    for index in range(4):
        assert actor.relocate_to(QPointF(820 if index % 2 == 0 else 160, 360), seconds=.2)
        actor.advance_frame(.2)
    assert actor.relocation.accepted_auto_long_moves == 4


def start_fast_approach(host, actor, *, teleport=False):
    if teleport:
        advance_to_auto_teleport(actor)
    target = QPushButton("Protected target", host)
    target.setGeometry(650, 250, 100, 36)
    target.show()
    avoid = QWidget(host)
    avoid.setGeometry(50, 50, 70, 30)
    avoid.show()
    region = [QRectF(target.rect())]
    result = actor.approach_and_point(target, avoid=(avoid,),
        region=lambda: QRectF(region[0]), travel_seconds=.45)
    assert result.accepted, result
    assert actor.relocation.method == ("teleport" if teleport else "boost")
    return target, avoid, region


def reach_point_ready(actor):
    elapsed = 0.
    while elapsed < 1.1-1e-9:
        actor.advance_frame(.02)
        elapsed += .02
        if actor.approach_state.point_ready:
            return elapsed
        assert actor.approach_state.outcome is None, actor.approach_state
    pytest.fail(f"Fast approach missed 1.1s budget: {actor.approach_state}")


def test_fast_approach_is_point_ready_by_one_point_one_seconds_without_widget_edits(surface):
    host, actor = surface
    target, avoid, _ = start_fast_approach(host, actor)
    geometry = target.geometry(), avoid.geometry()
    clicked = []
    target.clicked.connect(lambda: clicked.append(True))
    assert reach_point_ready(actor) <= 1.1
    assert actor.robot.scale() == actor.character_scale
    assert actor.robot.transform() == QTransform()
    assert actor.robot.boost_level == 0.
    tip = actor.robot.finger_tip(actor.point_side)
    point = actor.target_snapshot.point
    assert math.hypot(tip.x()-point.x(), tip.y()-point.y()) < .05
    assert (target.geometry(), avoid.geometry()) == geometry
    assert not clicked
    assert not colliding(actor.motion.position, actor.body, actor.world.snapshot())


@pytest.mark.parametrize("phase", ["boost", "disappearing", "appearing", "ready"])
@pytest.mark.parametrize("change", ["target", "avoid", "region", "view"])
def test_fast_approach_geometry_guard_survives_travel_phases(surface, phase, change):
    host, actor = surface
    target, avoid, region = start_fast_approach(host, actor, teleport=phase in {"disappearing", "appearing"})
    if phase == "ready":
        reach_point_ready(actor)
    else:
        actor.advance_frame(.08 if phase in {"boost", "disappearing"} else .23)
        assert actor.relocation.phase == phase
    stopped = actor.motion.position
    if change == "target":
        target.move(target.x()+5, target.y())
    elif change == "avoid":
        avoid.move(avoid.x()+5, avoid.y())
    elif change == "region":
        region[0].setWidth(region[0].width()-5)
    else:
        actor.setTransform(QTransform().scale(1.05, 1.05))
    actor.advance_frame(0.)
    assert actor.approach_state.phase == "cancelled"
    assert actor.approach_state.outcome == "geometry_changed"
    assert actor.point_target is None
    assert_restored(actor)
    actor.advance_frame(1.)
    assert actor.motion.position == stopped
    assert not actor.approach_state.point_ready


@pytest.mark.parametrize("guard_phase", ["boost", "disappearing", "appearing", "reached"])
def test_fast_approach_region_resolves_once_per_frame_and_preserves_guard(surface, guard_phase):
    from screph_character.presentation.targets import WidgetTarget

    host, actor = surface
    teleport = guard_phase in {"disappearing", "appearing"}
    if teleport:
        advance_to_auto_teleport(actor)
    target = QPushButton("Counted region target", host)
    target.setGeometry(650, 250, 100, 36)
    target.show()
    region = [QRectF(target.rect())]
    calls = []

    def resolve_region():
        calls.append(QRectF(region[0]))
        return QRectF(region[0])

    result = actor.approach_and_point(target, region=resolve_region, travel_seconds=.45)
    assert result.accepted, result
    assert isinstance(actor.point_target, WidgetTarget)
    assert actor.relocation.method == ("teleport" if teleport else "boost")
    assert calls  # Command setup has already resolved the live QWidget region.
    phases = ((.08, "disappearing"), (.15, "appearing"), (.23, "reached")) if teleport else ((.08, "boost"), (.38, "reached"))
    for seconds, phase in phases:
        before = len(calls)
        actor.advance_frame(seconds)
        assert len(calls) == before+1, phase
        assert actor.relocation.phase == phase
        assert actor.approach.active
        assert actor.approach_state.outcome in {None, "ready"}
        if phase == "reached":
            assert actor.power.powered
            assert actor.approach_state.phase in {"settling", "ready"}
        if phase == guard_phase:
            break

    stopped = actor.motion.position
    region[0].setWidth(region[0].width()-5)
    before = len(calls)
    actor.advance_frame(0.)
    assert len(calls) == before+1
    assert actor.approach_state.phase == "cancelled"
    assert actor.approach_state.outcome == "geometry_changed"
    assert actor.point_target is None
    assert_restored(actor)
    actor.advance_frame(1.)
    assert actor.motion.position == stopped
    assert len(calls) == before+1
