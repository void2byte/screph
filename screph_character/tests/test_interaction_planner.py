"""Behavioral collision/path tests for the desktop robot."""

import random

import pytest

from screph_character.robot_interactions.geometry import (Body, Obstacle, Point, Rect, World,
                                         body_rect, colliding, inside, swept_hit)
from screph_character.robot_interactions.planner import Segment, plan_route


BODY = Body(20, 40)
BOUNDS = Rect(0, 0, 600, 300)
START, GOAL = Point(60, 220), Point(500, 220)


def world(*obstacles):
    return World(BOUNDS, tuple(obstacles), revision=7)


def assert_safe(plan, model, body=BODY, start=START):
    assert not plan.blocked
    previous = start
    for segment in plan.segments:
        assert segment.start == previous
        assert segment.duration > 0
        assert segment.action in {"walk", "detour", "step_over", "hop_over", "duck_under"}
        # Full-height endpoints prove that changing posture at a segment seam
        # cannot raise the head inside a ceiling or adjacent control.
        assert not colliding(segment.start, body, model)
        assert not colliding(segment.end, body, model)
        crouched = segment.action == "duck_under"
        for tick in range(401):
            point = segment.position(tick / 400)
            assert inside(point, body, model.bounds, crouched=crouched)
            assert not colliding(point, body, model, crouched=crouched), (segment, point)
        if not segment.lift:
            assert swept_hit(segment.start, segment.end, body, model,
                             crouched=crouched) is None
        previous = segment.end
    assert previous == plan.goal


def test_free_route_is_one_exact_walk():
    model = world()
    plan = plan_route(START, GOAL, BODY, model)
    assert [segment.action for segment in plan.segments] == ["walk"]
    assert plan.goal == GOAL
    assert not plan.clamped
    assert_safe(plan, model)


def test_explicit_free_jump_has_safe_positive_lift():
    model = world()
    plan = plan_route(START, GOAL, BODY, model, prefer_jump=True)
    assert len(plan.segments) == 1
    assert plan.segments[0].action == "hop_over"
    assert plan.segments[0].lift == pytest.approx(BODY.height * .35)
    assert_safe(plan, model)


@pytest.mark.parametrize("top,expected", [(174, "hop_over"), (180, "walk")])
def test_explicit_free_jump_respects_low_height_clearance(top, expected):
    model = World(Rect(0, top, 600, 300), ())
    plan = plan_route(START, GOAL, BODY, model, prefer_jump=True)
    assert plan.segments[0].action == expected
    if expected == "hop_over":
        assert 0 < plan.segments[0].lift < BODY.height * .35
    assert_safe(plan, model)


@pytest.mark.parametrize("top,expected", [(212, "step_over"), (194, "hop_over")])
def test_low_and_medium_control_crossings(top, expected):
    model = world(Obstacle("button", Rect(230, top, 250, 245)))
    plan = plan_route(START, GOAL, BODY, model)
    assert expected in [segment.action for segment in plan.segments]
    action = next(s for s in plan.segments if s.action == expected)
    assert action.obstacle_key == "button"
    assert action.lift > 0
    assert action.position(.5).y < action.start.y
    assert_safe(plan, model)


def test_prefer_jump_turns_small_step_into_hop():
    model = world(Obstacle("button", Rect(230, 212, 250, 245)))
    plan = plan_route(START, GOAL, BODY, model, prefer_jump=True)
    assert "hop_over" in [s.action for s in plan.segments]
    assert [s.action for s in plan.segments].count("hop_over") == 1
    assert plan.segments[-1].action == "walk"
    assert_safe(plan, model)


def test_overhead_control_uses_duck_with_safe_posture_transitions():
    model = world(Obstacle("toolbar", Rect(230, 160, 280, 190)))
    plan = plan_route(START, GOAL, BODY, model)
    assert [s.action for s in plan.segments] == ["walk", "duck_under", "walk"]
    assert_safe(plan, model)


def test_passage_lower_solid_prevents_duck():
    model = world(Obstacle("toolbar", Rect(230, 160, 280, 190)),
                  Obstacle("button", Rect(230, 214, 280, 230)))
    plan = plan_route(START, GOAL, BODY, model)
    assert "duck_under" not in [s.action for s in plan.segments]
    assert "detour" in [s.action for s in plan.segments]
    assert_safe(plan, model)


def test_tall_wide_control_gets_ordinary_detour():
    model = world(Obstacle("panel", Rect(220, 80, 330, 280)))
    plan = plan_route(START, GOAL, BODY, model)
    assert len(plan.segments) >= 2
    assert all(s.action == "detour" for s in plan.segments)
    assert_safe(plan, model)


def test_wall_is_blocked_without_fake_goal_segment():
    model = world(Obstacle("wall", Rect(280, 0, 320, 300)))
    plan = plan_route(START, GOAL, BODY, model)
    assert plan.blocked
    assert not plan.segments
    assert plan.goal == GOAL


def test_outside_destination_clamps_whole_body_inside_bounds():
    model = world()
    plan = plan_route(START, Point(-90, -50), BODY, model)
    assert plan.clamped
    assert plan.goal == Point(BODY.half_width, BODY.height)
    assert_safe(plan, model)


def test_occupied_endpoint_proposes_nearest_safe_feet():
    model = world(Obstacle("target", Rect(480, 195, 520, 240)))
    plan = plan_route(START, GOAL, BODY, model)
    assert plan.clamped
    assert plan.goal != GOAL
    assert not colliding(plan.goal, BODY, model)
    assert_safe(plan, model)


def test_completely_occupied_goal_region_remains_blocked():
    model = world(Obstacle("panel", Rect(150, 0, 600, 300)))
    plan = plan_route(START, GOAL, BODY, model)
    assert plan.blocked
    assert not plan.segments


def test_swept_diagonal_detects_thin_control_between_free_endpoints():
    obstacle = Obstacle("thin", Rect(100, 110, 102, 114))
    model = world(obstacle)
    start, end = Point(30, 60), Point(220, 260)
    assert not colliding(start, BODY, model)
    assert not colliding(end, BODY, model)
    assert swept_hit(start, end, BODY, model) == obstacle
    plan = plan_route(start, end, BODY, model)
    assert_safe(plan, model, start=start)


def test_swept_returns_earliest_not_first_registered_obstacle():
    later = Obstacle("later", Rect(330, 190, 345, 250))
    earlier = Obstacle("earlier", Rect(230, 190, 245, 250))
    assert swept_hit(START, GOAL, BODY, world(later, earlier)) == earlier


def test_ceiling_prevents_hop_and_safe_detour_remains_available():
    model = world(Obstacle("button", Rect(230, 194, 250, 245)),
                  Obstacle("ceiling", Rect(165, 120, 325, 168)))
    plan = plan_route(START, GOAL, BODY, model)
    assert "hop_over" not in [s.action for s in plan.segments]
    assert "detour" in [s.action for s in plan.segments]
    assert_safe(plan, model)


def test_clearance_to_top_bounds_prevents_hop():
    model = World(Rect(0, 160, 600, 300),
                  (Obstacle("button", Rect(230, 194, 250, 245)),))
    plan = plan_route(START, GOAL, BODY, model)
    assert "hop_over" not in [s.action for s in plan.segments]
    assert_safe(plan, model)


def test_support_top_tangency_and_diagonal_corner_tangency_are_free():
    support = world(Obstacle("support", Rect(80, 220, 450, 250)))
    assert not colliding(Point(200, 220), BODY, support)
    assert swept_hit(START, GOAL, BODY, support) is None
    assert_safe(plan_route(START, GOAL, BODY, support), support)
    corner = world(Obstacle("corner", Rect(40, 40, 50, 50)))
    assert swept_hit(Point(10, 65), Point(60, 15), Body(10, 10), corner) is None


def test_two_low_controls_have_continuous_valid_seams():
    model = world(Obstacle("first", Rect(190, 211, 210, 240)),
                  Obstacle("second", Rect(365, 212, 385, 240)))
    plan = plan_route(START, GOAL, BODY, model)
    assert [s.action for s in plan.segments].count("step_over") == 2
    assert_safe(plan, model)


def test_reverse_crossing_is_equally_safe():
    model = world(Obstacle("button", Rect(230, 194, 250, 245)))
    plan = plan_route(GOAL, START, BODY, model)
    assert "hop_over" in [s.action for s in plan.segments]
    assert_safe(plan, model, start=GOAL)


def test_crowded_world_deterministic_and_every_emitted_motion_safe():
    rng = random.Random(721)
    body = Body(116 / 3, 220 / 3)
    bounds = Rect(0, 0, 1000, 650)
    obstacles = tuple(Obstacle(str(i), Rect(x, y, x + w, y + h))
                      for i in range(24)
                      for x, y, w, h in [(rng.uniform(160, 780), rng.uniform(90, 500),
                                        rng.uniform(12, 65), rng.uniform(10, 70))])
    model = World(bounds, obstacles)
    start = Point(70, 550)
    for goal in (Point(950, 550), Point(950, 110), Point(95, 90)):
        plan = plan_route(start, goal, body, model)
        assert plan == plan_route(start, goal, body, model)
        assert_safe(plan, model, body=body, start=start)


def test_start_in_solid_or_body_too_big_is_explicitly_blocked():
    model = world(Obstacle("body", Rect(40, 170, 80, 250)))
    assert plan_route(START, GOAL, BODY, model).blocked
    assert plan_route(START, GOAL, Body(700, 400), world()).blocked


def test_body_rect_and_segment_clamp_progress():
    assert body_rect(Point(50, 100), BODY) == Rect(40, 60, 60, 100)
    assert body_rect(Point(50, 100), BODY, True) == Rect(40, 78, 60, 100)
    segment = Segment("hop_over", Point(0, 100), Point(100, 100), 1, 30)
    assert segment.position(-1) == segment.start
    assert segment.position(2) == segment.end
    assert segment.position(.5) == Point(50, 70)


@pytest.mark.parametrize("speed,body", [(0, BODY), (-1, BODY), (100, Body(0, 40))])
def test_invalid_motion_dimensions_or_speed_rejected(speed, body):
    with pytest.raises(ValueError):
        plan_route(START, GOAL, body, world(), speed=speed)
