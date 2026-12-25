"""Same-height approach offsets preserve exact contact and existing clearance."""

from dataclasses import replace
import itertools
import math

import pytest

from screph_character.robot_interactions import approach_geometry as geometry
from screph_character.robot_interactions.geometry import (
    EPSILON, Body, Obstacle, Point, Rect, World, body_rect, colliding,
)
from screph_character.robot_interactions.planner import PathPlan


SAVED_TARGET = Rect(0., 265., 196., 301.)
SAVED_BOUNDS = Rect(0., 0., 1280., 756.)
SAVED_SCROLLBAR = Rect(196., 67., 210., 601.)
SAVED_START = Point(640., 1480. / 3.)


def saved_choices(*, scrollbar=SAVED_SCROLLBAR, bounds=SAVED_BOUNDS,
                  start=SAVED_START, avoids=()):
    body = Body(116. / 3., 220. / 3.)
    world = World(bounds, (Obstacle("target", SAVED_TARGET),
                           Obstacle("scrollbar", scrollbar)))
    return geometry.approach_candidates(SAVED_TARGET, avoids, scale=1. / 3.,
                                        body=body, world=world, start=start)


def side_scene(scale, side, extents):
    """Rectangles described outward from a target edge, in local rig units."""
    target = Rect(400. * scale, 300. * scale, 500. * scale, 336. * scale)
    edge = target.left if side == "left" else target.right
    sign = -1. if side == "left" else 1.
    obstacles = [Obstacle("target", target)]
    for index, (near, far) in enumerate(extents):
        endpoints = edge + sign * near * scale, edge + sign * far * scale
        obstacles.append(Obstacle(str(index), Rect(min(endpoints), 250. * scale,
                                                   max(endpoints), 550. * scale)))
    world = World(Rect(0., 0., 1280. * scale, 756. * scale), tuple(obstacles))
    body = Body(116. * scale, 220. * scale)
    start = Point(edge + sign * 300. * scale, 650. * scale)
    return target, body, world, start


def choices_for_scene(target, body, world, start, scale):
    return geometry.approach_candidates(target, (), scale=scale, body=body,
                                        world=world, start=start)


def assert_exact_contact(candidate, target, scale):
    # Forward kinematics uses actor rig lengths independently of the solver.
    arm = "r" if candidate.side == "left" else "l"
    angles = dict(candidate.arm_angles)
    upper = math.radians(angles[arm + "a"])
    lower = math.radians(angles[arm + "f"])
    shoulder_x = 32. if arm == "r" else -32.
    tip_x = shoulder_x + 32. * math.cos(upper) + 53. * math.cos(upper + lower)
    tip_y = -10. + 32. * math.sin(upper) + 53. * math.sin(upper + lower)
    edge = target.left if candidate.side == "left" else target.right
    assert candidate.point == Point(edge, (target.top + target.bottom) / 2.)
    assert candidate.feet.x + tip_x * scale == pytest.approx(edge, abs=1e-8)
    assert candidate.feet.y + (tip_y - 100.) * scale == pytest.approx(candidate.point.y, abs=1e-8)
    assert candidate.feet.y == pytest.approx(candidate.point.y + 110. * scale)
    assert all(not rect.intersects(target) for rect in candidate.core)


def test_saved_scrollbar_geometry_uses_nearest_body_clear_offset():
    choices = saved_choices()
    assert [candidate.side for candidate in choices] == ["right"]
    candidate = choices[0]
    body = Body(116. / 3., 220. / 3.)
    world = World(SAVED_BOUNDS, (Obstacle("target", SAVED_TARGET),
                                Obstacle("scrollbar", SAVED_SCROLLBAR)))
    # The old x=223 places the motion Body inside the scrollbar. Its nearest
    # free x is scrollbar.right + Body.half_width, with touching edges free.
    assert colliding(Point(223., candidate.feet.y), body, world)
    assert candidate.feet.x == pytest.approx(688. / 3., abs=2. * EPSILON)
    assert body_rect(candidate.feet, body).left == pytest.approx(210., abs=2. * EPSILON)
    assert not colliding(candidate.feet, body, world)
    assert geometry.final_clearance(candidate, SAVED_TARGET, (), body=body, world=world)
    closer = replace(candidate, feet=Point(candidate.feet.x - .001, candidate.feet.y))
    assert not geometry.final_clearance(closer, SAVED_TARGET, (), body=body, world=world)
    assert_exact_contact(candidate, SAVED_TARGET, 1. / 3.)


@pytest.mark.parametrize("scale", [1. / 3., 1.])
@pytest.mark.parametrize("side", ["left", "right"])
def test_offset_is_mirrored_and_rebuilds_exact_finger_and_envelopes(scale, side):
    target, body, world, start = side_scene(scale, side, [(0., 42.)])
    choices = choices_for_scene(target, body, world, start, scale)
    assert len(choices) == 2
    candidate = next(item for item in choices if item.side == side)
    edge = target.left if side == "left" else target.right
    assert abs(candidate.feet.x - edge) == pytest.approx(100. * scale, abs=2. * EPSILON)
    assert_exact_contact(candidate, target, scale)
    assert not colliding(candidate.feet, body, world)
    assert geometry.final_clearance(candidate, target, (), body=body, world=world)
    # Core and neutral legs follow the actual offset, rather than a cached
    # envelope at the original 81-unit position.
    head, torso = candidate.core
    assert (head.left, head.right) == pytest.approx(
        (candidate.feet.x - 79. * scale, candidate.feet.x + 79. * scale))
    assert (torso.left, torso.right) == pytest.approx(
        (candidate.feet.x - 41. * scale, candidate.feet.x + 41. * scale))
    legs = candidate.envelopes[-1]
    assert (legs.left, legs.right, legs.bottom) == pytest.approx(
        (candidate.feet.x - 36. * scale, candidate.feet.x + 36. * scale, candidate.feet.y))
    # The pointing wrist and its hand envelope also reflect the new IK.
    upper, lower = (math.radians(dict(candidate.arm_angles)[key])
                    for key in (("ra", "rf") if side == "left" else ("la", "lf")))
    shoulder_x = 32. if side == "left" else -32.
    wrist_x = shoulder_x + 32. * math.cos(upper) + 28. * math.cos(upper + lower)
    wrist_y = -10. + 32. * math.sin(upper) + 28. * math.sin(upper + lower)
    hand = candidate.arms[2]
    assert ((hand.left + hand.right) / 2., (hand.top + hand.bottom) / 2.) == pytest.approx(
        (candidate.feet.x + wrist_x * scale,
         candidate.feet.y + (wrist_y - 100.) * scale))


@pytest.mark.parametrize("scale", [1. / 3., 1.])
@pytest.mark.parametrize("side", ["left", "right"])
def test_overlapping_obstacle_intervals_are_order_independent(scale, side):
    target, body, world, start = side_scene(scale, side, [(0., 42.), (45., 52.)])
    results = []
    for obstacles in itertools.permutations(world.obstacles):
        reordered = replace(world, obstacles=obstacles)
        choices = choices_for_scene(target, body, reordered, start, scale)
        assert len(choices) == 2
        candidate = next(item for item in choices if item.side == side)
        edge = target.left if side == "left" else target.right
        assert abs(candidate.feet.x - edge) == pytest.approx(110. * scale, abs=2. * EPSILON)
        assert not colliding(candidate.feet, body, reordered)
        assert_exact_contact(candidate, target, scale)
        results.append(candidate)
    assert all(candidate == results[0] for candidate in results)


@pytest.mark.parametrize("scale", [1. / 3., 1.])
@pytest.mark.parametrize("side", ["left", "right"])
def test_nearest_free_interval_does_not_jump_over_a_later_obstacle(scale, side):
    target, body, world, start = side_scene(scale, side, [(0., 42.), (170., 171.)])
    candidate = next(item for item in choices_for_scene(target, body, world, start, scale)
                     if item.side == side)
    edge = target.left if side == "left" else target.right
    assert abs(candidate.feet.x - edge) == pytest.approx(100. * scale, abs=2. * EPSILON)
    assert not colliding(candidate.feet, body, world)
    assert_exact_contact(candidate, target, scale)


@pytest.mark.parametrize("position", ["above", "below"])
def test_vertical_body_edge_tangency_does_not_trigger_lateral_offset(position):
    feet_y = 283. + 110. / 3.
    top, bottom = ((67., feet_y - 220. / 3.) if position == "above"
                   else (feet_y, 601.))
    scrollbar = Rect(196., top, 210., bottom)
    choices = saved_choices(scrollbar=scrollbar, start=Point(640., feet_y))
    assert [candidate.side for candidate in choices] == ["right"]
    assert choices[0].feet.x == pytest.approx(223.)
    assert_exact_contact(choices[0], SAVED_TARGET, 1. / 3.)


def test_outward_offset_cannot_fit_visible_envelopes_in_world():
    assert saved_choices(bounds=Rect(0., 0., 251., 756.),
                         start=Point(230., 1480. / 3.)) == ()


@pytest.mark.parametrize("scale", [1. / 3., 1.])
@pytest.mark.parametrize("side", ["left", "right"])
def test_supported_hand_reach_bounds_the_offset(scale, side):
    # The pointing shoulder is 32 units from feet; 84.8 is the actor's
    # supported maximum 32/53-link distance, hence 116.8 from target edge.
    target, body, world, start = side_scene(scale, side, [(0., 58.8)])
    candidate = next(item for item in choices_for_scene(target, body, world, start, scale)
                     if item.side == side)
    edge = target.left if side == "left" else target.right
    assert abs(candidate.feet.x - edge) == pytest.approx(116.8 * scale, abs=2. * EPSILON)
    assert_exact_contact(candidate, target, scale)
    target, body, world, start = side_scene(scale, side, [(0., 58.81)])
    choices = choices_for_scene(target, body, world, start, scale)
    assert [item.side for item in choices] == ["right" if side == "left" else "left"]


@pytest.mark.parametrize("envelope", ["head", "pointing_hand"])
def test_shifted_pose_still_honors_explicit_avoid_and_cached_recheck(envelope):
    candidate = saved_choices()[0]
    rect = candidate.core[0] if envelope == "head" else candidate.arms[2]
    avoid = Rect(rect.left + .1, rect.top + .1, rect.left + .2, rect.top + .2)
    body = Body(116. / 3., 220. / 3.)
    world = World(SAVED_BOUNDS, (Obstacle("target", SAVED_TARGET),
                                Obstacle("scrollbar", SAVED_SCROLLBAR)))
    assert not geometry.final_clearance(candidate, SAVED_TARGET, (avoid,), body=body, world=world)
    assert saved_choices(avoids=(avoid,)) == ()


@pytest.mark.parametrize("mode", ["blocked", "clamped", "adjusted"])
def test_route_rejection_does_not_search_further_outward(monkeypatch, mode):
    scale = 1. / 3.
    target, body, world, start = side_scene(scale, "right", [(0., 42.), (45., 52.)])
    calls = []

    def reject_route(start, goal, body, world, *, speed):
        calls.append(goal)
        return PathPlan((), Point(goal.x + 1., goal.y) if mode == "adjusted" else goal,
                        blocked=mode == "blocked", clamped=mode == "clamped")

    monkeypatch.setattr(geometry, "plan_route", reject_route)
    assert choices_for_scene(target, body, world, start, scale) == ()
    assert len(calls) == 2
    assert sorted(point.x for point in calls) == pytest.approx(
        [target.left - 81. * scale, target.right + 110. * scale], abs=2. * EPSILON)
    assert all(point.y == pytest.approx(428. * scale) for point in calls)
