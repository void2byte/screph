"""Obstacle-aware motions use measured clocks and the existing desktop bounds."""

from itertools import pairwise
import random

import pytest

from screph_input import parse_area
from screph_input.input_devices import motion
from screph_input.input_devices.avoidance import plan_avoiding
from screph_input.mouse_tracks import MouseTrack

RECT = (0, 0, 320, 220)
START, END = (30, 110), (290, 110)
STRAIGHT = MouseTrack(((0, 0), (130, 0), (260, 0)), (0, 190, 400))


def route(areas, start=START, end=END, *, rects=(RECT,), tracks=(STRAIGHT,), factor=1 / 10.4):
    db = motion._prepare_track_database(tracks, factor)
    plan = plan_avoiding(db, start, end, tuple(map(parse_area, areas)), rects)
    pixels = [start]
    x, y = start
    for dx, dy, dt in plan.commands:
        assert 2 - 1e-8 <= dt <= 8 + 1e-8
        count = max(abs(dx), abs(dy))
        assert count <= 5
        for i in range(1, count + 1):
            pixels.append((x + round(dx * i / count), y + round(dy * i / count)))
        x += dx
        y += dy
    assert pixels[-1] == end
    assert all(any(motion._contains(r, p) for r in rects) for p in pixels)
    return pixels, plan


@pytest.mark.parametrize('obstacle', [
    (100, 57, 98, 96),
    {'shape': 'circle', 'center': (150, 110), 'radius': 50},
    {'shape': 'polygon', 'points': [(75, 58), (153, 94), (220, 62), (180, 170), (99, 145)]},
    (160, 109, 1, 3),
    (100, 0, 60, 183),
    (100, 1, 60, 219),
])
def test_free_route_avoids_the_whole_shape_between_reports(obstacle):
    pixels, _ = route([obstacle])
    shape = parse_area(obstacle)
    assert not any(shape.contains(p) for p in pixels)


def test_selects_an_existing_bend_and_keeps_its_clock_before_deforming_a_path():
    curve = MouseTrack(((0, 0), (130, -70), (260, 0)), (0, 205, 450))
    _, plan = route([(140, 80, 40, 60)], tracks=(STRAIGHT, curve), factor=1)
    assert list(plan.commands) == motion._commands_from_points(list(curve.points), curve.times)


def test_bow_increases_a_straight_recording_smoothly_and_deterministically():
    before = random.getstate()
    pixels, plan = route([(110, 82, 100, 56)])
    assert random.getstate() == before
    assert route([(110, 82, 100, 56)])[1] == plan
    heights = [abs(y - START[1]) for x, y in pixels]
    assert max(heights) >= 30
    assert len({y for x, y in pixels if 110 <= x <= 210}) > 2


def test_overlapping_obstacles_and_a_chicane_with_no_single_bow():
    blockers = [(75, 0, 38, 156), (96, 42, 24, 85), (180, 78, 40, 142)]
    pixels, _ = route(blockers)
    for spec in blockers:
        area = parse_area(spec)
        assert not any(area.contains(p) for p in pixels)
    assert max(y for x, y in pixels) >= 156 and min(y for x, y in pixels) < 78


@pytest.mark.parametrize('backwards', [False, True])
def test_rounding_a_chicane_reserves_the_cursor_arrival_tolerance(backwards):
    areas = [(194, 0, 60, 315), (385, 205, 55, 875)]
    start, end = (80, 260), (580, 260)
    if backwards:
        start, end = end, start
    pixels, _ = route(areas, start, end, rects=((0, 0, 1920, 1080),))
    for x, y, w, h in areas:
        assert not any(x - 1 <= u <= x + w and y - 1 <= v <= y + h for u, v in pixels)


def test_route_inside_polygon_hole_is_not_diverted_by_its_bounds():
    obstacle = dict(shape='polygon', points=((0, 0), (310, 0), (310, 210), (0, 210)),
                    holes=[((20, 90), (300, 90), (300, 130), (20, 130))])
    pixels, _ = route([obstacle])
    assert all(y == START[1] for _, y in pixels)


def test_wall_across_screen_is_traversed_at_the_nearest_edge():
    wall = (98, 0, 42, 220)
    pixels, _ = route([wall], start=(20, 65), end=(280, 65))
    crossing = [y for x, y in pixels if 98 <= x < 140]
    assert crossing and max(crossing) <= 1


@pytest.mark.parametrize('spec', [
    (10, 78, 50, 90), (250, 82, 60, 65), (-100, -100, 600, 500),
    dict(shape='polygon', points=((10, 60), (200, 60), (200, 170), (10, 170)),
         holes=[((15, 80), (60, 80), (60, 145), (15, 145))]),
])
def test_covered_or_enclosed_endpoint_still_reaches_requested_position(spec):
    route([spec])


def test_negative_coordinates_and_seam_crossing_keep_a_free_portal():
    rects = ((-160, 0, 0, 220), (0, 0, 160, 220))
    spec = (-30, 78, 60, 64)
    pixels, plan = route([spec], (-125, 110), (125, 110), rects=rects)
    assert len(plan.transitions) == 1
    assert not any(parse_area(spec).contains(p) for p in pixels)
    assert all(abs(u - x) <= 1 and abs(v - y) <= 1 for (x, y), (u, v) in pairwise(pixels))


def test_unreachable_display_is_still_a_layout_error():
    with pytest.raises(motion.InputEmulationError, match='disconnected'):
        route([(30, 70, 55, 55)], rects=((0, 0, 150, 220), (170, 0, 320, 220)))
