"""WindowCommands and the real input library against one isolated physical-device double."""

from dataclasses import asdict, replace
from types import SimpleNamespace

import pytest

from runtime.host_execution.protocol import Refused, Interrupted
from runtime.host_execution.window_commands import WindowCommands
from runtime.host_execution.window_device import WindowDevice
from runtime.host_execution.window_plan import (
    CTRL_CLICK, DOUBLE_CLICK, DRAG, HOTKEY, KEY, MOVE, RIGHT_CLICK, SCROLL, TEXT, WindowAllowance,
    WindowDrag, WindowKey, WindowOperation, WindowPlan, WindowText,
)
from runtime.portable_values import portable_to_document
from screph_input.actuation import LiveGuiActuator
from screph_input.input_devices import desktop, protocol
from tests.test_automation_input_actions import input_owner, fast_typing, recorded_drag
from tests.input_safety_test_support import isolated_input_safety


@pytest.fixture
def window(input_owner, monkeypatch):
    api, physical, _ = input_owner
    fast_typing(monkeypatch, api, physical)
    actions = (RIGHT_CLICK, CTRL_CLICK, DOUBLE_CLICK, MOVE, SCROLL)
    ops = tuple(WindowOperation(a, a, "control") for a in actions) + (
        WindowDrag("adjust", DRAG, "slider", duration_ms=800),
        WindowDrag("transfer", DRAG, "handle", duration_ms=1000),
        WindowKey("open", KEY, "control", key="ENTER"),
        WindowKey("find", HOTKEY, "control", key="F", modifiers=("CTRL",)),
        WindowText("search", TEXT, "control", text="test"),
    )
    plan = WindowPlan("station", "screen", 10, 20, "test ", 100, 100, "c" * 64, "hid", ops)
    binding = SimpleNamespace(node=plan.node, slot=plan.slot, kind="window", width=100, height=100,
                              digest="b" * 64, physical_point=lambda x, y: (x+10, y+20))
    grant = SimpleNamespace(run="run", binding=binding.digest, release=plan.release,
                            resource=plan.resource, operations=plan.operations, conditions=())
    link = SimpleNamespace(run_id="run", binding=binding, executor=SimpleNamespace(grant=grant))
    commands = WindowCommands(plan, link, revision=plan.revision, operations=ops)
    device = object.__new__(WindowDevice)
    device._actuator = LiveGuiActuator({"allow_live_actuation": True})
    device._actuator._api = api
    device._allowance = WindowAllowance(plan)
    device._guard = SimpleNamespace(require_control=lambda: None)
    device._check = lambda *args, **kwargs: None
    monkeypatch.setattr(device._actuator, "enable_cursor_takeover", lambda **kwargs: None)
    monkeypatch.setattr(desktop, "focus_controls_held", lambda: False)
    monkeypatch.setattr(desktop, "input_activity", lambda: (0, False))
    monkeypatch.setattr(desktop, "cursor_position", lambda: physical.cursor)
    return commands, device, binding, physical


@pytest.mark.parametrize(("name", "duration"), [("adjust", 800), ("transfer", 1000)])
def test_drag_motion_uses_only_the_approved_duration(window, recorded_drag, name, duration):
    commands, device, binding, physical = window
    _, same, _, _, snapshots, replays = recorded_drag
    assert same is physical
    physical._mouse_speed_factor = 1.0
    decision = commands.drag(name, (0, 10, 1, 1), (80, 10, 1, 1), reason="align")
    fields = portable_to_document(decision.arguments)
    assert set(fields) == {"element", "start", "end"}
    with pytest.raises(Refused, match="invalid_drag"):
        device.validate(name, dict(fields, duration_ms=50), binding)
    assert not snapshots
    checks = []
    assert device.perform(name, fields, binding, checks.append) == "confirmed"
    (reports, start), = replays
    assert start == (10, 30) and physical.cursor == (90, 30)
    assert duration - 1e-9 <= sum(row[2] for row in reports) <= duration + protocol.MOTION_MIN_INTERVAL_SECONDS * 1000
    assert [flag for flag, *_ in snapshots if flag in (protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE)] == [
        protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE]
    assert not physical._pressed_mouse_buttons and checks[-1] == "applying"


@pytest.fixture
def direct_window(window, tmp_path):
    from runtime.host_execution.window_resource import WindowResource
    from runtime.host_execution.window_resource_node import MountedWindow

    _, device, binding, physical = window
    ref = WindowResource("station", "screen", "9" * 64, 100, 100,
                         (DRAG, CTRL_CLICK, TEXT, KEY, HOTKEY), "7" * 64)
    mount = MountedWindow(ref.select("input"), SimpleNamespace(hwnd=1, pid=3), "hid", tmp_path)
    device._mount, device._allowance = mount, None
    return device, binding, physical, mount


def test_direct_drag_scales_only_its_motion_clock(direct_window, recorded_drag):
    device, binding, physical, _ = direct_window
    physical._mouse_speed_factor = 1.0
    fields = dict(element="screen", start=[0, 10, 1, 1], end=[80, 10, 1, 1], duration_ms=800,
                  motion=dict(straightness=0, duration_factor=.5))
    assert device.perform(DRAG, fields, binding, [].append) == "confirmed"
    (reports, start), = recorded_drag[-1]
    assert start == (10, 30) and sum(row[0] for row in reports) == 80 and sum(row[1] for row in reports) == 0
    assert sum(row[2] for row in reports) == pytest.approx(400, abs=protocol.MOTION_MIN_INTERVAL_SECONDS * 1000)
    assert physical._cursor_is_close(physical.cursor, (90, 30)) and not physical._pressed_mouse_buttons


def test_direct_input_resolves_physical_calls_without_a_plan(direct_window):
    device, binding, physical, mount = direct_window
    checkpoints = []

    def perform(action, **fields):
        return device.perform(action, dict(element="screen", **fields), binding, checkpoints.append)

    with pytest.raises(Refused, match="invalid_drag_duration"):
        perform(DRAG, start=[0, 10, 1, 1], end=[80, 10, 1, 1], duration_ms=-1)
    with pytest.raises(Refused, match="operation_denied"):
        perform(MOVE, area=[0, 0, 1, 1])
    with pytest.raises(Refused, match="wrong_slot"):
        device.validate(KEY, dict(element="different", key="A"), binding)
    assert not checkpoints
    assert perform(DRAG, start=[0, 10, 1, 1], end=[80, 10, 1, 1], duration_ms=800) == "confirmed"
    assert physical.cursor == (90, 30)
    base = len(physical.events)
    assert perform(CTRL_CLICK, area=[80, 10, 1, 1], move=False) == "confirmed"
    assert all(e[0] != protocol.FLAG_MOVE for e in physical.events[base:])
    with pytest.raises(Refused, match="pointer_changed"):
        perform(CTRL_CLICK, area=[10, 10, 1, 1], move=False)
    assert physical.cursor == (90, 30)
    assert perform(KEY, key="ESC") == "confirmed"
    assert perform(KEY, key="ENTER") == "confirmed"
    assert perform(HOTKEY, modifiers=["CTRL"], key="A") == "confirmed"
    assert perform(TEXT, text="abc", layout=mount.layout()) == "confirmed"
    assert not physical._pressed_keys and not physical._pressed_mouse_buttons


def test_drag_timing_is_required_in_the_plan_and_changes_its_fingerprint():
    op = WindowDrag("slide", DRAG, "handle", duration_ms=800, max_uses=None, order=1)
    plan = WindowPlan("station", "screen", 10, 20, "test ", 100, 100, "c" * 64, "hid", (op,))
    assert WindowPlan.from_document(asdict(plan)) == plan and op.describe()["duration_ms"] == 800
    assert replace(plan, capabilities=(replace(op, duration_ms=1000),)).release != plan.release
    for bad in (-1, True, 800.0, "800", None):
        with pytest.raises(Refused, match="invalid_drag_duration"):
            replace(op, duration_ms=bad)
    row = asdict(plan)
    del row["capabilities"][0]["duration_ms"]
    with pytest.raises(Refused, match="invalid_drag_duration"):
        WindowPlan.from_document(row)
    with pytest.raises(Refused, match="invalid_operation"):
        WindowOperation("slide", DRAG, "handle")


def test_fixed_keyboard_values_are_owned_by_the_kit_and_use_the_live_actuator(window):
    commands, device, binding, physical = window
    for decide, name, count in ((commands.press_key, "open", 1), (commands.press_hotkey, "find", 2),
                                (commands.type_text, "search", 4)):
        fields = portable_to_document(decide(name, reason="test").arguments)
        assert fields == {"element": "control"}
        with pytest.raises(Refused, match="invalid_key"):
            device.validate(name, dict(fields, key="ENTER"), binding)
        checks = []
        initial = len(physical.events)
        assert device.perform(name, fields, binding, checks.append) == "confirmed"
        presses = [e for e in physical.events[initial:] if e[0] == protocol.FLAG_KEYPRESS]
        assert len(presses) == count and not physical._pressed_keys
        assert checks == ["applying"] * (4 if name == "search" else 1)


@pytest.mark.parametrize("operation,method,args", [
    (RIGHT_CLICK, "right_click", ()), (CTRL_CLICK, "ctrl_click", ()),
    (DOUBLE_CLICK, "double_click", ()), (MOVE, "move", ()), (SCROLL, "scroll", (3,)),
    (SCROLL, "scroll", (-2,)),
])
def test_exact_pointer_surface(window, operation, method, args):
    commands, device, binding, physical = window
    decision = getattr(commands, method)(operation, (5, 6, 1, 1), *args, reason="test")
    fields = portable_to_document(decision.arguments)
    checks = []
    release = device.perform(operation, fields, binding, checks.append)
    assert checks[-1] == "applying"
    assert physical.cursor == (15, 26)
    presses = [e for e in physical.events if e[0] == protocol.FLAG_MOUSEPRESS]
    keys = [e for e in physical.events if e[0] == protocol.FLAG_KEYPRESS]
    scroll = [e[1]["y"] for e in physical.events if e[0] == protocol.FLAG_SCROLL]
    if operation in (SCROLL, MOVE):
        assert release == "not_held" and not presses and not keys
        if args:
            assert scroll == ([-1] if args[0] > 0 else [1]) * abs(args[0])
            assert checks == ["moving"] + ["applying"] * abs(args[0])
    else:
        assert release == "confirmed" and not scroll
        assert len(presses) == (2 if operation == DOUBLE_CLICK else 1)
        assert bool(keys) == (operation == CTRL_CLICK)
        assert presses[0][1]["key"] == physical._hid_mouse_button("right" if operation == RIGHT_CLICK else "left")
    assert not physical._pressed_keys and not physical._pressed_mouse_buttons
    with pytest.raises(Refused, match="limit"):
        device.validate(operation, fields, binding)


def test_terminal_click_keeps_focus_until_last_down_then_can_only_release(window, monkeypatch):
    from screph_input.input_devices.errors import InputCancelled
    from screph_input.pointer_progress import PointerProgress

    _, device, _, physical = window
    api = device._actuator._api
    focus = [11, 22, 33]
    monkeypatch.setattr(desktop, "foreground_identity", lambda: tuple(focus))
    api._safety.enable_cursor_takeover(True, pause_on_focus_loss=True)
    physical.cursor = (5, 6)
    points = []
    down = physical.mouse_down

    def exit_on_click(button):
        assert api._safety.pause.resume_target == tuple(focus)
        down(button)
        focus[0] += 1

    monkeypatch.setattr(physical, "mouse_down", exit_on_click)
    progress = PointerProgress()
    api.click_in_area((5, 6, 1, 1), move=False, progress=progress, terminal=True,
                      before_dispatch=lambda: points.append(tuple(focus)))
    assert points == [(11, 22, 33)] and progress.release == "confirmed"
    assert not physical._pressed_mouse_buttons and api._safety.pause.resume_target is None
    assert api._safety.pause.cursor_takeover_enabled and not api._safety.pause.requested.is_set()
    with pytest.raises(InputCancelled):
        api.press_key("o")
    with pytest.raises(ValueError, match="Terminal"):
        api.click_in_area((5, 6, 1, 1), clicks=2, terminal=True)


def _quiet_guard(observer):
    from runtime.host_execution.window_guard import WindowGuard
    guard = object.__new__(WindowGuard)
    guard.activity, guard.observer = (100, False), observer
    return guard


def test_own_neutral_pointer_report_is_not_operator_activity():
    """The FakerInput zero report of our own command moves GetLastInputInfo before a click."""
    explained = []
    observer = SimpleNamespace(explains=lambda tick: explained.append(tick) or tick == 140)
    guard = _quiet_guard(observer)
    desk = SimpleNamespace(input_activity=lambda: (140, False), focus_controls_held=lambda: False)
    assert guard._unchanged_activity(desk) and guard.activity == (140, False) and explained == [140]
    # The next sample compares with the accepted tick and needs no observer.
    assert guard._unchanged_activity(desk) and explained == [140]


@pytest.mark.parametrize("case", ["foreign", "held_key", "held_button", "no_observer", "no_sample"])
def test_real_operator_input_still_pauses(case):
    observer = SimpleNamespace(explains=lambda tick: case != "foreign")
    guard = _quiet_guard(None if case == "no_observer" else observer)
    if case == "no_sample":
        guard.activity = None
    desk = SimpleNamespace(input_activity=lambda: (180, case == "held_button"),
                           focus_controls_held=lambda: case == "held_key")
    assert not guard._unchanged_activity(desk) and guard.activity in ((100, False), None)
    unchanged = SimpleNamespace(input_activity=lambda: (100, False), focus_controls_held=lambda: True)
    if case != "no_sample":
        assert guard._unchanged_activity(unchanged)


def test_observer_attributes_only_a_last_tick_that_is_our_own_report():
    from runtime.host_execution import release_observer as module
    observer = object.__new__(module.ReleaseObserver)
    observer._loss, observer._last, observer._scope = None, module.perf_counter_ns(), "window"
    observer._own_tick = 1_000
    assert observer.explains(1_000, wait_ns=0) and observer.explains(990, wait_ns=0)
    # A key or foreign mouse after our report moves the OS tick past it.
    assert not observer.explains(1_016, wait_ns=0)
    # Input long before our report is not explained by it either.
    assert not observer.explains(1_000 - module.OWN_REPORT_DELAY_MS - 1, wait_ns=0)
    observer._own_tick = 5
    assert observer.explains(0xFFFFFFF0, wait_ns=0)
    observer._own_tick = None
    assert not observer.explains(1_000, wait_ns=0)
    observer._own_tick = 1_000
    observer._loss = module.ControlLoss("window.operator_active", 1)
    assert not observer.explains(1_000, wait_ns=0)


def test_observer_waits_briefly_for_its_own_report_message():
    from threading import Timer
    from runtime.host_execution import release_observer as module
    observer = object.__new__(module.ReleaseObserver)
    observer._loss, observer._last, observer._scope, observer._own_tick = None, module.perf_counter_ns(), "window", None
    Timer(.02, lambda: setattr(observer, "_own_tick", 500)).start()
    assert observer.explains(498, wait_ns=1_000_000_000)


def test_checks_precede_input_and_stop_cuts_the_scroll(window):
    commands, device, binding, physical = window
    area = [1, 2, 1, 1]
    with pytest.raises(Refused, match="operation_denied"):
        commands.click(RIGHT_CLICK, area, reason="test")
    for ticks in (0, 1.0, False, "3"):
        with pytest.raises(Refused, match="invalid_scroll"):
            commands.scroll(SCROLL, area, ticks, reason="test")
        with pytest.raises(Refused, match="invalid_scroll"):
            device.validate(SCROLL, dict(area=area, element="control", ticks=ticks), binding)
    with pytest.raises(Refused, match="invalid_click"):
        device.validate(CTRL_CLICK, dict(area=area, element="control", modifiers=["ALT"]), binding)
    assert not physical.events
    physical.cursor = (11, 22)
    guards = []

    def check(phase):
        guards.append(phase)
        if len(guards) == 2:
            raise Refused("execution.stopped")

    with pytest.raises(Interrupted, match="stopped"):
        device.perform(SCROLL, dict(area=area, element="control", ticks=5), binding, check)
    assert guards == ["applying", "applying"]
    assert sum(e[0] == protocol.FLAG_SCROLL for e in physical.events) == 1
    assert not any(e[0] == "move" for e in physical.events)


def test_activity_sample_after_input_waits_for_our_last_report():
    """A key-up that reaches the OS after the sample must not make the next command refused."""
    from runtime.host_execution import window_device

    now = [0.]
    ticks = iter([(10, False), (10, False), (12, False), (12, False)] + [(12, False)] * 100)
    desk = SimpleNamespace(input_activity=lambda: next(ticks))

    def sleep(seconds):
        now[0] += seconds

    assert window_device.settled_activity(desk, clock=lambda: now[0], sleep=sleep) == (12, False)
    assert now[0] >= window_device.SETTLE_S
    moving = iter(range(1000))
    busy = SimpleNamespace(input_activity=lambda: (next(moving), False))
    now[0] = 0.
    window_device.settled_activity(busy, clock=lambda: now[0], sleep=sleep)
    assert now[0] <= window_device.SETTLE_MAX_S + window_device.SETTLE_POLL_S
