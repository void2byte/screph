"""Free travel consumes local contact snapshots without changing its timing."""
import pytest

from screph_character.robot_interactions import Body, MotionEngine, Obstacle, Point, Rect, World
from screph_character.robot_interactions.geometry import body_rect


BODY = Body(40, 80)
BOUNDS = Rect(0, 0, 1000, 700)
CLEAR = World(BOUNDS, (), 1)


def names(engine):
    return [event["action"] for event in engine.drain_events()]


def test_boost_queries_only_actual_microstep_sweeps_and_brushes_once_per_pass():
    wall = Obstacle("wall", Rect(480, 0, 520, 700))
    engine = MotionEngine(BODY, Point(100, 400))
    queries = []

    def nearby(start, end, body):
        assert start == engine.position
        queries.append((start, end))
        a, b = body_rect(start, body), body_rect(end, body)
        sweep = Rect(min(a.left, b.left), min(a.top, b.top),
                     max(a.right, b.right), max(a.bottom, b.bottom))
        return World(BOUNDS, (wall,) if sweep.intersects(wall.rect) else (), 2)

    for goal in (Point(900, 400), Point(100, 400)):
        engine.request_boost(goal, CLEAR, duration=.5)
        for _ in range(25):
            frame = engine.advance(.02, CLEAR, nearby_world=nearby)
            assert frame.action in {"boost", "idle"}
            assert not engine.reaction and not engine.blocked
        events = engine.drain_events()
        assert [(e["action"], e["obstacle"]) for e in events] == [
            ("boost", ""), ("brush", "wall"), ("arrived", "")]
        assert engine.position == goal and engine.reached
    assert all(abs(end.x-start.x) < 65 for start, end in queries)
    assert all(start.y == end.y == 400 for start, end in queries)
    assert len(queries) == 100  # Start position and actual sweep, every frame.
    assert engine.clock == pytest.approx(1.)


def test_wall_moving_into_body_midboost_never_snaps_replans_or_delays():
    engine = MotionEngine(BODY, Point(100, 400))
    goal = Point(900, 400)
    engine.request_boost(goal, CLEAR, duration=.5)
    engine.advance(.1, CLEAR)
    before = engine.position
    wall = Obstacle("moving", body_rect(before, BODY))
    changed = World(BOUNDS, (wall,), 2)
    engine.advance(.1, changed)
    assert engine.position.x > before.x
    assert engine.frame.action == "boost" and not engine.reaction
    engine.advance(.9, changed)
    assert engine.position == goal and engine.reached and not engine.busy
    assert engine.clock == pytest.approx(.5)
    assert names(engine) == ["boost", "brush", "arrived"]


def test_boost_ignores_press_reactions_and_stop_prevents_late_arrival():
    wall = Obstacle("wall", Rect(400, 0, 600, 700))
    world = World(BOUNDS, (wall,), 1)
    engine = MotionEngine(BODY, Point(100, 400))
    engine.request_boost(Point(900, 400), world, duration=.5)
    engine.advance(.25, world)
    engine.notify_press("wall", world)
    assert engine.frame.action == "boost" and not engine.reaction
    stopped = engine.position
    engine.stop()
    engine.advance(.9, world)
    assert engine.position == stopped and not engine.busy
    assert names(engine) == ["boost", "brush"]


def test_free_arrival_overlap_is_stable_but_moving_widget_reactivates_ground_contact():
    goal = Point(800, 400)
    wall = Obstacle("wall", Rect(770, 300, 850, 450))
    world = World(BOUNDS, (wall,), 2)
    engine = MotionEngine(BODY, Point(100, 400))
    engine.request_boost(goal, world, duration=.3)
    engine.advance(.6, world)
    engine.drain_events()
    engine.advance(.02, world)
    assert engine.position == goal and names(engine) == []
    moved = World(BOUNDS, (Obstacle("wall", Rect(775, 300, 855, 450)),), 3)
    engine.advance(0., moved)
    assert engine.position != goal and engine.frame.action == "bump"
    assert names(engine) == ["bump"]


def test_teleport_queries_destination_contacts_without_sweeping_the_path():
    goal = Point(800, 400)
    origin = Point(100, 400)
    destination = Obstacle("destination", Rect(770, 300, 850, 450))
    engine = MotionEngine(BODY, origin)
    engine.place(goal, CLEAR, allow_overlap=True)
    queries = []

    def nearby(start, end, body):
        queries.append((start, end))
        return World(BOUNDS, (destination,), 2)

    engine.advance(0., CLEAR, nearby_world=nearby)
    assert queries == [(goal, goal)]
    assert engine.position == goal and names(engine) == ["brush"]
    engine.advance(.02, CLEAR, nearby_world=nearby)
    assert engine.position == goal and names(engine) == []


def test_idle_and_walk_refresh_nearby_geometry_and_keep_ordinary_reactions():
    engine = MotionEngine(BODY, Point(100, 400))
    popup = Obstacle("popup", Rect(95, 350, 125, 395))
    queries = []

    def popup_nearby(start, end, body):
        queries.append((start, end))
        return World(BOUNDS, (popup,), 2)

    engine.advance(0., CLEAR, nearby_world=popup_nearby)
    assert queries == [(Point(100, 400), Point(100, 400))]
    assert names(engine) == ["bump"]

    engine.place(Point(100, 400), CLEAR)
    engine.request_move(Point(900, 400), CLEAR, speed=200)
    queries.clear()

    def clear_nearby(start, end, body):
        queries.append((start, end))
        return CLEAR

    engine.advance(.1, CLEAR, nearby_world=clear_nearby)
    assert queries[0] == (Point(100, 400), Point(100, 400))
    assert len(queries) == 6
    assert all(abs(end.x-start.x) <= 4.01 for start, end in queries)


def test_nearby_threshold_discovery_retains_step_over_without_global_revision_change():
    threshold = Obstacle("threshold", Rect(260, 388, 300, 400))
    engine = MotionEngine(BODY, Point(100, 400))
    engine.request_move(Point(900, 400), CLEAR, speed=200)

    def nearby(start, end, body):
        a, b = body_rect(start, body), body_rect(end, body)
        region = Rect(min(a.left, b.left), min(a.top, b.top),
                      max(a.right, b.right), max(a.bottom, b.bottom)).expanded(body.width*2)
        return World(BOUNDS, (threshold,) if region.intersects(threshold.rect) else (), 1)

    for _ in range(350):
        engine.advance(.02, CLEAR, nearby_world=nearby)
        if not engine.busy:
            break
    actions = names(engine)
    assert engine.reached and engine.position == Point(900, 400)
    assert "step_over" in actions
    assert not {"brake", "bump", "stumble", "head_bump"}.intersection(actions)


def test_far_geometry_revision_does_not_replan_the_unchanged_local_walk():
    engine = MotionEngine(BODY, Point(100, 400))
    engine.request_move(Point(900, 400), CLEAR, speed=200)
    engine.advance(.1, CLEAR)
    part = engine.segments[0]
    engine.drain_events()
    engine.advance(.02, World(BOUNDS, (), 999))
    assert engine.segments[0] is part
    assert names(engine) == []
    assert engine.position == Point(124, 400)


def test_ordinary_jetpack_uses_local_actual_sweeps_and_ignores_press_reactions():
    wall = Obstacle("wall", Rect(0, 310, 1000, 340))
    engine = MotionEngine(BODY, Point(500, 600))
    engine.request_move(Point(500, 120), CLEAR, speed=200)
    queries = []

    def nearby(start, end, body):
        assert start == engine.position
        queries.append((start, end))
        a, b = body_rect(start, body), body_rect(end, body)
        sweep = Rect(min(a.left, b.left), min(a.top, b.top),
                     max(a.right, b.right), max(a.bottom, b.bottom))
        return World(BOUNDS, (wall,) if sweep.intersects(wall.rect) else (), 1)

    for _ in range(350):
        engine.advance(.02, CLEAR, nearby_world=nearby)
        if engine.busy:
            engine.notify_press("wall", World(BOUNDS, (wall,), 1))
            assert not engine.reaction
        else:
            break
    assert engine.reached and engine.position == Point(500, 120)
    assert all(start.x == end.x == 500 for start, end in queries)
    assert all(abs(end.y-start.y) <= 4.01 for start, end in queries)
    assert names(engine) == ["walk", "brush", "arrived"]


def test_ordinary_jetpack_stays_in_resized_view_and_clamps_its_endpoint():
    engine = MotionEngine(BODY, Point(500, 600))
    engine.request_move(Point(500, 120), CLEAR, speed=200)
    engine.advance(.2, CLEAR)
    smaller = World(Rect(0, 150, 1000, 700), (), 2)
    for _ in range(350):
        frame = engine.advance(.02, smaller)
        assert frame.position.y >= smaller.bounds.top+BODY.height
        if not engine.busy:
            break
    assert engine.reached and engine.position == Point(500, 230)
    assert "goal_adjusted" in names(engine)


def test_shared_jetpack_predicate_preserves_explicit_jump_and_crouched_ground_intent():
    engine = MotionEngine(BODY, Point(100, 300))
    assert engine.uses_jetpack(Point(500, 150))
    assert not engine.uses_jetpack(Point(500, 300))
    assert not engine.uses_jetpack(Point(500, 150), prefer_jump=True)
    roof = World(BOUNDS, (Obstacle("roof", Rect(275, 215, 350, 250)),), 1)
    engine.request_move(Point(540, 300), roof, speed=200)
    for _ in range(250):
        frame = engine.advance(.02, roof)
        if frame.crouched and frame.position.x > 290:
            break
    assert frame.crouched
    assert not engine.uses_jetpack(Point(500, 150))
