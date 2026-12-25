"""Direct jetpack travel, inertial articulation and separate ground contracts."""
import math

import pytest

from screph_character.robot_flight import exhaust_vector, flight_pose
from screph_character.robot_interactions import Body, MotionEngine, MotionFrame, Obstacle, Point, Rect, World
from screph_character.robot_interactions.geometry import colliding, inside


BODY = Body(116/3, 220/3)
WORLD = World(Rect(0, 0, 800, 650), ())


def frames_for(start, goal, model=WORLD):
    engine = MotionEngine(BODY, start)
    engine.request_move(goal, model, speed=120)
    frames = [engine.frame]
    for _ in range(1500):
        frames.append(engine.advance(.01, model))
        assert inside(engine.position, BODY, model.bounds)
        assert not colliding(engine.position, BODY, model)
        if not engine.busy:
            return engine, frames
    raise AssertionError("Flight did not complete")


@pytest.mark.parametrize("start,goal", [(Point(300, 520), Point(400, 220)),
                                       (Point(400, 220), Point(300, 520))])
def test_flight_accelerates_brakes_and_arrives_without_overshoot(start, goal):
    engine, frames = frames_for(start, goal)
    phases = {frame.flight_phase for frame in frames}
    assert {"ignite", "accelerate", "cruise", "brake", "settle", "hover"} <= phases
    assert engine.reached and not engine.busy and engine.position == goal
    assert engine.frame.airborne and engine.frame.flight_phase == "hover"
    assert engine.frame.velocity == engine.frame.acceleration == Point(0., 0.)
    sign = 1 if goal.y > start.y else -1
    assert all(sign*(b.position.y-a.position.y) >= -1e-8
               for a, b in zip(frames, frames[1:]))
    assert all(min(start.y, goal.y) <= f.position.y <= max(start.y, goal.y) for f in frames)
    accelerating = max((f for f in frames if f.flight_phase == "accelerate"),
                       key=lambda f: abs(f.acceleration.y))
    braking = max((f for f in frames if f.flight_phase == "brake"),
                  key=lambda f: abs(f.acceleration.y))
    assert accelerating.acceleration.y*sign > 0
    assert braking.acceleration.y*sign < 0
    assert accelerating.velocity.y*sign > 0 and braking.velocity.y*sign > 0
    for sample in (accelerating, braking):
        index = frames.index(sample)
        measured = (frames[index+1].position.y-2*sample.position.y
                    +frames[index-1].position.y)/.01**2
        assert measured == pytest.approx(sample.acceleration.y, rel=.01, abs=.05)
    cruise = next(f for f in frames if f.flight_phase == "cruise")
    assert math.hypot(cruise.velocity.x, cruise.velocity.y) == pytest.approx(120)
    # Compare actual cartesian arms/feet; flexing angle alone does not prove
    # that a limb rises or trails below its attachment in screen coordinates.
    def endpoints(frame):
        angles = flight_pose(frame, 0).angles
        return [32*math.sin(math.radians(angles[side+"a"]))
                +40*math.sin(math.radians(angles[side+"a"]+angles[side+"f"]))
                for side in ("l", "r")], [
                36*math.sin(math.radians(angles[side+"l"]))
                +38*math.sin(math.radians(angles[side+"l"]+angles[side+"k"]))
                for side in ("l", "r")]
    arms_accel, legs_accel = endpoints(accelerating)
    arms_brake, legs_brake = endpoints(braking)
    assert all((a-b)*sign < -10 for a, b in zip(arms_accel, arms_brake))
    assert all((a-b)*sign < -10 for a, b in zip(legs_accel, legs_brake))
    # Every arrival event occurs after the settling frame has been visible.
    arrived = next(event for event in engine.drain_events() if event["action"] == "arrived")
    assert arrived["time"] >= next(i*.01 for i, f in enumerate(frames)
                                   if f.flight_phase == "settle")+.12
    engine.stop()
    assert not engine.frame.airborne and engine.frame.thrust == 0


def test_vertical_jetpack_crosses_solids_directly_with_eased_motion(monkeypatch):
    import screph_character.robot_interactions.engine as engine_module

    monkeypatch.setattr(engine_module, "plan_route",
                        lambda *a, **k: pytest.fail("Jetpack invoked the ground planner"))
    model = World(WORLD.bounds, (Obstacle("panel", Rect(240, 210, 370, 400)),))
    engine = MotionEngine(BODY, Point(300, 560))
    engine.request_move(Point(300, 120), model, speed=120)
    assert len(engine.segments) == 1 and engine.frame.airborne
    frames = []
    for _ in range(800):
        frame = engine.advance(.01, model)
        frames.append(frame)
        assert frame.position.x == 300
        assert not engine.reaction
        if not engine.busy:
            break
    assert engine.reached and engine.position == Point(300, 120)
    assert any(colliding(frame.position, BODY, model) for frame in frames)
    assert {"ignite", "accelerate", "cruise", "brake", "settle", "hover"} <= {
        frame.flight_phase for frame in frames}
    assert max(abs(frame.velocity.y) for frame in frames) == pytest.approx(120)
    events = engine.drain_events()
    assert [(event["action"], event["obstacle"]) for event in events] == [
        ("walk", ""), ("brush", "panel"), ("arrived", "")]


def test_new_nearby_obstacle_brushes_flight_without_braking_or_replanning():
    engine = MotionEngine(BODY, Point(300, 560))
    engine.request_move(Point(300, 120), WORLD, speed=120)
    while engine.position.y > 420:
        engine.advance(.02, WORLD)
    solid = Obstacle("new-panel", Rect(250, 315, 350, 335))
    changed = World(WORLD.bounds, (solid,), revision=1)
    part, elapsed = engine.segments[0], engine.elapsed
    engine.advance(.02, changed)
    assert engine.segments[0] is part and engine.elapsed == pytest.approx(elapsed+.02)
    assert engine.frame.action == "walk" and engine.frame.airborne
    assert not engine.reaction
    for _ in range(800):
        engine.advance(.02, changed)
        assert not engine.reaction
        if not engine.busy:
            break
    assert engine.reached and engine.position == Point(300, 120)
    assert [(event["action"], event["obstacle"]) for event in engine.drain_events()] == [
        ("walk", ""), ("brush", "new-panel"), ("arrived", "")]


def test_far_property_revision_has_no_effect_on_ordinary_jetpack_segment():
    engine = MotionEngine(BODY, Point(300, 560))
    engine.request_move(Point(300, 120), WORLD, speed=120)
    engine.advance(.2, WORLD)
    part, elapsed = engine.segments[0], engine.elapsed
    engine.drain_events()
    far = World(WORLD.bounds, (Obstacle("far", Rect(650, 30, 730, 80)),), 999)
    engine.advance(.02, far)
    assert engine.segments[0] is part and engine.elapsed == pytest.approx(elapsed+.02)
    assert engine.drain_events() == []


def test_stopping_ordinary_jetpack_keeps_cancelled_position_and_releases_thrust():
    engine = MotionEngine(BODY, Point(300, 560))
    engine.request_move(Point(300, 120), WORLD, speed=120)
    engine.advance(.2, WORLD)
    point = engine.position
    engine.stop()
    engine.advance(.2, WORLD)
    assert engine.position == point and not engine.busy
    assert not engine.frame.airborne and engine.frame.thrust == 0.


def test_small_grounded_motion_and_explicit_hop_keep_existing_actions():
    for goal, jump in ((Point(500, 504), False), (Point(500, 500), True)):
        engine = MotionEngine(BODY, Point(100, 500))
        engine.request_move(goal, WORLD, prefer_jump=jump)
        assert not engine.frame.airborne
        assert engine.frame.action == ("hop_over" if jump else "walk")


def test_arrival_at_exact_support_does_not_hover():
    engine, _ = frames_for(Point(300, 200), Point(300, WORLD.bounds.bottom))
    assert engine.reached and not engine.frame.airborne
    support = World(WORLD.bounds, (Obstacle("support", Rect(250, 420, 350, 460)),))
    engine, _ = frames_for(Point(300, 180), Point(300, 420), support)
    assert engine.reached and not engine.frame.airborne


def test_exhaust_opposes_horizontal_thrust_and_supports_hover():
    hover = MotionFrame(Point(0, 0), airborne=True, flight_phase="hover", thrust=.35)
    assert exhaust_vector(hover) == Point(0., 1.)
    frame = MotionFrame(Point(0, 0), airborne=True, acceleration=Point(220, -220))
    vector = exhaust_vector(frame)
    assert vector.x < 0 and vector.y > 0
    assert math.hypot(vector.x, vector.y) == pytest.approx(1.)


def test_short_fast_vertical_route_keeps_bounded_acceleration_and_downward_exhaust():
    engine = MotionEngine(BODY, Point(300, 300))
    engine.request_move(Point(300, 326), WORLD, speed=1000)
    frames = []
    for _ in range(300):
        frame = engine.advance(.01, WORLD)
        frames.append(frame)
        assert math.hypot(frame.acceleration.x, frame.acceleration.y) <= 360.00001
        assert exhaust_vector(frame).y > 0
        if not engine.busy:
            break
    assert engine.reached and engine.position == Point(300, 326)
    assert any(f.acceleration.y > 0 for f in frames)
    assert any(f.acceleration.y < 0 for f in frames)
    assert all(f.flight_phase == "hover" and f.thrust <= .35 for f in frames)


@pytest.mark.parametrize("goal", [Point(400, 200), Point(400, 400)])
def test_short_ordinary_diagonal_trip_walks_then_hovers_vertically(goal):
    start = Point(300, 300)
    engine, frames = frames_for(start, goal)
    assert any(frame.action == "walk" and not frame.airborne for frame in frames)
    assert any(frame.action == "hover" and frame.airborne for frame in frames)
    for frame in frames:
        assert frame.thrust <= .35
        if frame.airborne:
            assert frame.position.x == goal.x
            assert frame.velocity.x == 0
            assert exhaust_vector(frame) == Point(0., 1.)
        else:
            assert frame.position.y == start.y
    assert engine.reached
