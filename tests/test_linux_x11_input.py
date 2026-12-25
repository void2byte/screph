"""X11 observation, device acceptance, text layout and the safety presentation against recorded server replies."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import zlib

import pytest

from screph_input import safety_presentation, safety_ui, safety_x11
from screph_input.input_devices import (
    desktop, emergency, emergency_x11, linux_desktop, linux_keyboard_layout as layouts, linux_x11_devices as devices,
    uinput_protocol,
)
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from screph_process import linux_x11
from screph_process.linux_x11 import X11Error, X11RequestError

RECORDED = {name: zlib.decompress(base64.b85decode(data)) for name, data in json.loads(
    (Path(__file__).parent / "fixtures/x11_replies.json").read_text(encoding="utf-8"))["replies"].items()}
ROOT = 570
OPCODES = {"XInputExtension": 131, "MIT-SCREEN-SAVER": 144, "RANDR": 140, "X-Resource": 149, "XKEYBOARD": 135, "SHAPE": 129}


def xi_devices(*rows):
    """XIQueryDevice reply: (number, kind, enabled, name)."""
    data = b"".join(struct.pack("<HHHHHBx", number, kind, 2, 1, len(name), enabled)
                    + name.encode().ljust((len(name) + 3) // 4 * 4, b"\0") + struct.pack("<HHHH", 8, 2, number, 0)
                    for number, kind, enabled, name in rows)
    return struct.pack("<BBHIH22x", 1, 48, 0, len(data) // 4, len(rows)) + data


class FakeX11:
    """Answers the requests the library sends; anything unexpected fails the test."""

    def __init__(self):
        self.root, self.screen = ROOT, linux_x11.parse_setup(RECORDED["setup"], 0)
        self.answers, self.requests, self.events = {}, [], []
        self.properties, self.atoms = {}, {"WM_NAME": 39}
        self.closed = False
        self.next_id = 0x600000

    def request(self, opcode, body=b"", *, data=0, reply=True):
        if self.closed:
            raise X11Error("The X11 connection is closed")
        self.requests.append((opcode, data, body))
        answer = self.answers.get((opcode, data), self.answers.get(opcode))
        if callable(answer):
            answer = answer(body)
        if isinstance(answer, Exception):
            raise answer
        if not reply:
            return None
        assert answer is not None, f"unexpected request {opcode}.{data}"
        return answer

    def extension(self, name):
        return OPCODES[name]

    def atom(self, name):
        return self.atoms.setdefault(name, 500 + len(self.atoms))

    def atom_name(self, atom):
        return "Virtual-1"

    def get_property(self, window, name, kind=0, *, maximum=65536):
        return self.properties.get((window, name))

    def generate_id(self):
        self.next_id += 1
        return self.next_id

    def poll_event(self):
        if self.closed:
            raise X11Error("The X11 connection is closed")
        return self.events.pop(0) if self.events else None

    def close(self):
        self.closed = True

    def sent(self, opcode, data=None):
        return [body for op, minor, body in self.requests if op == opcode and data in (None, minor)]


@pytest.fixture
def x11(monkeypatch):
    server = FakeX11()
    monkeypatch.setattr(linux_desktop, "require_x11_session", lambda: None)
    monkeypatch.setattr(linux_desktop, "X11Connection", lambda: server)
    monkeypatch.setattr(linux_desktop, "_connection", None)
    monkeypatch.setattr(linux_desktop, "_last_activity", None)
    monkeypatch.setenv("DISPLAY", ":0")
    return server


def test_setup_reply_describes_the_root_screen():
    screen = linux_x11.parse_setup(RECORDED["setup"], 0)
    assert (screen.root, screen.width, screen.height, screen.root_depth) == (ROOT, 1920, 1080, 24)
    assert (screen.root_visual.red_mask, screen.root_visual.blue_mask) == (0xFF0000, 0xFF)
    assert screen.formats[24] == (32, 32) and screen.lsb_first
    with pytest.raises(X11Error, match="no screen 1"):
        linux_x11.parse_setup(RECORDED["setup"], 1)


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="the library is absent only on other systems")
def test_x11_requests_name_the_missing_platform():
    with pytest.raises(X11Error, match="require Linux"):
        linux_x11.X11Connection(":0")


def test_desktop_functions_route_to_x11_only_on_linux(x11, monkeypatch):
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform="linux"))
    for name, arguments in (("foreground_identity", ()), ("window_identity", (7,)), ("idle_seconds", ()),
                            ("input_activity", ()), ("focus_controls_held", ()), ("mouse_button_held", ("left",)),
                            ("cursor_position", ()), ("list_monitors", ())):
        with monkeypatch.context() as scoped:
            scoped.setattr(linux_desktop, name, lambda *actual: (name, actual))
            assert getattr(desktop, name)(*arguments) == (name, arguments)


def cursor(x, y, *, same_screen=1):
    return struct.pack("<BBHIIIhhhhH6x", 1, same_screen, 0, 0, ROOT, 0, x, y, 0, 0, 0)


def test_cursor_keeps_negative_coordinates_and_one_connection(x11, monkeypatch):
    opened = []
    monkeypatch.setattr(linux_desktop, "X11Connection", lambda: opened.append(1) or x11)
    x11.answers[38] = cursor(-1500, 250)
    assert linux_desktop.cursor_position() == linux_desktop.cursor_position() == (-1500, 250)
    assert len(opened) == 1
    x11.answers[38] = cursor(0, 0, same_screen=0)
    with pytest.raises(InputEmulationError, match="another X11 screen"):
        linux_desktop.cursor_position()


def test_lost_connection_is_reported_once_and_replaced(x11, monkeypatch):
    fresh = FakeX11()
    fresh.answers[38] = cursor(3, 4)
    servers = iter([x11, fresh])
    monkeypatch.setattr(linux_desktop, "X11Connection", lambda: next(servers))
    x11.answers[38] = X11Error("The X11 connection was lost")
    with pytest.raises(InputEmulationError, match="lost"):
        linux_desktop.cursor_position()
    assert linux_desktop.cursor_position() == (3, 4)


def test_recorded_monitors_and_window_process(x11, monkeypatch):
    x11.answers[(140, 0)] = struct.pack("<BBHIII16x", 1, 0, 0, 0, 1, 6)
    x11.answers[(140, 42)] = RECORDED["monitors"]
    monitor, = linux_desktop.list_monitors()
    assert (monitor["id"], monitor["rect"], monitor["is_primary"]) == ("Virtual-1", (0, 0, 1920, 1080), True)
    window, = struct.unpack_from("<I", RECORDED["xres"], 32)
    process, = struct.unpack_from("<I", RECORDED["xres"], 44)
    x11.answers[3], x11.answers[(149, 4)] = bytes(44), RECORDED["xres"]
    x11.properties[(ROOT, "_NET_ACTIVE_WINDOW")] = (window, 0)
    monkeypatch.setattr(linux_desktop, "_process_start", lambda pid: {process: 77}.get(pid, 0))
    assert linux_desktop.foreground_identity() == (window, process, 77)
    monkeypatch.setattr(linux_desktop, "_process_start", lambda _pid: 0)
    assert linux_desktop.foreground_identity() is None  # its process has ended
    x11.answers[3] = X11RequestError(3, window, 3, 0)
    assert linux_desktop.window_identity(window) is None
    x11.properties.clear()
    assert linux_desktop.foreground_identity() is None


@pytest.mark.parametrize("origin, expected", [((1900, 10), "Right"), ((-50, 10), "Virtual-1"), ((5000, 10), None)])
def test_window_monitor_holds_the_largest_visible_part(x11, monkeypatch, origin, expected):
    monkeypatch.setattr(linux_desktop, "list_monitors", lambda: [
        dict(id="Virtual-1", rect=(0, 0, 1920, 1080)), dict(id="Right", rect=(1920, 0, 3840, 1080))])
    x11.answers[14] = struct.pack("<BBHIIhhHHH10x", 1, 24, 0, 0, ROOT, 5, 5, 100, 50, 0)
    x11.answers[40] = struct.pack("<BBHIIhh16x", 1, 1, 0, 0, 0, *origin)
    assert linux_desktop.window_monitor(9) == expected
    x11.answers[14] = X11RequestError(9, 9, 14, 0)
    assert linux_desktop.window_monitor(9) is None


def pointer_state(buttons=0, modifiers=0):
    return struct.pack("<BBHIIIiiiiBxHIIII4xI", 1, 40, 0, 1, ROOT, 0, 0, 0, 0, 0, 1, 1, 0, 0, modifiers, modifiers, buttons)


def idle_reply(milliseconds):
    return struct.pack("<BBHIIII12x", 1, 0, 0, 0, 0, 0, milliseconds)


def test_activity_moment_is_stable_in_quiet_and_moves_with_input(x11, monkeypatch):
    clock, idle = SimpleNamespace(now=10_000), SimpleNamespace(value=4000)
    monkeypatch.setattr(linux_desktop, "time", SimpleNamespace(monotonic_ns=lambda: clock.now * 1_000_000))
    x11.answers[(144, 1)] = lambda _body: idle_reply(idle.value)
    x11.answers[(131, 40)] = pointer_state()
    first = linux_desktop.input_activity()
    assert first == (6000, False) and linux_desktop.idle_seconds() == 4.0
    clock.now += 1000
    idle.value += 1000 - 30  # the reply travelled longer this time
    assert linux_desktop.input_activity() == first
    idle.value = 2
    assert linux_desktop.input_activity()[0] == clock.now - 2


@pytest.mark.parametrize("buttons, modifiers, held", [
    (1 << 1, 0, True), (1 << 9, 0, True), (0, 4, True), (0, 8, True), (0, 2 | 16, False), (0, 0, False)])
def test_held_controls_include_side_buttons_but_not_locks(x11, buttons, modifiers, held):
    x11.answers[(144, 1)] = idle_reply(0)
    x11.answers[(131, 40)] = pointer_state(buttons, modifiers)
    x11.answers[44] = bytes(40)
    assert linux_desktop.input_activity()[1] is held
    assert linux_desktop.mouse_button_held("x2") is bool(buttons >> 9 & 1)
    assert linux_desktop.focus_controls_held() is bool(buttons)
    x11.answers[44] = bytes(8) + bytes([0, 2]) + bytes(30)
    assert linux_desktop.focus_controls_held()


def test_activation_is_requested_once_for_exactly_the_selected_window(x11, monkeypatch):
    identity = (0x3400009, 9590, 86333)
    monkeypatch.setattr(linux_desktop, "_window_identity", lambda _x11, window: (window, 9590, 86333))
    x11.properties[(ROOT, "_NET_ACTIVE_WINDOW")] = (111, 0)
    with pytest.raises(InputEmulationError, match="window manager cannot activate"):
        linux_desktop.activate_window(identity)
    x11.properties[(ROOT, "_NET_SUPPORTED")] = (x11.atom("_NET_ACTIVE_WINDOW"),)

    def window_manager(body):
        destination, mask = struct.unpack_from("<II", body)
        kind, width, _sequence, window, message, source, _time, previous = struct.unpack_from("<BBHIIIII", body, 8)
        assert (destination, mask, kind, width) == (ROOT, 0x180000, 33, 32)
        assert (window, message, source, previous) == (0x3400009, x11.atom("_NET_ACTIVE_WINDOW"), 2, 111)
        x11.properties[(ROOT, "_NET_ACTIVE_WINDOW")] = (window, 0)

    x11.answers[25] = window_manager
    assert linux_desktop.activate_window(identity) and linux_desktop.activate_window(identity)
    assert len(x11.sent(25)) == 1
    x11.properties[(ROOT, "_NET_ACTIVE_WINDOW")] = (111, 0)
    del x11.answers[25]
    assert linux_desktop.activate_window(identity, timeout=0) is False
    with pytest.raises(InputEmulationError, match="no longer belongs"):
        linux_desktop.activate_window((0x3400009, 1, 1))


def test_recorded_device_list_has_the_attached_devices_only(x11):
    x11.answers[(131, 48)] = RECORDED["xi_devices"]
    assert devices.attached_devices(x11) == {4: "Virtual core XTEST pointer", 5: "Virtual core XTEST keyboard"}


NODES = {"keyboard": "/dev/input/event7", "mouse": "/dev/input/event8"}
KEYBOARD_NODE, MOUSE_NODE = (12, "Device Node"), (13, "Device Node")


def accepted(x11, properties):
    """Our two devices as the X server lists them, with their properties kept in ``properties``."""
    x11.answers[(131, 48)] = xi_devices((2, 1, 1, "Virtual core pointer"), (12, 4, 1, devices.KEYBOARD_NAME),
                                        (13, 3, 1, devices.MOUSE_NAME), (14, 3, 1, "Microsoft Vmbus HID-compliant Mouse"))

    def name(atom):
        return next(name for name, value in x11.atoms.items() if value == atom)

    def get(body):
        device, _delete, _pad, atom, _kind, _offset, _length = struct.unpack("<HBBIIII", body)
        width, data = properties.get((device, name(atom)), (0, b""))
        count = len(data) * 8 // width if width else 0
        return (struct.pack("<BBHIIIIB11x", 1, 59, 0, (len(data) + 3) // 4, 31 if width else 0, 0, count, width) + data)

    def change(body):
        device, _mode, width, atom, _kind, count = struct.unpack_from("<HBBIII", body)
        properties[(device, name(atom))] = width, body[16:16 + count * width // 8]

    x11.answers[(131, 59)], x11.answers[(131, 57)] = get, change


def test_devices_are_matched_by_event_node_and_only_our_pointer_becomes_flat(x11):
    profile, speed = "libinput Accel Profile Enabled", "libinput Accel Speed"
    properties = {KEYBOARD_NODE: (8, b"/dev/input/event7\0"), MOUSE_NODE: (8, b"/dev/input/event8\0"),
                  (13, profile): (8, b"\1\0\0"), (13, speed): (32, struct.pack("<f", 0.5)), (14, profile): (8, b"\1\0\0")}
    accepted(x11, properties)
    assert devices.wait_for_acceptance(x11, NODES, timeout=0) == {"keyboard": 12, "mouse": 13}
    assert devices.disable_pointer_acceleration(x11, 13)
    assert properties[(13, profile)] == (8, b"\0\1\0")
    assert properties[(13, speed)] == (32, struct.pack("<f", 0.0))
    assert properties[(14, profile)] == (8, b"\1\0\0")
    changes = len(x11.sent(131, 57))
    assert devices.disable_pointer_acceleration(x11, 13)
    assert len(x11.sent(131, 57)) == changes  # nothing is written again


def test_server_side_acceleration_is_switched_off_for_the_evdev_driver(x11):
    properties = {(13, "Device Accel Profile"): (32, struct.pack("<i", 0))}
    accepted(x11, properties)
    assert devices.disable_pointer_acceleration(x11, 13)
    assert properties[(13, "Device Accel Profile")] == (32, struct.pack("<i", -1))
    properties.clear()
    assert not devices.disable_pointer_acceleration(x11, 13)


def test_unaccepted_device_names_the_missing_driver_and_cancellation_wins(x11):
    accepted(x11, {KEYBOARD_NODE: (8, b"/dev/input/event7\0"), MOUSE_NODE: (8, b"/dev/input/event99\0")})
    with pytest.raises(InputEmulationError, match="virtual mouse within 0 s.*xserver-xorg-input-libinput"):
        devices.wait_for_acceptance(x11, NODES, timeout=0)
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(InputCancelled):
        devices.wait_for_acceptance(x11, NODES, timeout=5, cancel_event=cancelled)


def test_uinput_backend_waits_for_x11_and_closes_devices_it_did_not_accept(x11, monkeypatch):
    calls = []
    transport = SimpleNamespace(is_open=False, event_nodes=lambda: NODES, close=lambda **kw: calls.append(("close", kw)),
                                open=lambda **_kw: calls.append("open"))
    emulator = uinput_protocol.UinputInputEmulator(transport=transport)
    monkeypatch.setattr(uinput_protocol, "require_x11_session", lambda: None)
    monkeypatch.setattr(uinput_protocol, "_ACCEPTANCE_TIMEOUT", 0)
    for name in ("_check_cancelled", "_load_mouse_tracks"):
        monkeypatch.setattr(emulator, name, lambda: None)
    monkeypatch.setattr(emulator, "_settings", dict)
    monkeypatch.setattr(emulator, "_apply_runtime_settings", lambda _settings: None)
    accepted(x11, {})
    with pytest.raises(InputEmulationError, match="did not accept"):
        emulator.initialize()
    assert calls == ["open", ("close", {"send_release": False})]
    accepted(x11, {KEYBOARD_NODE: (8, b"/dev/input/event7\0"), MOUSE_NODE: (8, b"/dev/input/event8\0"),
                   (13, "libinput Accel Profile Enabled"): (8, b"\1\0")})
    assert emulator.initialize()
    emulator._prepare_windows_movement()
    assert len(x11.sent(131, 57)) == 1


def keymap_reply(rows, *, types=((0, ()), (1, ((1, 1),)), (3, ((1, 1), (2, 1))))):
    """XkbGetMap reply: rows of (type numbers per group, group info, width, keysyms) from keycode 10 on."""
    data = b""
    for mask, entries in types:
        data += struct.pack("<BBHBBBx", mask, mask, 0, 2, len(entries), 0)
        data += b"".join(struct.pack("<BBBBHH", 1, entry_mask, level, entry_mask, 0, 0) for entry_mask, level in entries)
    for indexes, info, width, symbols in rows:
        data += bytes(indexes).ljust(4, b"\0") + struct.pack("<BBH", info, width, len(symbols))
        data += struct.pack(f"<{len(symbols)}I", *symbols)
    head = bytearray(40)
    head[0], head[15], head[17], head[20] = 1, len(types), 10, len(rows)
    return bytes(head) + data


def two_layouts():
    """A us,ru keymap built from the layout tables: group 1 is us, group 2 is ru."""
    us = {key: char for char, key in layouts._expected_keys("en_US").items()}
    ru = {key: char for char, key in layouts._expected_keys("ru_RU").items()}

    def symbol(char, cyrillic):
        if not char:
            return 0
        if cyrillic and char == "№":
            return 0x6B0
        if cyrillic and ord(char) > 0x7F:
            return 0x600 | char.encode("koi8_r")[0]
        return ord(char)

    rows = []
    for keycode in range(10, 66):
        symbols = [symbol(us.get((keycode, shift), ""), False) for shift in (False, True)]
        symbols += [symbol(ru.get((keycode, shift), ""), True) for shift in (False, True)]
        rows.append(((1, 1), 2, 2, symbols) if any(symbols) else ((), 0, 0, ()))
    return keymap_reply(rows)


@pytest.fixture
def keyboard(x11, monkeypatch):
    """The desktop keyboard (0x100) and, when created, our virtual one (12), each with its own keymap."""
    state = SimpleNamespace(group=0, locked=0, maps={0x100: two_layouts()}, window=(9, 9, 9))
    monkeypatch.setattr(layouts, "foreground_identity", lambda: state.window)
    x11.answers[(135, 0)] = bytes(32)
    x11.answers[(135, 4)] = lambda _body: struct.pack("<BBHI8B16x", 1, 3, 0, 0, state.locked, 0, 0, state.locked,
                                                     state.group, 0, 0, 0)
    x11.answers[(135, 8)] = lambda body: state.maps[struct.unpack_from("<H", body)[0]]
    x11.answers[(131, 48)] = lambda _body: xi_devices(*(
        [(12, 4, 1, devices.KEYBOARD_NAME)] if 12 in state.maps else []), (6, 4, 1, "AT Translated Set 2 keyboard"))
    return state


def test_recorded_us_keymap_types_every_us_character_and_no_russian_one():
    keymap = layouts.Keymap(RECORDED["xkb_map"])
    assert keymap.mismatch("en_US", 0) == ""
    assert "would be typed as" in keymap.mismatch("ru_RU", 0)


def test_active_group_decides_the_layout(keyboard):
    us = layouts.capture_text_layout("en_US")
    layouts.check_text_layout("en_US", us)
    with pytest.raises(InputEmulationError, match="configured=ru_RU, but on the desktop keyboard"):
        layouts.capture_text_layout("ru_RU")
    keyboard.group = 1
    russian = layouts.capture_text_layout("ru_RU")
    assert russian.group == 1
    with pytest.raises(InputEmulationError, match="configured=en_US"):
        layouts.check_text_layout("en_US", us)
    keyboard.window = (10, 9, 9)
    with pytest.raises(InputEmulationError, match="changed during text input"):
        layouts.check_text_layout("ru_RU", russian)
    keyboard.window = None
    with pytest.raises(InputEmulationError, match="foreground window"):
        layouts.capture_text_layout("ru_RU")


def test_layout_of_the_new_virtual_keyboard_is_checked_before_its_first_key(keyboard):
    layouts.capture_text_layout("en_US")
    recorded = RECORDED["xkb_map"]
    keyboard.maps[12] = recorded.replace(struct.pack("<II", ord("z"), ord("Z")), struct.pack("<II", ord("y"), ord("Y")))
    assert keyboard.maps[12] != recorded
    with pytest.raises(InputEmulationError, match="on Screph virtual keyboard 'z' would be typed as 'y'"):
        layouts.capture_text_layout("en_US")
    keyboard.maps[12] = recorded
    layouts.capture_text_layout("en_US")


def test_caps_lock_stops_text(keyboard):
    keyboard.locked = 16  # Num Lock does not matter
    layouts.capture_text_layout("en_US")
    keyboard.locked = 2
    with pytest.raises(InputEmulationError, match="Caps Lock"):
        layouts.capture_text_layout("en_US")


@pytest.mark.parametrize("info, expected", [(0x02, "a"), (0x42, "b"), (0x92, "b"), (0x82, "a")])
def test_missing_group_follows_the_key_rule(info, expected):
    keymap = layouts.Keymap(keymap_reply([((0, 0), info, 1, (ord("a"), ord("b")))]))
    assert layouts.keysym_text(keymap.symbol(10, 2, 0)) == expected


def test_keysyms_stand_for_characters():
    assert [layouts.keysym_text(value) for value in (0x61, 0x6C6, 0x6A3, 0x6B3, 0x6B0, 0x1000451, 0xFF0D)] == [
        "a", "ф", "ё", "Ё", "№", "ё", ""]


def raw_event(kind, evdev=0, source=0):
    return struct.pack("<BBHIHHIIHHII", 35, 131, 0, 0, kind, 3, 0, evdev + 8, source, 0, 0, 0)


@pytest.fixture
def observer(x11):
    events = []
    x11.answers[(131, 48)] = xi_devices((6, 4, 1, "AT Translated Set 2 keyboard"), (12, 4, 1, devices.KEYBOARD_NAME))
    result = emergency_x11.X11EscapeObserver(events.append, lambda: events.append("pause"))
    result._devices = devices.attached_devices(x11)
    return SimpleNamespace(value=result, events=events, x11=x11, feed=lambda event: result.feed(event, x11, 131))


def test_three_physical_escapes_stop_but_the_virtual_keyboard_never_does(observer):
    for source in (12, 6):
        assert not observer.events
        for _ in range(3):
            observer.feed(raw_event(13, 1, source))
            observer.feed(raw_event(14, 1, source))
    assert observer.events == ["Escape x3"]


def test_pause_chord_belongs_to_one_keyboard_and_a_vanished_one_holds_nothing(observer):
    for key in (97, 56, 31):  # Ctrl, Alt, S
        observer.feed(raw_event(13, key, 6))
    observer.x11.answers[(131, 48)] = xi_devices()
    observer.feed(raw_event(11))
    observer.x11.answers[(131, 48)] = xi_devices((6, 4, 1, "AT Translated Set 2 keyboard"))
    observer.feed(raw_event(11))
    observer.feed(raw_event(13, 20, 6))  # T alone
    assert not observer.events
    for key in (97, 56, 31):
        observer.feed(raw_event(13, key, 6))
    assert observer.events == ["pause"]


def test_observer_confirms_its_selection_before_input_is_admitted(observer, monkeypatch):
    x11 = observer.x11
    monkeypatch.setattr(emergency_x11, "require_x11_session", lambda: None)
    monkeypatch.setattr(emergency_x11, "X11Connection", lambda: x11)
    monkeypatch.setattr(emergency_x11, "select", SimpleNamespace(select=lambda *_: time.sleep(.005)))
    x11.answers[(131, 47)] = struct.pack("<BBHIHH20x", 1, 47, 0, 0, 2, 2)
    x11.answers[(131, 60)] = struct.pack("<BBHIH22x", 1, 60, 0, 0, 0)
    with pytest.raises(RuntimeError, match="did not confirm"):
        observer.value.start()
    assert not observer.value.running and x11.closed
    x11.closed, observer.value._error = False, None
    observer.value._ready.clear()
    masks = struct.pack("<HHIHHI", 0, 1, 1 << 11, 1, 1, 1 << 13 | 1 << 14)
    x11.answers[(131, 60)] = struct.pack("<BBHIH22x", 1, 60, 0, 4, 2) + masks
    observer.value.start()
    observer.value.assert_registration_owned()
    window, count, _pad, *selected = struct.unpack("<IHHHHIHHI", x11.sent(131, 46)[-1])
    assert (window, count, selected) == (ROOT, 2, [0, 1, 1 << 11, 1, 1, 1 << 13 | 1 << 14])
    observer.value.close()
    with pytest.raises(RuntimeError, match="unavailable"):
        observer.value.assert_registration_owned()


class StubObserver:
    def __init__(self, panic, pause):
        self.panic, self.pause, self.running = panic, pause, True

    def start(self):
        pass

    def assert_registration_owned(self):
        if not self.running:
            raise RuntimeError("observer stopped")

    def close(self):
        self.running = False


class Receiver:
    pass


@pytest.fixture
def presentation(x11, monkeypatch):
    """The real X11 host on a fake server; map state follows its own map and unmap requests."""
    from PIL import ImageFont
    mapped = set()
    x11.answers[8] = lambda body: mapped.add(struct.unpack("<I", body)[0])
    x11.answers[10] = lambda body: mapped.discard(struct.unpack("<I", body)[0])
    x11.answers[3] = lambda body: bytes(26) + bytes([2 if struct.unpack("<I", body)[0] in mapped else 0]) + bytes(17)
    monitor = {"id": "Virtual-1", "rect": (0, 0, 1920, 1080), "is_primary": True}
    monkeypatch.setattr(safety_x11, "require_x11_session", lambda: None)
    monkeypatch.setattr(safety_x11, "X11Connection", lambda: x11)
    monkeypatch.setattr(safety_x11, "list_monitors", lambda: [monitor])
    monkeypatch.setattr(safety_x11, "foreground_identity", lambda: None)
    monkeypatch.setattr(safety_x11, "_font", ImageFont.load_default)
    monkeypatch.setattr(safety_x11, "select", SimpleNamespace(select=lambda *_: time.sleep(.005)))
    monkeypatch.setattr(emergency_x11, "X11EscapeObserver", StubObserver)
    monkeypatch.setattr(safety_ui, "sys", SimpleNamespace(platform="linux"))
    from screph_input import input_warning
    monkeypatch.setattr(input_warning, "_defaults", input_warning.InputWarning(True, 50))
    owner = emergency.InputSafetyCoordinator(platform_factory=safety_ui.native_safety_host)
    yield SimpleNamespace(owner=owner, mapped=mapped, x11=x11)
    if owner._platform is not None:
        owner._platform.close()


def until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(.005)


def test_x11_warning_is_visible_before_input_and_ignores_the_pointer(presentation):
    owner, x11, receiver = presentation.owner, presentation.x11, Receiver()
    ticket = owner.capture_ticket(receiver=receiver)
    host = owner._platform
    assert isinstance(host, safety_x11.X11InputSafetyHost)
    indicator = {*host._surfaces.edges, host._surfaces.caption}
    assert indicator <= presentation.mapped and host.dialog_hwnd not in presentation.mapped
    owner.check_dispatch(ticket)
    assert len(x11.sent(104)) == 1  # one bell for one admission
    shapes = [struct.unpack("<BBBBIhh", body) for body in x11.sent(129, 1)]
    assert {shape[4] for shape in shapes} == indicator
    assert all(shape[:2] == (0, 2) for shape in shapes)  # an empty input shape: no rectangle follows
    assert host.monitor_rect == (0, 0, 1920, 1080)
    owner.stop_receiving(receiver)
    until(lambda: not presentation.mapped & indicator)
    with pytest.raises(RuntimeError, match="not visible"):
        host.assert_dispatch_ready()


def test_x11_stop_dialog_takes_the_operators_decision(presentation):
    owner, x11, receiver = presentation.owner, presentation.x11, Receiver()
    owner.capture_ticket(receiver=receiver)
    host = owner._platform
    host._observer.panic("Escape x3")
    until(lambda: host.dialog_hwnd in presentation.mapped and owner.status().release_status == "confirmed")
    assert owner.status().state == "latched"

    def click(x, y):
        x11.events.append(struct.pack("<BBHIIIIhhhhHBx", 5, 1, 0, 0, ROOT, host.dialog_hwnd, 0, 0, 0, x, y, 0, 1))

    click(5, 5)  # outside both buttons
    until(lambda: not x11.events)
    assert owner.status().state == "latched"
    click(100, 85)
    until(lambda: owner.status().state == "ready" and host.dialog_hwnd not in presentation.mapped)
    host._observer.panic("Escape x3")
    until(lambda: host.dialog_hwnd in presentation.mapped)
    x11.events.append(struct.pack("<BBHIII16x", 33, 32, 0, host.dialog_hwnd, x11.atom("WM_PROTOCOLS"),
                                  x11.atom("WM_DELETE_WINDOW")))
    until(lambda: host.dialog_hwnd not in presentation.mapped)
    assert owner.status().state == "latched"  # dismissing the dialog is not Continue


def test_lost_x_server_stops_input(presentation):
    owner, receiver = presentation.owner, Receiver()
    ticket = owner.capture_ticket(receiver=receiver)
    presentation.x11.closed = True
    until(lambda: owner.status().state == "latched")
    with pytest.raises(emergency.InputEmergencyStopped):
        owner.check_dispatch(ticket)


def test_warning_monitor_is_exact_or_follows_the_active_window(monkeypatch):
    monitors = [dict(id="DP-1", rect=(0, 0, 100, 100), is_primary=True),
                dict(id="DP-2", rect=(100, 0, 200, 100), is_primary=False)]
    monkeypatch.setattr(safety_x11, "list_monitors", lambda: monitors)
    monkeypatch.setattr(safety_x11, "foreground_identity", lambda: (9, 9, 9))
    monkeypatch.setattr(safety_x11, "window_monitor", lambda _window: "DP-2")
    assert safety_x11.warning_monitor_info()["Device"] == "DP-2"
    assert safety_x11.warning_monitor_info("DP-1")["Monitor"] == (0, 0, 100, 100)
    monkeypatch.setattr(safety_x11, "window_monitor", lambda _window: None)
    assert safety_x11.warning_monitor_info()["Device"] == "DP-1"
    with pytest.raises(RuntimeError, match="unavailable: HDMI-9"):
        safety_x11.warning_monitor_info("HDMI-9")


def test_supervisor_binds_the_monitor_of_the_exact_linux_window(monkeypatch):
    view = safety_presentation.SupervisedInputPresentation(stop=lambda: None, label="waiting")
    monkeypatch.setattr(safety_presentation, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(linux_desktop, "window_identity", lambda window: (window, 42, 7))
    monkeypatch.setattr(linux_desktop, "window_monitor", lambda _window: "DP-2")
    assert not view.bind_window(9, 41) and view.monitor_device is None
    assert view.bind_window(9, 42) and view.monitor_device == "DP-2"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="pidfd belongs to the Linux kernel")
def test_process_handle_sees_the_exit_of_exactly_that_process():
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    handle = safety_presentation._process_handle(child.pid)
    assert not safety_presentation._exited(handle)
    child.communicate(b"\n", timeout=10)
    assert safety_presentation._exited(handle)
    handle.Close()
