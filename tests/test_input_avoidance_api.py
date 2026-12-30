"""Movement constraints through the public API, with synthetic input only."""

import pytest

from screph_input import actuation, move_relative, move_to, move_to_area, parse_area
from screph_input.input_devices import track_preparation
from screph_input.input_devices.mouse_operations import parse_avoid_areas
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import fast_typing, input_owner


@pytest.fixture
def live(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    monkeypatch.setattr(track_preparation, "start_track_preparation", lambda: None)
    actuator = actuation.LiveGuiActuator()
    actuator._api = owner
    with actuation.gui_actuator_scope(actuator):
        yield owner, device


def test_single_rectangle_and_four_shapes_are_unambiguous():
    rect = [-70, 5, 12, 4]
    prepared = parse_area(rect)
    circle = dict(shape="circle", center=(-60, 10), radius=3)
    polygon = dict(shape="polygon", points=((0, 0), (12, 0), (12, 12), (0, 12)),
                   holes=(((4, 4), (7, 4), (7, 7), (4, 7)),))
    assert parse_avoid_areas(rect) == (prepared,)
    assert parse_avoid_areas(prepared)[0] is prepared
    obstacles = parse_avoid_areas((prepared, circle, polygon, rect))
    assert obstacles == (prepared, parse_area(circle), parse_area(polygon), prepared)
    assert not obstacles[2].contains((5, 5))


def test_live_moves_pass_absolute_areas_and_keep_late_guard(live, monkeypatch):
    owner, device = live
    events = []
    rect = (-12, 5, 10, 4)
    circle = dict(shape="circle", center=(20, 12), radius=2)

    def dispatch(x, y, *, avoid):
        assert device.opened
        device.cursor = x, y
        events.append((device.cursor, avoid))

    monkeypatch.setattr(device, "move_to", dispatch)
    move_to(20, 12, avoid=circle, before_dispatch=lambda: events.append("checked"))
    move_relative(-5, 2, avoid=[rect, circle])
    owner.move_to(16, 8, avoid=rect)
    assert events == [
        "checked",
        ((20, 12), (parse_area(circle),)),
        ((15, 14), (parse_area(rect), parse_area(circle))),
        ((16, 8), (parse_area(rect),)),
    ]


def test_area_prefers_free_pixels_but_accepts_full_overlap(live, monkeypatch):
    _, device = live
    target = parse_area((10, 20, 10, 10))
    monkeypatch.setattr(type(target), "sample", lambda self: self.representative_point())
    sent = []
    monkeypatch.setattr(device, "move_to", lambda x, y, *, avoid: sent.append((x, y)))
    point = move_to_area(target, avoid=(10, 20, 9, 10))
    assert target.contains(point) and point[0] == 19
    assert move_to_area(target, avoid=target) == (15, 25)
    assert sent == [point, (15, 25)]


@pytest.mark.parametrize("avoid", [None, (), []])
def test_empty_avoid_never_adds_a_device_argument(live, avoid):
    _, device = live  # The fake accepts only x and y.
    move_to(20, 30, avoid=avoid)
    move_relative(1, -3, avoid=avoid)
    assert device.cursor == (21, 27)


@pytest.mark.parametrize("invalid", [
    dict(shape="triangle"),
    [(1, 2, 3, 4), dict(shape="circle", center=(10, 20), radius=0)],
    dict(shape="polygon", points=((0, 0), (2, 0), (4, 0))),
    (0, 0, -2, 5),
    "abcd",
])
def test_invalid_obstacles_fail_before_admission_or_recording(live, invalid, monkeypatch):
    owner, device = live
    monkeypatch.setattr(owner, "_action", lambda *_: pytest.fail("admitted invalid movement"))
    for operation in (move_to, owner.move_to, move_relative):
        with pytest.raises(ValueError):
            operation(20, 30, avoid=invalid)
    assert device.events == []
    recorder = actuation.RecordingGuiActuator()
    with actuation.gui_actuator_scope(recorder), pytest.raises(ValueError):
        move_to_area((10, 10, 5, 5), avoid=invalid, before_dispatch=lambda: pytest.fail("guard ran"))
    assert recorder.records == ()


def test_recording_owns_obstacle_specs_and_omits_empty_constraints():
    recorder = actuation.RecordingGuiActuator()
    circle = dict(shape="circle", center=(-20, 12), radius=4)
    expected = dict(circle)
    with actuation.gui_actuator_scope(recorder):
        move_to(-20, 12, avoid=circle)
        move_relative(-5, 2, avoid=[circle])
        point = move_to_area((0, 0, 8, 8), avoid=(0, 0, 7, 8))
        move_relative(1, 1, avoid=[])
    circle["radius"] = 40
    first, second, third, fourth = recorder.records
    assert first.payload["point"] == (-20, 12)
    assert first.payload["avoid"] == second.payload["avoid"] == (expected,)
    assert third.payload["point"] == point and point[0] == 7
    assert fourth.payload == {"dx": 1, "dy": 1}


def test_target_finds_a_single_free_pixel_inside_an_obstacle_hole():
    recorder = actuation.RecordingGuiActuator()
    cover = dict(shape="polygon", points=((0, 0), (50, 0), (50, 50), (0, 50)),
                 holes=[((17, 15), (18, 15), (18, 16), (17, 16))])
    with actuation.gui_actuator_scope(recorder):
        assert move_to_area((0, 0, 50, 50), avoid=cover) == (17, 15)
