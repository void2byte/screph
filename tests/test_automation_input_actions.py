from tests.input_safety_test_support import isolated_input_safety
"""Input regressions use owned fake transports and never emit desktop input."""

from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from screph_input import actuation
from screph_input.pointer_progress import PointerProgress
from screph_input.settings_specs import CLICK_HOLD_SPEC
from screph_input import preflight
from screph_input.input_devices import (
    actions, hid_transport, protocol, wrapper, relative_input, emergency, windows_keyboard_layout,
)
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from screph_input.input_devices.relative_input import RelativeInputEmulator
from screph_input.input_devices.motion import RecordedDragPath, ScreenMotionPlan
from screph_input.input_devices.text_mapping import text_keys
from screph_input.settings import default_input_emulation_settings
from screph_input.backend_profiles import get_gui_input_backend_profile


class Device(RelativeInputEmulator):
    def __init__(self):
        super().__init__()
        self.events = []
        self.opened = False
        self.on_send = None
        self.cursor = (0, 0)

    def initialize(self):
        self._check_cancelled()
        if not self.opened:
            self.events.append("open")
        self.opened = True
        return True

    def validate_target(self, x, y):
        if not 0 <= x < 200 or not 0 <= y < 200:
            raise ValueError("Target outside test display")

    def move_to(self, x, y):
        self._check_cancelled()
        self.cursor = (x, y)
        self.events.append(("move", x, y))

    def get_cursor_position(self):
        return self.cursor

    def list_monitors(self):
        return [{"id": "test", "rect": (0, 0, 200, 200)}]

    def prepare_drag_path(self, x, y, duration):
        self._check_cancelled()
        commands = ((x - self.cursor[0], y - self.cursor[1], duration * 1000),)
        plan = ScreenMotionPlan(commands, (), (self.list_monitors()[0]["rect"],))
        return RecordedDragPath(self.cursor, (x, y), plan)

    def replay_drag_path(self, path):
        self._check_cancelled()
        for dx, dy, _delay in path.screen_plan.commands:
            self._send_command(protocol.FLAG_MOVE, x=dx, y=dy)
            self.cursor = (self.cursor[0] + dx, self.cursor[1] + dy)
        self._check_cancelled()

    def _send_command(self, flag, **values):
        if flag not in (protocol.FLAG_KEYRELEASE, protocol.FLAG_MOUSERELEASE):
            self._check_cancelled()
        self.events.append((flag, values))
        if self.on_send:
            self.on_send(flag, values)

    def cleanup(self):
        for key in tuple(self._pressed_keys):
            self.key_up(key)
        for button in tuple(self._pressed_mouse_buttons):
            self._send_command(protocol.FLAG_MOUSERELEASE, key=button)
            self._pressed_mouse_buttons.discard(button)
        if self.opened:
            self.events.append("close")
        self.opened = False


@pytest.fixture
def input_owner(monkeypatch):
    settings = default_input_emulation_settings()
    monkeypatch.setattr(wrapper, "load_input_emulation_settings", lambda **_kw: dict(settings))
    monkeypatch.delenv("AM_CONTROL_FILE", raising=False)
    device = Device()
    device.foreground_layout = windows_keyboard_layout.ForegroundTextLayout(1, 2, 3, 0x04090409)
    monkeypatch.setattr(windows_keyboard_layout, "_read_foreground", lambda: device.foreground_layout)
    owner = actions.InputActions(emulator=wrapper.InputEmulatorWrapper(hid_backend=device))
    yield owner, device, settings
    owner.close()


def fast_typing(monkeypatch, owner, device):
    monkeypatch.setattr(owner, "_wait", lambda _seconds: owner._check())
    monkeypatch.setattr(device, "_wait", lambda _seconds: device._check_cancelled())


def pressed(device):
    return [event[1]["key"] for event in device.events
            if isinstance(event, tuple) and event[0] == protocol.FLAG_KEYPRESS]


@pytest.mark.parametrize('key',['CTRL','W'])
def test_modifier_click_holds_key_only_for_the_button_press(input_owner, monkeypatch,key):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    observed = []
    original = device.mouse_down
    def down(button):
        observed.append(set(device._pressed_keys))
        return original(button)
    monkeypatch.setattr(device, 'mouse_down', down)
    owner.click_in_area((10, 10, 1, 1), modifiers=(key,), pause_before=0, pause_after=0)
    assert observed and all(observed)
    if key=='W':assert observed==[{ord('w')}]
    assert not device._pressed_keys and not device._pressed_mouse_buttons


@pytest.mark.parametrize('key',['CTRL','W'])
def test_modifier_click_releases_key_when_mouse_dispatch_fails(input_owner, monkeypatch,key):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    def fail(button):
        assert device._pressed_keys
        raise InputEmulationError('unknown button result')
    monkeypatch.setattr(device, 'mouse_down', fail)
    with pytest.raises(InputEmulationError, match='unknown button'):
        owner.click_in_area((10, 10, 1, 1), modifiers=(key,))
    assert not device._pressed_keys and not device._pressed_mouse_buttons


@pytest.mark.parametrize("operation", [
    lambda api: api.scroll(1, direction="right", x=100, y=100),
    lambda api: api.click_in_area((10, 10, 1, 1), button="x1"),
    lambda api: api.drag_from_to((10, 10, 1, 1), (300, 300, 1, 1)),
    lambda api: api.press_hotkey("ctrl", "no_such_key"),
    lambda api: api.type_text("abc\u2603"),
    lambda api: api.click_in_area((1.2, 0, 10, 10)),
    lambda api: api.click_in_area((10, 10, 1, 1), modifiers=('NO_KEY',)),
    lambda api: api.click_in_area((10, 10, 1, 1), modifiers=('CTRL', 'CTRL')),
    lambda api: api.scroll(-1),
])
def test_validation_precedes_all_input(input_owner, operation):
    owner, device, _settings = input_owner
    with pytest.raises((ValueError, InputEmulationError)):
        operation(owner)
    assert device.events == []
    assert not owner._cancel.is_set()


def test_click_dispatch_guard_type_is_validated_before_backend_creation(input_owner, monkeypatch):
    owner, device, _settings = input_owner
    with pytest.raises(TypeError, match="before_dispatch"):
        owner.click_in_area((10, 10, 1, 1), before_dispatch=False)
    assert not device.events
    live = actuation.LiveGuiActuator({"allow_live_actuation": True})
    monkeypatch.setattr(live, "_input_api", lambda: pytest.fail("created API before validating guard"))
    with pytest.raises(TypeError, match="before_dispatch"):
        live.click_area((10, 10, 1, 1), before_dispatch="not a callable")


def test_click_guard_runs_after_prepare_and_before_every_button_press(input_owner, monkeypatch):
    owner, device, _settings = input_owner
    fast_typing(monkeypatch, owner, device)
    owner.click_in_area((10, 20, 1, 1), clicks=2, pause_before=0, pause_after=0,
                        before_dispatch=lambda: device.events.append("guard"))
    assert device.events[0:3] == ["open", "guard", ("move", 10, 20)]
    presses = [i for i, row in enumerate(device.events)
               if isinstance(row, tuple) and row[0] == protocol.FLAG_MOUSEPRESS]
    assert len(presses) == 2
    assert all(device.events[index - 1] == "guard" for index in presses)
    assert device.events.count("guard") == 3


def test_public_live_actuator_forwards_guard_to_same_owned_input_api(input_owner, monkeypatch):
    owner, device, _settings = input_owner
    fast_typing(monkeypatch, owner, device)
    live = actuation.LiveGuiActuator({"allow_live_actuation": True})
    live._api = owner  # Inject the fake transport; never resolve a real device.
    checks = []
    live.click_area((10, 20, 1, 1), button="left", clicks=1, interval=0,
                    pause_before=0, pause_after=0, before_dispatch=lambda: checks.append("guard"))
    assert checks == ["guard", "guard"]
    assert any(isinstance(row, tuple) and row[0] == protocol.FLAG_MOUSEPRESS for row in device.events)
    live.close()


@pytest.mark.parametrize("use_public_api", [False, True])
@pytest.mark.parametrize(("pauses", "before", "after"), [
    ({}, .045, .055),
    ({"pause_before": 0}, 0, .045),
    ({"pause_before": .05, "pause_after": .23}, .05, .23),
])
def test_click_and_drag_optional_pauses_are_separate_from_button_holds(
        input_owner, monkeypatch, use_public_api, pauses, before, after):
    from screph_input import input_controller

    owner, device, _ = input_owner
    live = actuation.LiveGuiActuator({"allow_live_actuation": True})
    live._api = owner
    api = input_controller if use_public_api else owner
    waits = []

    def wait(seconds):
        waits.append((seconds, device.cursor, bool(device._pressed_mouse_buttons)))

    draws = []

    def uniform(low, high):
        if (low, high) == (.045, .055):
            draws.append(True)
            return low if len(draws) % 2 else high
        return (low + high) / 2

    monkeypatch.setattr(actions.random, "uniform", uniform)
    monkeypatch.setattr(owner, "_wait", wait)
    with actuation.gui_actuator_scope(live):
        api.click_in_area((10, 20, 1, 1), **pauses)
        assert waits[0] == (before, (10, 20), False)
        assert waits[1][2] and waits[1][0] > 0
        assert waits[2:] == [(after, (10, 20), False)]
        assert len(draws) == 2 - len(pauses)
        draws.clear()
        waits.clear()
        api.drag_from_to((40, 20, 1, 1), (90, 20, 1, 1), **pauses)
        assert waits[0] == (before, (10, 20), False)
        assert .070 <= waits[1][0] <= .100 and waits[1][1:] == ((40, 20), True)
        assert .350 <= waits[2][0] <= .500 and waits[2][1:] == ((90, 20), True)
        assert waits[3:] == [(after, (90, 20), False)]
        assert len(draws) == 2 - len(pauses)


@pytest.mark.parametrize("drift_at", ["late_guard", "pause", "between_clicks"])
def test_cursor_drift_after_verified_movement_aborts_without_reposition_or_next_press(input_owner, monkeypatch, drift_at):
    owner, device, _settings = input_owner
    guards = []

    def guard():
        guards.append(device.cursor)
        if drift_at == "late_guard" and len(guards) == 2:
            device.cursor = (80, 90)

    def wait(seconds):
        owner._check()
        if drift_at == "pause" and seconds == .2:
            device.cursor = (80, 90)

    def on_send(flag, _values):
        if drift_at == "between_clicks" and flag == protocol.FLAG_MOUSERELEASE:
            device.cursor = (80, 90)

    monkeypatch.setattr(owner, "_wait", wait)
    device.on_send = on_send
    with pytest.raises(InputEmulationError, match="cursor moved away before button press"):
        owner.click_in_area((10, 20, 1, 1), clicks=2, pause_before=.2, pause_after=0,
                            before_dispatch=guard if drift_at != "pause" else None)
    presses = [row for row in device.events if isinstance(row, tuple) and row[0] == protocol.FLAG_MOUSEPRESS]
    assert len(presses) == (1 if drift_at == "between_clicks" else 0)
    assert [row for row in device.events if isinstance(row, tuple) and row[0] == "move"] == [("move", 10, 20)]
    assert not device._pressed_mouse_buttons


def test_stable_cursor_within_existing_precision_keeps_press_duration_and_release(input_owner, monkeypatch):
    owner, device, _settings = input_owner
    waits, guards = [], []
    monkeypatch.setattr(owner, "_wait", lambda seconds: (owner._check(), waits.append(seconds)))

    def guard():
        guards.append(device.cursor)
        if len(guards) == 2:
            device.cursor = (11, 19)  # Existing one-pixel arrival tolerance.

    assert owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0,
                               before_dispatch=guard) == (10, 20)
    button_events = [row for row in device.events if isinstance(row, tuple) and row[0] in (protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE)]
    assert button_events == [(protocol.FLAG_MOUSEPRESS, {"key": 1}), (protocol.FLAG_MOUSERELEASE, {"key": 1})]
    assert any(wait >= CLICK_HOLD_SPEC.default_value() * .85 for wait in waits)
    assert not device._pressed_mouse_buttons


@pytest.mark.parametrize("changed_at", ["initialize", "move", "pause", "second_press"])
def test_late_guard_failure_prevents_unsafe_press_and_cleans_owner(input_owner, monkeypatch, changed_at):
    owner, device, _settings = input_owner
    stale = threading.Event()
    initialize, move = device.initialize, device.move_to

    def guarded_initialize():
        result = initialize()
        if changed_at == "initialize":
            stale.set()
        return result

    def guarded_move(x, y):
        move(x, y)
        if changed_at == "move":
            stale.set()

    def guarded_wait(seconds):
        if changed_at == "pause" and seconds == .2:
            stale.set()
        owner._check()

    def observe_release(flag, _values):
        if changed_at == "second_press" and flag == protocol.FLAG_MOUSERELEASE:
            stale.set()

    def require_current():
        if stale.is_set():
            raise RuntimeError("target changed")

    monkeypatch.setattr(device, "initialize", guarded_initialize)
    monkeypatch.setattr(device, "move_to", guarded_move)
    monkeypatch.setattr(owner, "_wait", guarded_wait)
    device.on_send = observe_release
    with pytest.raises(RuntimeError, match="target changed"):
        owner.click_in_area((10, 20, 1, 1), clicks=2, pause_before=.2, pause_after=0,
                            before_dispatch=require_current)
    presses = [row for row in device.events if isinstance(row, tuple) and row[0] == protocol.FLAG_MOUSEPRESS]
    assert len(presses) == (1 if changed_at == "second_press" else 0)
    assert not device._pressed_mouse_buttons
    assert not device.opened and device.events[-1] == "close"
    assert owner._cancel.is_set()


def test_click_guard_rechecks_after_waiting_for_shared_operation_lock(input_owner):
    owner, device, _settings = input_owner
    started, changed = threading.Event(), threading.Event()
    checks = []

    def require_current():
        checks.append(changed.is_set())
        if changed.is_set():
            raise RuntimeError("target changed while waiting for input")

    def execute():
        started.set()
        owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0,
                            before_dispatch=require_current)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with actions._INPUT_OPERATION_LOCK:
            pending = pool.submit(execute)
            assert started.wait(2)
            assert not device.events
            changed.set()
        with pytest.raises(RuntimeError, match="while waiting"):
            pending.result(timeout=2)
    assert checks == [True]
    assert device.events == ["open", "close"]


@pytest.fixture
def pointer_owner(input_owner, monkeypatch):
    """Exercise the real movement boundary with an in-memory cursor and no desktop reports."""
    owner, device, _ = input_owner
    for name in ("move_to", "replay_drag_path"):
        monkeypatch.setattr(device, name, getattr(RelativeInputEmulator, name).__get__(device))
    monkeypatch.setattr(device, "_prepare_windows_movement", lambda: None)
    monkeypatch.setattr(device, "_commands_for_delta", lambda delta, start:
                        ScreenMotionPlan(((*delta, 1),), (), (device.list_monitors()[0]["rect"],)))

    def move(plan, start):
        x, y = start
        for dx, dy, _ in plan.commands:
            x, y = x + dx, y + dy
        device.cursor = x, y

    monkeypatch.setattr(device, "_send_movement_commands", move)
    monkeypatch.setattr(device, "_wait_for_cursor", lambda target, **kw: device.cursor == target)
    return owner, device


@pytest.mark.parametrize("cancel_at", [None, "press", "settle", "hold"])
@pytest.mark.parametrize("edge", [0, 1])
def test_drag_settles_after_both_paths_then_holds_before_release(pointer_owner, monkeypatch, cancel_at, edge):
    owner, device = pointer_owner
    waits = []
    samples = []
    cancel_sample = {"press": 2, "settle": 3, "hold": 4}.get(cancel_at)

    def uniform(low, high):
        samples.append((low, high))
        return (low, high)[edge]

    def wait(seconds):
        waits.append((seconds, device.cursor, bool(device._pressed_mouse_buttons)))
        if device._pressed_mouse_buttons and len(samples) == cancel_sample:
            raise InputCancelled("cancel during drag")

    monkeypatch.setattr(actions.random, "uniform", uniform)
    monkeypatch.setattr(owner, "_wait", wait)
    monkeypatch.setattr(device, "_wait", wait)

    def drag():
        owner.drag_from_to((10, 20, 1, 1), (80, 20, 1, 1), pause_before=0,
                           duration=.01, pause_after=.1)

    if cancel_at:
        with pytest.raises(InputCancelled, match="during drag"):
            drag()
    else:
        drag()
    expected_samples = [(.070, .100)] * 3 + [(.350, .500)]
    assert samples == expected_samples[:cancel_sample]
    short, long = (.070, .100)[edge], (.350, .500)[edge]
    expected = [(0, (0, 0), False),
                (short, (10, 20), False),  # approach complete
                (short, (10, 20), True),   # pressed, no drag motion yet
                (short, (80, 20), True),   # movement complete
                (long, (80, 20), True),    # extra hold before release
                (.1, (80, 20), False)]
    assert waits == (expected[:cancel_sample + 1] if cancel_at else expected)
    assert device.cursor == ((10, 20) if cancel_at == "press" else (80, 20))
    assert [v[0] for v in device.events if isinstance(v, tuple) and v[0] in
            (protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE)] == [
                protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE]
    assert not device._pressed_mouse_buttons


@pytest.mark.parametrize("operation", ["move", "relative", "area", "click", "scroll"])
def test_motion_settles_before_return_or_late_guard_even_with_zero_pauses(pointer_owner, monkeypatch, operation):
    owner, device = pointer_owner
    order = []

    def guard():
        order.append(("guard", device.cursor))

    def wait(seconds):
        if seconds and not device._pressed_mouse_buttons:
            order.append(("wait", device.cursor, seconds))

    monkeypatch.setattr(owner, "_wait", wait)
    monkeypatch.setattr(device, "_wait", wait)
    if operation == "move":
        owner.move_to(10, 20)
    elif operation == "relative":
        owner.move_relative(10, 20)
    elif operation == "area":
        owner.move_to_area((10, 20, 1, 1), pause_after=0)
    elif operation == "click":
        owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0, before_dispatch=guard)
    else:
        owner.scroll(1, x=10, y=20, pause_after=0, before_dispatch=guard)
    if operation in ("click", "scroll"):
        assert order[0] == ("guard", (0, 0)) and order[2] == ("guard", (10, 20))
    settles = [row for row in order if row[0] == "wait" and .070 <= row[2] <= .100]
    assert len(settles) == 1 and settles[0][1] == (10, 20)


def test_cancellation_during_pointer_settle_prevents_click(pointer_owner, monkeypatch):
    owner, device = pointer_owner

    def wait(seconds):
        if .070 <= seconds <= .100:
            owner._cancel.set()
        owner._check()

    monkeypatch.setattr(device, "_wait", wait)
    with pytest.raises(InputCancelled):
        owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0)
    assert device.cursor == (10, 20)
    assert not any(isinstance(v, tuple) and v[0] == protocol.FLAG_MOUSEPRESS for v in device.events)


def test_stationary_click_has_no_motion_settle(pointer_owner, monkeypatch):
    owner, device = pointer_owner
    waits = []
    monkeypatch.setattr(device, "_wait", lambda seconds: pytest.fail("unexpected motion"))
    monkeypatch.setattr(owner, "_wait", lambda seconds: waits.append(bool(device._pressed_mouse_buttons)) if seconds else None)
    owner.click_in_area((0, 0, 1, 1), move=False, pause_before=0, pause_after=0)
    assert waits == [True]


def test_record_guard_runs_once_and_common_api_never_serializes_it():
    import json
    from screph_input.input_controller import click_in_area

    recording = actuation.RecordingGuiActuator()
    checks = []
    with actuation.gui_actuator_scope(recording):
        click_in_area((10, 20, 1, 1), clicks=3,
                      modifiers=('CTRL',), before_dispatch=lambda: checks.append("guard"))
    assert checks == ["guard"] and len(recording.records) == 1
    assert "before_dispatch" not in recording.records[0].payload
    assert recording.records[0].payload['modifiers']==('CTRL',)
    json.dumps(recording.records[0].payload)

    def reject():
        raise RuntimeError("record proposal expired")

    with actuation.gui_actuator_scope(recording):
        with pytest.raises(RuntimeError, match="expired"):
            click_in_area((10, 20, 1, 1), before_dispatch=reject)
    assert len(recording.records) == 1
    recording.close()


def test_menu_snapshot_is_stable_through_text_and_applies_next_action(input_owner, monkeypatch):
    owner, device, settings = input_owner
    fast_typing(monkeypatch, owner, device)
    device.on_send = lambda *_args: settings.update(keyboard_layout="ru_RU")
    owner.type_text("ab")
    assert pressed(device) == [ord("a"), ord("b")]
    device.on_send = None
    device.foreground_layout = windows_keyboard_layout.ForegroundTextLayout(1, 2, 3, 0x04190419)
    owner.type_text("аб")
    assert pressed(device)[-2:] == [ord("f"), ord(",")]


@pytest.mark.parametrize("factor,speed,multiplier", [
    (1.0, "medium", 1.0), (0.5, "medium", 0.5),
    (2.0, "medium", 2.0), (0.5, "fast", 0.25),
])
def test_typing_speed_scales_key_hold_and_inter_key_gap(input_owner, monkeypatch,
                                                       factor, speed, multiplier):
    owner, device, _settings = input_owner
    holds, gaps = [], []
    monkeypatch.setattr(device, "_wait", holds.append)
    monkeypatch.setattr(owner, "_wait", gaps.append)
    owner.set_global_typing_speed_factor(factor)
    owner.type_text("ab", typing_speed=speed)
    assert holds == pytest.approx([0.1 * multiplier] * 2)
    assert gaps == pytest.approx([0.05 * multiplier] * 2)
    assert pressed(device) == [ord("a"), ord("b")]
    assert not device._pressed_keys


@pytest.fixture
def recorded_drag(input_owner, monkeypatch):
    """Real planner/replay and safety with a physical fake, no OS/device IO."""
    from screph_input.mouse_tracks import MouseTrack

    owner, device, settings = input_owner
    now, snapshots, replays = [0.0], [], []
    device._tracks = [MouseTrack(((0, 0), (60, 18), (120, -12), (180, 0)),
                                (0, 1000, 2000, 3000))]
    monkeypatch.setattr(relative_input.time, "perf_counter", lambda: now[0])
    monkeypatch.setattr(device, "_prepare_windows_movement", lambda: None)
    monkeypatch.setattr(device, "refresh_windows_mouse_tuning", lambda **_kw: None)
    monkeypatch.setattr(device, "prepare_drag_path", RelativeInputEmulator.prepare_drag_path.__get__(device))
    monkeypatch.setattr(device, "replay_drag_path", RelativeInputEmulator.replay_drag_path.__get__(device))

    def wait(seconds):
        device._check_cancelled()
        now[0] += seconds
        device._check_cancelled()

    send = device._send_command

    def physical_send(flag, **values):
        snapshots.append((flag, tuple(device._pressed_mouse_buttons), device._settings(),
                          owner.input_emulator._action_settings is not None))
        send(flag, **values)
        if flag == protocol.FLAG_MOVE:
            device.cursor = (device.cursor[0] + values["x"], device.cursor[1] + values["y"])
            now[0] += .0075

    replay = device._send_movement_commands

    def once(plan, start):
        commands = plan.commands if isinstance(plan, relative_input.ScreenMotionPlan) else tuple(plan)
        replays.append((commands, start))
        return replay(plan, start)

    monkeypatch.setattr(device, "_wait", wait)
    monkeypatch.setattr(owner, "_wait", wait)
    monkeypatch.setattr(device, "_send_command", physical_send)
    monkeypatch.setattr(device, "_send_movement_commands", once)
    return owner, device, settings, now, snapshots, replays


def test_drag_checks_requested_grab_and_path_origin_against_one_position(recorded_drag, monkeypatch):
    owner, device, _settings, _now, snapshots, replays = recorded_drag
    evidence = PointerProgress()
    # The approach landed one pixel to the right. A fresh position one pixel
    # to the left is close to the request, but too far from the actual origin.
    monkeypatch.setattr(device, "move_to", lambda x, y: setattr(device, "cursor", (x + 1, y)))
    positions = iter([(9, 30), (11, 30)])

    def guard():
        if evidence.phase == "applying":
            monkeypatch.setattr(device, "get_cursor_position", lambda: next(positions))

    with pytest.raises(InputEmulationError, match="moved away before drag button press"):
        owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), before_dispatch=guard, progress=evidence)
    assert not snapshots and not replays
    assert next(positions) == (11, 30)


def test_changed_layout_during_drag_guard_blocks_press(recorded_drag, monkeypatch):
    owner, device, _settings, _now, snapshots, replays = recorded_drag
    evidence = PointerProgress()

    def guard():
        if evidence.phase == "applying":
            monkeypatch.setattr(device, "list_monitors", lambda: [{"id": "test", "rect": (0, 0, 150, 200)}])

    with pytest.raises(InputEmulationError, match="layout changed"):
        owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), before_dispatch=guard, progress=evidence)
    assert not snapshots and not replays
    assert evidence.release == "not_held"


@pytest.mark.parametrize("factor", [1.0, 2.0])
def test_drag_has_one_recorded_playback_duration_snapshot_and_generation(recorded_drag, monkeypatch, factor):
    owner, device, settings, now, snapshots, replays = recorded_drag
    tickets, choices = [], []
    reserve, select = owner._safety.reserve_ticket, device._select_prepared_track

    def reserve_once(**kwargs):
        ticket = reserve(**kwargs)
        tickets.append(ticket)
        return ticket

    def select_once(distance):
        choices.append(distance)
        return select(distance)

    monkeypatch.setattr(owner._safety, "reserve_ticket", reserve_once)
    monkeypatch.setattr(device, "_select_prepared_track", select_once)
    device._mouse_speed_factor = factor
    device.on_send = lambda flag, _values: settings.update(connection_mode="serial") if flag == protocol.FLAG_MOVE else None
    assert owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), duration=.7,
                              pause_before=0, pause_after=0) == ((10, 30), (190, 30))
    assert len(tickets) == len(choices) == len(replays) == 1
    commands, anchor = replays[0]
    assert anchor == (10, 30)
    paced_ms = protocol.MOTION_MIN_INTERVAL_SECONDS * 1000
    assert 700 * factor - 1e-9 <= sum(row[2] for row in commands) <= 700 * factor + paced_ms
    assert sum(row[0] for row in commands) == 180 and sum(row[1] for row in commands) == 0
    assert any(row[1] > 0 for row in commands) and any(row[1] < 0 for row in commands)
    assert all(row[2] >= paced_ms - 1e-9 for row in commands)
    moves = [row for row in snapshots if row[0] == protocol.FLAG_MOVE]
    assert moves and all(row[1] == (1,) and row[2]["connection_mode"] == "hid" and row[3] for row in moves)
    assert [e for e in device.events if isinstance(e, tuple) and e[0] == "move"] == [("move", 10, 30)]
    assert len([row for row in snapshots if row[0] == protocol.FLAG_MOUSEPRESS]) == 1
    assert len([row for row in snapshots if row[0] == protocol.FLAG_MOUSERELEASE]) == 1
    assert not device._pressed_mouse_buttons and max(abs(a-b) for a,b in zip(device.cursor, (190, 30))) <= 1
    assert now[0] < 3  # No per-waypoint full recording or repeated final settle.


def test_one_click_reports_release_and_late_guards(recorded_drag):
    owner, device, *_ = recorded_drag
    evidence, guards = PointerProgress(), []
    owner.click_in_area((10, 30, 1, 1), progress=evidence,
                        before_dispatch=lambda: guards.append((evidence.phase, evidence.release)))
    assert guards == [("moving", "not_held"), ("applying", "not_held")]
    assert (evidence.phase, evidence.release) == ("clicked", "confirmed")
    for opts in (dict(modifiers=("CTRL",)), dict(button="right"), dict(clicks=2)):
        evidence = PointerProgress()
        owner.click_in_area((10, 30, 1, 1), progress=evidence, **opts)
        assert (evidence.phase, evidence.release) == ("clicked", "confirmed")
    for opts in (dict(modifiers=("SHIFT",), clicks=2), dict(clicks=3)):
        with pytest.raises(ValueError, match="unmodified"):
            owner.click_in_area((10, 30, 1, 1), progress=PointerProgress(), **opts)
    assert not device._pressed_mouse_buttons


def test_pointer_progress_keeps_uncertain_ctrl_release_and_checks_every_scroll_tick(recorded_drag, monkeypatch):
    owner, device, *_ = recorded_drag
    evidence, guards = PointerProgress(), []
    owner.scroll(3, x=10, y=30, progress=evidence, before_dispatch=lambda: guards.append(evidence.phase))
    assert guards == ["moving", "applying", "applying", "applying"]
    assert evidence.release == "not_held"
    evidence = PointerProgress()
    release = device.key_up
    monkeypatch.setattr(device, "key_up", lambda key: release(key) and False)
    owner.click_in_area((10, 30, 1, 1), modifiers=("CTRL",), progress=evidence)
    assert evidence.release == "unknown"


def test_drag_reports_dispatch_and_release_without_reusing_evidence(recorded_drag):
    owner, device, *_ = recorded_drag
    evidence, guards = PointerProgress(), []
    start, end = (10, 30, 1, 1), (190, 30, 1, 1)
    owner.drag_from_to(start, end, progress=evidence,
                       before_dispatch=lambda: guards.append((evidence.phase, evidence.release)))
    assert guards == [("moving", "not_held"), ("applying", "not_held")]
    assert (evidence.phase, evidence.release) == ("dropped", "confirmed")
    with pytest.raises(ValueError, match="fresh"):
        owner.drag_from_to(start, end, progress=evidence)
    assert not device._pressed_mouse_buttons


def test_failed_release_is_not_reported_as_confirmed(recorded_drag, monkeypatch):
    owner, device, *_ = recorded_drag
    evidence = PointerProgress()
    release = device.mouse_up

    def failed_ack(button):
        release(button)
        raise InputEmulationError("release ACK lost")

    monkeypatch.setattr(device, "mouse_up", failed_ack)
    with pytest.raises(InputEmulationError, match="ACK"):
        owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), progress=evidence)
    assert (evidence.phase, evidence.release) == ("dragging", "unknown")


@pytest.mark.parametrize("failure", ["cancel", "panic", "lost_ack"])
def test_drag_partial_playback_releases_once_and_never_reissues_ticket(recorded_drag, monkeypatch, failure):
    owner, device, _settings, _now, snapshots, replays = recorded_drag
    reserve, tickets = owner._safety.reserve_ticket, []

    def reserve_once(**kwargs):
        ticket = reserve(**kwargs)
        tickets.append(ticket)
        return ticket

    def fail(flag, _values):
        if flag != protocol.FLAG_MOVE:
            return
        if failure == "cancel":
            owner._cancel.set()
        elif failure == "panic":
            owner._safety.latch("test drag panic")
        else:
            raise InputEmulationError("MOVE ACK lost")

    monkeypatch.setattr(owner._safety, "reserve_ticket", reserve_once)
    device.on_send = fail
    expected = emergency.InputEmergencyStopped if failure == "panic" else InputCancelled if failure == "cancel" else InputEmulationError
    evidence = PointerProgress()
    with pytest.raises(expected):
        owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), duration=.7,
                           pause_before=0, pause_after=0, progress=evidence)
    assert (evidence.phase, evidence.release) == ("dragging", "confirmed")
    assert len(tickets) == len(replays) == 1
    assert len([row for row in snapshots if row[0] == protocol.FLAG_MOVE]) == 1
    assert len([row for row in snapshots if row[0] == protocol.FLAG_MOUSERELEASE]) == 1
    assert not device._pressed_mouse_buttons


def test_drag_cancel_during_endpoint_correction_still_releases(recorded_drag, monkeypatch):
    owner, device, _settings, _now, snapshots, _replays = recorded_drag
    replay, correction = device._send_movement_commands, [False]

    def residual(commands, start):
        replay(commands, start)
        device.cursor = (device.cursor[0] - 3, device.cursor[1])
        correction[0] = True

    def cancel_tail(flag, _values):
        if correction[0] and flag == protocol.FLAG_MOVE:
            owner._cancel.set()

    monkeypatch.setattr(device, "_send_movement_commands", residual)
    device.on_send = cancel_tail
    with pytest.raises(InputCancelled):
        owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), pause_before=0, pause_after=0)
    assert correction[0]
    assert len([row for row in snapshots if row[0] == protocol.FLAG_MOUSERELEASE]) == 1
    assert not device._pressed_mouse_buttons


def test_drag_follows_the_screen_edge_with_only_one_press_and_release(recorded_drag):
    from screph_input.mouse_tracks import MouseTrack

    owner, device, _settings, _now, snapshots, replays = recorded_drag
    device._tracks = [MouseTrack(((0, 0), (90, -100), (180, 0)), (0, 1000, 2000))]
    assert owner.drag_from_to((10, 30, 1, 1), (190, 30, 1, 1), pause_before=0, pause_after=0) == (
        (10, 30), (190, 30))
    assert len(replays) == 1
    commands, anchor = replays[0]
    x, y = anchor
    for dx, dy, _ in commands:
        x, y = x + dx, y + dy
        assert 0 <= x < 1920 and 0 <= y < 1080
    assert (x, y) == (190, 30)
    assert snapshots[0][0] == protocol.FLAG_MOUSEPRESS
    assert [row[0] for row in snapshots if row[0] != protocol.FLAG_MOVE] == [
        protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE]


def test_precise_text_never_inserts_artificial_typo(input_owner, monkeypatch):
    owner, device, settings = input_owner
    fast_typing(monkeypatch, owner, device)
    settings.update(typing_errors=True, typing_random_pauses=True)
    monkeypatch.setattr(actions, "_should_make_typo", lambda: pytest.fail("exact typing generated a typo"))
    owner.type_text("a", error_correction=True)
    assert pressed(device) == [ord("a")]


def test_layout_maps_physical_keys_and_rejects_unsupported_text():
    assert "".join(text_keys("Привет, Ёж! №1", "ru_RU")) == "Ghbdtn? ~;! #1"
    with pytest.raises(InputEmulationError, match="index 0"):
        text_keys("a", "ru_RU")


def test_stop_during_key_hold_releases_and_never_reopens(input_owner):
    owner, device, _settings = input_owner
    down = threading.Event()
    device.on_send = lambda flag, _values: down.set() if flag == protocol.FLAG_KEYPRESS else None
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(owner.type_text, "abc")
        assert down.wait(2)
        owner.close()
        with pytest.raises(InputCancelled):
            future.result(timeout=2)
    assert pressed(device) == [ord("a")]
    assert device._pressed_keys == set()
    assert device.events[-1] == "close"
    with pytest.raises(InputCancelled):
        owner.type_text("d")
    assert device.events.count("open") == 1


def test_uncertain_down_attempt_is_released_without_repeating_action(input_owner, monkeypatch):
    owner, device, _settings = input_owner
    fast_typing(monkeypatch, owner, device)

    def lose_ack(flag, _values):
        if flag == protocol.FLAG_KEYPRESS:
            raise InputEmulationError("ACK lost")

    device.on_send = lose_ack
    with pytest.raises(InputEmulationError, match="ACK lost"):
        owner.press_key("a")
    assert pressed(device) == [ord("a")]
    assert (protocol.FLAG_KEYRELEASE, {"key": ord("a")}) in device.events
    assert not device._pressed_keys
    with pytest.raises(InputCancelled):
        owner.press_key("b")


def test_manager_stop_monitor_interrupts_a_common_input_action(input_owner, monkeypatch):
    from screph_input.control_state import GuiControlStateReader

    owner, device, _settings = input_owner
    requested, down = threading.Event(), threading.Event()
    monkeypatch.setattr(GuiControlStateReader, "from_environment",
                        lambda: SimpleNamespace(stop_requested=requested.is_set))
    device.on_send = lambda flag, _values: down.set() if flag == protocol.FLAG_KEYPRESS else None
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(owner.press_key, "a", 10000)
        assert down.wait(2)
        requested.set()
        with pytest.raises(InputCancelled):
            running.result(timeout=2)
    owner.close()
    assert not device._pressed_keys
    assert not owner._monitor.is_alive()


def test_faker_input_horizontal_wheel_and_extra_button_use_its_transport(monkeypatch):
    from screph_input.input_devices.faker_input import FakerInputInputEmulator

    events = []
    transport = SimpleNamespace(is_open=True, scroll=lambda v, h: events.append(("wheel", v, h)),
                                require_cleanup_complete=lambda: None,
                                mouse_button=lambda button, down: events.append(("button", button, down)),
                                close=lambda **_kw: None)
    device = FakerInputInputEmulator(transport=transport)
    settings = {**default_input_emulation_settings(), "connection_mode": "faker_input"}
    monkeypatch.setattr(wrapper, "load_input_emulation_settings", lambda **_kw: settings)
    monkeypatch.setattr(device, "_apply_runtime_settings", lambda _settings: None)
    monkeypatch.setattr(device, "validate_target", lambda *_args: None)
    monkeypatch.setattr(device, "move_to", lambda *_args: None)
    monkeypatch.setattr(device, "get_cursor_position", lambda: (1, 1))
    owner = actions.InputActions(emulator=wrapper.InputEmulatorWrapper(faker_input_backend=device))
    fast_typing(monkeypatch, owner, device)
    try:
        owner.scroll(2, direction="right")
        owner.click_in_area((1, 1, 1, 1), button="x2", pause_before=0, pause_after=0)
    finally:
        owner.close()
    assert events == [("wheel", 0, 1), ("wheel", 0, 1), ("button", 16, True), ("button", 16, False)]


def test_owners_serialize_complete_sequences_and_close_only_their_handles(input_owner):
    first, first_device, _settings = input_owner
    second_device = Device()
    second = actions.InputActions(emulator=wrapper.InputEmulatorWrapper(hid_backend=second_device))
    entered, release, second_started = threading.Event(), threading.Event(), threading.Event()

    def hold(flag, _values):
        if flag == protocol.FLAG_KEYPRESS:
            entered.set()
            assert release.wait(3)

    first_device.on_send = hold

    def second_action():
        second_started.set()
        second.press_key("b", 0)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(first.press_key, "a", 0)
            assert entered.wait(2)
            b = pool.submit(second_action)
            assert second_started.wait(2)
            assert not second_device.events
            release.set()
            a.result(timeout=2)
            b.result(timeout=2)
        first.close()
        assert second_device.opened
        second.press_key("c", 0)
    finally:
        release.set()
        second.close()


def test_live_actuators_own_distinct_apis_and_preflight_cannot_be_bypassed(monkeypatch):
    first = actuation.LiveGuiActuator({"allow_live_actuation": True, "actuation_preflight_passed": True})
    second = actuation.LiveGuiActuator({"allow_live_actuation": True})
    try:
        assert first._input_api() is not second._input_api()
        assert first._input_api().input_emulator is not second._input_api().input_emulator
        monkeypatch.setattr(preflight, "preflight_gui_actuation", lambda *_a, **_k: SimpleNamespace(
            ready=False, detail="selected device unavailable", repair_hint=None))
        with pytest.raises(actuation.GuiActuationError, match="selected device"):
            first._preflight({"connection_mode": "hid"})
    finally:
        first.close()
        second.close()


@pytest.mark.parametrize("serial, count, ready", [("wanted", 1, False), ("actual", 2, False), ("actual", 1, True)])
def test_hid_preflight_and_open_resolve_the_same_exact_device(monkeypatch, serial, count, ready):
    settings = default_input_emulation_settings()
    settings["hid_serial_number"] = serial
    row = {"serial_number": "actual", "path": b"fake", "usage_page": settings["hid_usage_page"],
           "usage": settings["hid_usage"], "interface_number": settings["hid_interface_number"]}
    monkeypatch.setattr(hid_transport, "enumerate_hid_control_devices", lambda *_args: [row.copy() for _ in range(count)])
    report = preflight._probe_hid_control_device(actuation.ActuationMode.LIVE, get_gui_input_backend_profile("hid"), settings)
    selector = hid_transport.HidDeviceSelector.from_settings(settings)
    if ready:
        assert report is None
        assert hid_transport.resolve_hid_control_device(selector)["path"] == b"fake"
    else:
        assert not report.ready
        with pytest.raises(hid_transport.HidTransportError):
            hid_transport.resolve_hid_control_device(selector)


def test_common_input_imports_without_qt_or_gui():
    code = '''
import sys
class NoQt:
    def find_spec(self, fullname, *args):
        if fullname.startswith('PySide6'):
            raise AssertionError('Qt imported: ' + fullname)
sys.meta_path.insert(0, NoQt())
from automation_runtime import type_text, close_input, move_relative
from screph_input.input_devices import arduino_protocol, hid_protocol, faker_input
assert 'screen_selector' not in sys.modules
'''
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True, timeout=20)
