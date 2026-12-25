"""Final visible clearance, finite side choice and exact planner acceptance."""
from dataclasses import FrozenInstanceError
import math

import pytest

from screph_character.robot_interactions import approach_geometry as geometry
from screph_character.robot_interactions.geometry import Body, Obstacle, Point, Rect, World
from screph_character.robot_interactions.planner import PathPlan


SCALE = 1 / 3
BODY = Body(116 * SCALE, 220 * SCALE)
TARGET = Rect(200, 90, 300, 150)
WORLD = World(Rect(0, 0, 600, 400), (Obstacle("target", TARGET),))
START = Point(60, 240)


def candidates(target=TARGET, avoids=(), *, world=WORLD, start=START, scale=SCALE, body=BODY):
    return geometry.approach_candidates(target, avoids, scale=scale, body=body,
                                        world=world, start=start, speed=100.)


def test_exactly_two_sides_preferred_by_distance_and_immutable():
    choices = candidates()
    assert [item.side for item in choices] == ["left", "right"]
    assert [item.side for item in candidates(start=Point(540, 240))] == ["right", "left"]
    assert choices[0].point == Point(TARGET.left, 120)
    assert choices[1].point == Point(TARGET.right, 120)
    assert choices[0].feet.y == pytest.approx(120 + 110 * SCALE)
    with pytest.raises(FrozenInstanceError):
        choices[0].side = "right"


@pytest.mark.parametrize("scale", [1 / 3, .5, 1.])
def test_finger_ik_reaches_the_exact_nearest_edge_center(scale):
    world = World(Rect(-500, -500, 800, 800), WORLD.obstacles)
    choices = candidates(scale=scale, body=Body(116 * scale, 220 * scale), world=world)
    assert len(choices) == 2
    for item in choices:
        angles = dict(item.arm_angles)
        arm = "r" if item.side == "left" else "l"
        upper = math.radians(angles[arm + "a"])
        lower = math.radians(angles[arm + "f"])
        tip_x = (-32 if arm == "l" else 32) + 32 * math.cos(upper) + 53 * math.cos(upper + lower)
        tip_y = -10 + 32 * math.sin(upper) + 53 * math.sin(upper + lower)
        assert item.feet.x + tip_x * scale == pytest.approx(item.point.x)
        assert item.feet.y + (tip_y - 100) * scale == pytest.approx(item.point.y)
        assert all(not rect.intersects(TARGET) for rect in item.core)


def test_visible_head_outside_world_rejects_pose_that_body_would_admit():
    # Body top is centerY-110/3 > 0, but real tilted head reaches centerY-126/3.
    target = Rect(200, 15, 300, 65)
    world = World(WORLD.bounds, (Obstacle("target", target),))
    assert candidates(target, world=world) == ()


def test_head_attention_and_expression_extremes_are_inside_envelope():
    head = geometry._HEAD
    # Project the shell front and back/side extreme corners independently of
    # the conservative derivation. No QApplication or live UI is needed.
    for yaw in range(-100, 101):
        angle = math.radians(yaw / 100 * 78)
        for x in (-55., 55.):
            for depth in (-13., 13.):
                px = x * math.cos(angle) + depth * math.sin(angle)
                for y in (-120., -35.):
                    for tilt in (-14., 8.):
                        rad = math.radians(tilt)
                        for bob in (0., 6.):
                            # Include the shell's .7-unit stroke radius.
                            for stroke_x, stroke_y in ((-.7, -.7), (.7, .7), (-.7, .7), (.7, -.7)):
                                sx, sy = px + stroke_x, y + stroke_y + 35
                                rotated = Point(sx * math.cos(rad) - sy * math.sin(rad),
                                                -35 + bob + sx * math.sin(rad) + sy * math.cos(rad))
                                assert head.contains(rotated)


def test_protected_head_rectangle_removes_only_that_side():
    left = candidates()[0]
    head = left.core[0]
    avoid = Rect(head.left + 1, head.top + 1, head.left + 2, head.top + 2)
    assert [item.side for item in candidates(avoids=(avoid,))] == ["right"]


@pytest.mark.parametrize("arm_box_index", [2, 5])
def test_protection_includes_pointing_and_relaxed_hands(arm_box_index):
    left = candidates()[0]
    hand = left.arms[arm_box_index]
    # The outer bottom corner of each hand lies outside the head/torso boxes.
    x = hand.right - .2 if arm_box_index == 2 else hand.left + .1
    avoid = Rect(x, hand.bottom - .2, x + .1, hand.bottom - .1)
    assert all(not rect.intersects(avoid) for rect in left.core)
    assert [item.side for item in candidates(avoids=(avoid,))] == ["right"]


def test_final_motion_body_obstacle_moves_the_nearest_side_outward():
    left = candidates()[0]
    avoid = Rect(left.feet.x + 17, left.feet.y - 2, left.feet.x + 18, left.feet.y - 1)
    world = World(WORLD.bounds, WORLD.obstacles + (Obstacle("solid", avoid),))
    assert all(not rect.intersects(avoid) for rect in left.envelopes)
    shifted = next(item for item in candidates(world=world) if item.side == "left")
    assert shifted.feet.x < left.feet.x
    assert shifted.feet.y == left.feet.y
    assert shifted.point == left.point
    assert geometry.final_clearance(shifted, TARGET, (), body=BODY, world=world)


@pytest.mark.parametrize("mode", ["clamped", "blocked", "adjusted"])
def test_rejected_route_never_becomes_alternative_placement(monkeypatch, mode):
    calls = []

    def route(start, goal, body, world, *, speed):
        calls.append(goal)
        return PathPlan((), Point(goal.x + 1, goal.y) if mode == "adjusted" else goal,
                        blocked=mode == "blocked", clamped=mode == "clamped")

    monkeypatch.setattr(geometry, "plan_route", route)
    assert candidates() == ()
    assert len(calls) == 2


def test_exactly_reached_empty_route_is_accepted():
    left = candidates()[0]
    assert candidates(start=left.feet)[0] == left


def test_final_clearance_rechecks_world_and_changed_target():
    left = candidates()[0]
    assert geometry.final_clearance(left, TARGET, (), body=BODY, world=WORLD)
    moved = Rect(TARGET.left + 1, TARGET.top, TARGET.right + 1, TARGET.bottom)
    assert not geometry.final_clearance(left, moved, (), body=BODY, world=WORLD)
    assert not geometry.final_clearance(left, TARGET, (left.arms[2],), body=BODY, world=WORLD)


@pytest.mark.parametrize("target", [Rect(10, 10, 10, 20), Rect(float("nan"), 10, 30, 20)])
def test_invalid_target_has_no_candidate(target):
    assert candidates(target) == ()


@pytest.mark.parametrize("scale", [0, -1, float("nan"), float("inf")])
def test_invalid_scale_is_a_programming_error(scale):
    with pytest.raises(ValueError):
        candidates(scale=scale)
