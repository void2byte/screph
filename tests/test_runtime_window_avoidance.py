"""Frame-local movement exclusions through isolated ports and a recording actuator."""

from types import SimpleNamespace

import pytest

from runtime.host_execution.protocol import Refused
from runtime.host_execution.window_actions import CLICK, LIBRARY_INPUT, MOVE, WindowAction
from runtime.host_execution.window_resource import WindowResource
from runtime.host_execution.window_resource_node import MountedWindow
from runtime.host_execution.window_step import validate_reply
from runtime.portable_values import portable_to_document
from screph_input.input_devices.motion import straightened_motion
from screph_input.input_devices.mouse_operations import parse_area
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import input_owner
from tests.test_runtime_window_input import window
from tests.test_runtime_window_library import BINDING, io, lib


def test_port_and_library_serialize_shapes_with_the_frame_and_motion(lib):
    rect = parse_area((0, 0, 1, 1))
    poly = dict(shape="polygon", points=[(0, 0), (2, 0), (0, 2)])
    target = (1, 1, 1, 1)
    with lib.open() as port:
        with straightened_motion(.5):
            assert port.move_to_area(target, frame=port.capture(), avoid=rect).status == "completed"
            assert port.call("move_to_area", target, frame=port.capture(), avoid=[rect, poly],
                             pause_after=0).status == "completed"
        assert port.move_to_area(target, frame=port.capture(), avoid=()).status == "completed"
        with pytest.raises(Refused, match="outside_source"):
            port.move_to_area(target, frame=port.capture(), avoid=(1, 1, 2, 2))
    direct, generic, plain = lib.device.arguments
    assert direct[0] == MOVE and direct[1]["avoid"] == [[0, 0, 1, 1]]
    assert direct[2].avoid == (rect,)
    assert generic[0] == LIBRARY_INPUT and generic[2].avoid == (rect, parse_area(poly))
    assert dict(generic[2].options) == {"pause_after": 0}
    assert direct[2].motion == generic[2].motion and direct[2].motion
    assert "avoid" not in plain[1] and not plain[2].avoid


@pytest.mark.parametrize("route", ["plan", "direct", "library"])
def test_only_the_local_actuator_receives_translated_shapes(window, tmp_path, monkeypatch, route):
    commands, device, binding, _ = window
    binding.physical_point = BINDING.physical_point
    target = [90, 90, 1, 1]
    obstacles = [
        (0, 0, 2, 3),
        dict(shape="circle", center=(5, 6), radius=3),
        dict(shape="polygon", points=[(10, 10), (30, 10), (30, 30), (10, 30)],
             holes=[[(12, 12), (18, 12), (18, 18), (12, 18)]]),
    ]
    calls = []

    def move(area, *, avoid, before_dispatch, **options):
        before_dispatch()
        calls.append((area, avoid))

    monkeypatch.setattr(device._actuator, "move_to_area", move)
    if route == "plan":
        decision = commands.move(MOVE, target, reason="inspect", avoid=obstacles)
        operation, fields = decision.operation, portable_to_document(decision.arguments)
        with pytest.raises(Refused, match="window.element"):
            device.validate(operation, dict(fields, element="other"), binding)
        with pytest.raises(Refused, match="invalid_click"):
            device.validate(operation, dict(fields, motion={"straightness": .5}), binding)
    else:
        ref = WindowResource("station", "screen", "9" * 64, 100, 100, (MOVE, LIBRARY_INPUT), "7" * 64)
        device._mount = MountedWindow(ref.select("input"), SimpleNamespace(hwnd=1, pid=3), "hid", tmp_path)
        if route == "direct":
            operation, fields = MOVE, dict(element="screen", area=target, avoid=obstacles)
        else:
            operation = LIBRARY_INPUT
            fields = dict(element="screen", method="move_to_area", args=[target], kwargs=dict(avoid=obstacles))
    phases = []
    assert device.perform(operation, fields, binding, phases.append) == "not_held"
    assert phases == ["applying"]
    (area, (rect, circle, polygon)), = calls
    assert area == (-1110, 190, 1, 1) and rect.bounds == (-1200, 100, 2, 3)
    assert circle.to_spec()["center"] == (-1195, 106) and not circle.contains((-1198, 103))
    assert polygon.contains((-1189, 111)) and not polygon.contains((-1187, 113))
    assert obstacles[1]["center"] == (5, 6)
    if route == "plan":
        with pytest.raises(Refused, match="window.limit"):
            device.validate(operation, fields, binding)


@pytest.mark.parametrize("bad", [
    True, [1, 2], (0, 0, 0, 1), [(1, 1, 1, 1), (100, 0, 1, 1)],
])
def test_invalid_exclusions_are_rejected_on_the_node(bad):
    with pytest.raises(Refused, match="invalid_area|outside_source"):
        WindowAction.parse(MOVE, dict(area=[1, 1, 1, 1], avoid=bad), BINDING)


@pytest.mark.parametrize("bad", [
    {"shape": "circle", "center": [10, 10], "radius": 100},
    {"shape": "polygon", "points": [(1, 1), (5, 1), (1, 101)]},
])
def test_out_of_frame_shapes_are_bounded_before_rasterization(monkeypatch, bad):
    from screph_input.input_devices import mouse_operations

    monkeypatch.setattr(mouse_operations, "parse_avoid_areas", lambda _: pytest.fail("expanded shape"))
    with pytest.raises(Refused, match="outside_source"):
        WindowAction.parse(MOVE, dict(area=[1, 1, 1, 1], avoid=bad), BINDING)


def test_review_and_node_only_allow_avoid_on_moves():
    fields = dict(area=[0, 0, 1, 1], avoid=[3, 3, 1, 1])
    reply = dict(frame_id="frame", action="move", reason="inspect", **fields)
    context = dict(operations=["manual.move", "manual.click"], bounds=BINDING, command_id=None)
    assert validate_reply(reply, **context) == ("area",)
    with pytest.raises(Refused, match="invalid_action"):
        validate_reply(dict(reply, action="click"), **context)
    with pytest.raises(Refused, match="invalid_click"):
        WindowAction.parse(CLICK, fields, BINDING)
