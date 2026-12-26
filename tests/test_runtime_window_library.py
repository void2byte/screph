"""library.input and library.read on the direct window port, and the motion profile on pointer calls."""

from dataclasses import asdict
import json
import sys
from types import SimpleNamespace

import pytest

from runtime.host_execution import window_reads, window_resource_node as devices
from runtime.host_execution.drag import DRAG
from runtime.host_execution.protocol import Refused
from runtime.host_execution.window_actions import (
    CLICK, CLIPBOARD, CTRL_CLICK, DOUBLE_CLICK, FOCUS, HOTKEY, KEY, LIBRARY_INPUT, MOVE, SCROLL, TEXT, WindowAction,
)
from runtime.host_execution.window_port import WindowResource, open_window
from screph_input.input_devices.motion import current_motion, straightened_motion
from tests import test_runtime_window_port as port_tests
from tests.test_runtime_window_port import io  # noqa: F401  (fixture)

MENU = dict(straightness=0.9, max_curvature=0.08, distance_jitter=0.02, candidate_count=3)
BINDING = SimpleNamespace(width=100, height=100, left=-1200, top=100, physical_point=lambda x, y: (x - 1200, y + 100))


class Recording(port_tests.Display):
    def __init__(self, mounted):
        super().__init__(mounted)
        self.arguments = []

    def validate(self, operation, arguments, binding):
        return self.port.resolve(operation, arguments, binding)

    def perform(self, operation, arguments, binding, checkpoint):
        capability, _ = self.port.resolve(operation, arguments, binding)
        self.arguments.append((operation, arguments, capability))
        return super().perform(capability.action, arguments, binding, checkpoint)

    def read(self, binding, function, args):
        return window_reads.read(self.port, binding, function, args)


@pytest.fixture
def lib(io, tmp_path, monkeypatch):
    """The window port rig with library.input assigned and a device that records the parsed call."""
    surface = devices.inspect_surface(55, 3)
    assignment = dict(io.assignment, operations=(*io.assignment["operations"], LIBRARY_INPUT))
    ref = devices.assign(tmp_path, **assignment)
    path = tmp_path / "library.json"
    path.write_text(json.dumps(asdict(ref)))
    monkeypatch.setattr(port_tests, "Display", Recording)
    resource = WindowResource.read(path)
    io.open = lambda **kwargs: open_window(io.route, resource, history=io.history, stopped=io.stop.is_set, **kwargs)
    assert surface.hwnd == 55
    return io


@pytest.mark.parametrize("profile", [MENU, dict(MENU, duration_factor=.5)])
def test_pointer_calls_send_the_callers_motion_profile_only_inside_the_block(lib, profile):
    with lib.open() as port:
        frame = port.capture()
        assert port.click_area((0, 0, 1, 1), frame=frame).status == "completed"
        with straightened_motion(**profile):
            assert current_motion() == dict(profile, min_curvature=0.0)
            assert port.click_area((0, 0, 1, 1), frame=port.capture()).status == "completed"
            assert port.move_to_area((0, 0, 1, 1), frame=port.capture()).status == "completed"
            assert port.drag_from_to((0, 0, 1, 1), (1, 1, 1, 1), duration=.5, frame=port.capture()).release == "confirmed"
            assert port.scroll(-2, area=(1, 1, 1, 1), frame=port.capture()).status == "completed"
        assert current_motion() is None
    sent = lib.device.arguments
    assert "motion" not in sent[0][1] and sent[0][2].motion == ()
    for operation, arguments, capability in sent[1:]:
        assert dict(capability.motion) == arguments["motion"] == dict(profile, min_curvature=0.0)
    assert [s[0] for s in sent] == [CLICK, CLICK, MOVE, DRAG, SCROLL]


@pytest.mark.parametrize("bad", [True, False, None, "0.5", 0, -1, float("inf"), float("nan"), 10**512])
def test_duration_validation_matches_on_both_ends(bad):
    profile = dict(straightness=0, duration_factor=bad)
    with pytest.raises(ValueError), straightened_motion(**profile):
        pytest.fail("accepted invalid duration factor")
    assert current_motion() is None
    with pytest.raises(Refused, match="window.invalid_motion"):
        WindowAction.parse(MOVE, dict(area=[0, 0, 1, 1], motion=profile), BINDING)


def test_library_input_uses_the_same_command_pipeline_and_receipt(lib):
    with lib.open() as port:
        frame = port.capture()
        with straightened_motion(**MENU):
            receipt = port.call("click_area", [0, 0, 1, 1], frame=frame, modifiers=["CTRL"], pause_after=0.2)
        assert receipt.status == "completed" and receipt.release == "confirmed" and len(receipt.command_id) == 32
        assert port.receipt(receipt.command_id).command_id == receipt.command_id
        with straightened_motion(0, duration_factor=.5):
            assert port.call("scroll", -3, frame=port.capture(), area=[0, 0, 1, 1]).release == "not_held"
            assert port.call("press_hotkey", "CTRL", "A", frame=port.capture()).status == "completed"
        assert port.call("type_text", "Literal", frame=port.capture()).status == "completed"
        with pytest.raises(Refused, match="invalid_library_call"):
            port.call("drag_mouse_raw", [0, 0], frame=port.capture())
        with pytest.raises(Refused, match="invalid_library_call"):
            port.call("click_area", [0, 0, 1, 1], frame=port.capture(), before_dispatch=1, pause_after=-1)
        with pytest.raises(Refused, match="invalid_motion"):
            port.call("click_area", [0, 0, 1, 1], frame=port.capture(), motion=dict(straightness=2))
        with pytest.raises(Refused, match="outside_source"):
            port.call("click_area", [5, 5, 1, 1], frame=port.capture())
    sent = lib.device.arguments
    assert [s[0] for s in sent] == [LIBRARY_INPUT] * 4
    assert [s[2].action for s in sent] == [CTRL_CLICK, SCROLL, HOTKEY, TEXT]
    assert dict(sent[0][2].options) == {"pause_after": 0.2} and dict(sent[0][2].motion)["max_curvature"] == 0.08
    assert sent[1][2].ticks == -3 and dict(sent[1][2].motion)["duration_factor"] == .5
    assert sent[2][2].motion == ()


def test_library_input_requires_its_assigned_operation(io):
    with io.open() as port:
        with pytest.raises(Refused, match="operation_denied"):
            port.call("click_area", [0, 0, 1, 1], frame=port.capture())


def test_library_read_works_without_input_and_refuses_unlisted_functions(lib, monkeypatch):
    from screph_input.windows_native import window_queries as q
    monkeypatch.setattr(q, "cursor_info", lambda: dict(visible=True, suppressed=False, handle=65541,
                                                       shape="sizewe", x=-1199, y=101))
    monkeypatch.setattr(q, "keyboard_layout", lambda hwnd: 0x04190419)
    monkeypatch.setattr(q, "window_from_point", lambda hwnd, x, y: dict(assigned=(x, y) == (-1199, 101),
                                                                         child=False, same_process=True))
    with lib.open(access="observe") as reader:
        assert reader.read("cursor_info") == dict(visible=True, suppressed=False, handle=65541, shape="sizewe",
                                                  x=1, y=1)
        assert reader.read("keyboard_layout") == 0x04190419
        assert reader.read("window_from_point", 1, 1)["assigned"]
        with pytest.raises(Refused, match="read_denied"):
            reader.read("set_clipboard_text", "x")
        with pytest.raises(Refused, match="invalid_read"):
            reader.read("cursor_info", 1)
        with pytest.raises(Refused, match="operation_denied"):
            reader.call("click_area", [0, 0, 1, 1], frame=reader.capture())


def test_node_applies_motion_and_options_around_the_library_call(tmp_path, monkeypatch):
    from runtime.host_execution.window_device import WindowDevice
    from runtime.host_execution.window_resource import WindowResource as Resource
    from runtime.host_execution.window_resource_node import MountedWindow
    from screph_input.input_devices import desktop

    ref = Resource("station", "screen", "9" * 64, 100, 100, (CLICK, MOVE, DRAG, LIBRARY_INPUT), "7" * 64)
    mount = MountedWindow(ref.select("input"), SimpleNamespace(hwnd=1, pid=3), "hid", tmp_path)
    binding = SimpleNamespace(width=100, height=100, physical_point=lambda x, y: (x + 10, y + 20))
    calls = []

    class Actuator:
        def enable_cursor_takeover(self, **kwargs):
            pass

        def click_area(self, area, *, before_dispatch, progress, **kwargs):
            before_dispatch()
            progress.phase = "applying"
            before_dispatch()
            calls.append(("click", area, current_motion(), kwargs))
            progress.release = "confirmed"

        def move_to_area(self, area, *, before_dispatch, **kwargs):
            before_dispatch()
            calls.append(("move", area, current_motion(), kwargs))

    device = object.__new__(WindowDevice)
    device._mount, device._allowance, device._actuator = mount, None, Actuator()
    device._guard = SimpleNamespace(activity=None)
    device._check = lambda *args, **kwargs: None
    monkeypatch.setattr(desktop, "input_activity", lambda: (0, False))
    phases = []

    def perform(operation, **fields):
        return device.perform(operation, dict(element="screen", **fields), binding, phases.append)

    profile = dict(MENU, duration_factor=.5)
    assert perform(LIBRARY_INPUT, method="click_area", args=[[1, 2, 3, 4]],
                   kwargs=dict(motion=profile, clicks=2, interval=0.05)) == "confirmed"
    assert perform(MOVE, area=[5, 6, 1, 1], motion=profile) == "not_held"
    assert perform(MOVE, area=[5, 6, 1, 1]) == "not_held"
    click, move, plain = calls
    assert click[1] == (11, 22, 3, 4) and click[2] == dict(profile, min_curvature=0.0)
    assert click[3]["clicks"] == 2 and click[3]["interval"] == 0.05 and click[3]["pause_before"] == 0
    assert move[2] == dict(profile, min_curvature=0.0) and plain[2] is None
    assert current_motion() is None


def test_library_call_parsing_maps_methods_and_rejects_others():
    def parse(method, *args, **kwargs):
        return WindowAction.parse(LIBRARY_INPUT, dict(method=method, args=list(args), kwargs=kwargs), BINDING)

    assert parse("click_area", [0, 0, 1, 1], clicks=2).action == DOUBLE_CLICK
    assert parse("click_area", [0, 0, 1, 1], button="right").action == "gui.right_click"
    assert parse("move_to_area", [0, 0, 1, 1]).action == MOVE
    assert parse("drag_from_to", [0, 0, 1, 1], [5, 5, 1, 1], duration=0.4).duration_ms == 400
    assert parse("press_key", "ESC").key == "ESC"
    assert parse("set_clipboard_text", "copied").action == CLIPBOARD
    for bad in (("click_area", [0, 0, 1, 1]), ("press_key", "A")):
        with pytest.raises(Refused):
            parse(*bad, terminal=True)
    with pytest.raises(Refused, match="invalid_library_call"):
        WindowAction.parse(LIBRARY_INPUT, dict(method="click_area", args=[[0, 0, 1, 1]]), BINDING)
    with pytest.raises(Refused, match="invalid_motion"):
        parse("press_key", "A", motion=MENU)
    with pytest.raises(Refused, match="invalid_click"):
        parse("click_area", [0, 0, 1, 1], button="middle")
    assert FOCUS not in (CLIPBOARD, LIBRARY_INPUT) and KEY != CLIPBOARD


@pytest.mark.skipif(sys.platform != "win32", reason="WinAPI")
def test_window_queries_read_the_live_desktop_without_input():
    from screph_input.windows_native import window_queries as q
    info = q.cursor_info()
    assert set(info) == {"visible", "suppressed", "handle", "shape", "x", "y"}
    assert info["shape"] in (*q.STANDARD_CURSORS, "custom", "hidden")
    assert set(q.modifiers_state()) == {"shift", "ctrl", "alt", "lwin", "rwin", "capslock_on", "numlock_on"}
