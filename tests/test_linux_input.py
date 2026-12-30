"""Linux native input contracts exercised without opening host devices."""

from __future__ import annotations

from tests.input_safety_test_support import assert_move_dispatch, isolated_input_safety, input_dispatch_ticket

from contextlib import nullcontext
import importlib
import os
import stat
import struct
import sys
import threading
from types import SimpleNamespace

import pytest

from screph_input import preflight
from screph_input import actuation
from screph_input.backend_profiles import get_gui_input_backend_profile
from screph_input import settings
from screph_input.input_devices import (
    arduino_protocol, linux_desktop, linux_serial, linux_uinput, serial_transport,
    uinput_protocol, wrapper,
)
from screph_input.input_devices.errors import (
    InputCancelled, InputEmulationError,
)


class _Clock:
    now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def native_input(monkeypatch, tmp_path):
    """Model only Linux syscalls; decoded packets use a literal UAPI layout."""
    calls, writes, closed = [], [], []
    clock = _Clock()
    sysfs = tmp_path / "sysfs"
    device_nodes = {}
    next_fd = iter(range(10, 30))

    def open_device(path, flags):
        calls.append(("open", path, flags))
        assert path == "/dev/uinput"
        return next(next_fd)

    def stat_device(path):
        path_text = str(path).replace("\\", "/")
        if path_text == "/dev/uinput":
            return SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=0)
        try:
            return SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=device_nodes[path_text])
        except KeyError:
            raise FileNotFoundError(str(path)) from None

    def ioctl(fd, request, arg=None, mutate=True):
        calls.append(("ioctl", fd, request, bytes(arg) if isinstance(arg, (bytes, bytearray)) else arg))
        if request == 0x8040552C:  # _IOR('U', 44, char[64])
            sysname = f"input{fd}"
            raw = sysname.encode("ascii") + b"\0"
            arg[:len(raw)] = raw
            event_name = f"event{fd + 100}"
            event = sysfs / sysname / event_name
            event.mkdir(parents=True)
            (event / "dev").write_text(f"13:{fd + 100}\n", encoding="ascii")
            device_nodes[f"/dev/input/{event_name}"] = (13 << 8) | (fd + 100)
        return 0

    def write(fd, packet):
        writes.append((fd, packet))
        return len(packet)

    fake_os = SimpleNamespace(**vars(os))
    fake_os.open = open_device
    fake_os.stat = stat_device
    fake_os.access = lambda *_a: True
    fake_os.write = write
    fake_os.close = closed.append
    fake_os.O_NONBLOCK, fake_os.O_CLOEXEC, fake_os.O_NOCTTY = 0x800, 0x80000, 0x100
    fake_os.major, fake_os.minor = lambda value: value >> 8, lambda value: value & 0xFF
    monkeypatch.setattr(linux_uinput, "os", fake_os)
    monkeypatch.setattr(linux_uinput, "sys", SimpleNamespace(platform="linux", byteorder="little"))
    monkeypatch.setattr(linux_uinput, "platform", SimpleNamespace(machine=lambda: "x86_64"))
    monkeypatch.setattr(linux_uinput, "time", clock)
    monkeypatch.setattr(linux_uinput, "select", SimpleNamespace(select=lambda _r, w, _x, _t: ([], w, [])))
    monkeypatch.setattr(linux_uinput, "_SYSFS_INPUT_ROOT", sysfs)
    # Mock only device ioctls. Settings use the real advisory-lock API from
    # the same module, so replacing it with an ioctl-only object is unsafe.
    fake_fcntl = SimpleNamespace(**vars(importlib.import_module("fcntl"))) if os.name != "nt" else SimpleNamespace()
    fake_fcntl.ioctl = ioctl
    monkeypatch.setitem(sys.modules, "fcntl", fake_fcntl)
    return SimpleNamespace(calls=calls, writes=writes, closed=closed, clock=clock,
                           os=fake_os, fcntl=fake_fcntl, ioctl=ioctl, nodes=device_nodes, sysfs=sysfs)


def _events(packet):
    assert len(packet) % 24 == 0
    values = list(struct.iter_unpack("<qqHHi", packet))
    assert all(value[:2] == (0, 0) for value in values)
    return [value[2:] for value in values]


def test_uinput_move_checks_dispatch_once_per_write(isolated_input_safety, native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()
    owner = uinput_protocol.UinputInputEmulator(transport=transport)
    try:
        assert_move_dispatch(isolated_input_safety, owner, lambda: len(native_input.writes))
    finally:
        transport.close()


def test_uinput_uapi_layout_and_create_precede_discovery_and_dispatch(native_input):
    assert linux_uinput.INPUT_EVENT.size == 24
    assert linux_uinput._SETUP.size == 92
    assert (linux_uinput.UI_DEV_SETUP, linux_uinput.UI_GET_SYSNAME) == (0x405C5503, 0x8040552C)
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()
    assert transport.is_open
    assert transport.event_nodes() == {"keyboard": "/dev/input/event110", "mouse": "/dev/input/event111"}
    assert not native_input.writes
    setups = [call for call in native_input.calls if call[:1] == ("ioctl",) and call[2] == 0x405C5503]
    assert len(setups) == 2
    # A virtual bus, no vendor or product, and a name that says what the device is.
    assert [struct.unpack("<HHHH80sI", setup[3]) for setup in setups] == [
        (6, 0, 0, 1, name.ljust(80, b"\0"), 0) for name in (b"Screph virtual keyboard", b"Screph virtual mouse")]
    creates = [call for call in native_input.calls if call[:1] == ("ioctl",) and call[2] == 0x5501]
    assert [call[1] for call in creates] == [10, 11]
    transport.key_down(ord("A"))
    transport.key_up(ord("A"))
    assert [_events(packet) for _fd, packet in native_input.writes] == [
        [(1, 42, 1), (1, 30, 1), (0, 0, 0)],
        [(1, 30, 0), (1, 42, 0), (0, 0, 0)],
    ]
    transport.close()
    assert native_input.closed == [10, 11]


def test_uinput_shift_is_released_only_after_all_logical_owners(native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()
    for key in (129, ord("A"), ord("B")):
        transport.key_down(key)
    transport.key_up(ord("A"))
    transport.key_up(129)
    transport.key_up(ord("B"))
    assert [_events(packet) for _fd, packet in native_input.writes] == [
        [(1, 42, 1), (0, 0, 0)], [(1, 30, 1), (0, 0, 0)],
        [(1, 48, 1), (0, 0, 0)], [(1, 30, 0), (0, 0, 0)],
        [(1, 48, 0), (1, 42, 0), (0, 0, 0)],
    ]
    transport.close()


def test_uinput_release_all_orders_letters_before_modifiers_and_releases_pointer(native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()
    transport.key_down(ord("Z"))
    transport.mouse_button(16, True)
    transport.move_relative(-12, 7)
    transport.scroll(-1, 2)
    transport.release_all()
    packets = [_events(packet) for _fd, packet in native_input.writes]
    assert packets[2] == [(2, 0, -12), (2, 1, 7), (0, 0, 0)]
    assert packets[3] == [(2, 8, -1), (2, 6, 2), (0, 0, 0)]
    assert packets[-2:] == [[(1, 44, 0), (1, 42, 0), (0, 0, 0)], [(1, 276, 0), (0, 0, 0)]]
    transport.close()


def test_uinput_partial_press_is_not_replayed_and_attempted_state_is_released(native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()

    def partial(fd, packet):
        native_input.writes.append((fd, packet))
        return 24

    native_input.os.write = partial
    with pytest.raises(InputEmulationError, match="partial write.*uncertain"):
        transport.key_down(ord("A"))
    assert len(native_input.writes) == 1
    native_input.os.write = lambda fd, packet: native_input.writes.append((fd, packet)) or len(packet)
    transport.close()
    assert _events(native_input.writes[-1][1]) == [(1, 30, 0), (1, 42, 0), (0, 0, 0)]
    assert native_input.closed == [10, 11]


def test_uinput_second_create_failure_destroys_first_owned_device(native_input, monkeypatch):
    def fail_mouse(fd, request, *args):
        if fd == 11 and request == 0x5501:
            raise OSError("mouse create rejected")
        return native_input.ioctl(fd, request, *args)

    monkeypatch.setattr(native_input.fcntl, "ioctl", fail_mouse)
    transport = linux_uinput.LinuxUinputTransport()
    with pytest.raises(OSError, match="mouse create rejected"):
        transport.open()
    assert not transport.is_open
    assert native_input.closed == [11, 10]
    assert any(call[:3] == ("ioctl", 10, 0x5502) for call in native_input.calls)
    assert not native_input.writes


def test_uinput_sysname_failure_destroys_created_device(native_input, monkeypatch):
    def fail_name(fd, request, *args):
        if request == 0x8040552C:
            raise OSError("sysname unavailable")
        return native_input.ioctl(fd, request, *args)

    monkeypatch.setattr(native_input.fcntl, "ioctl", fail_name)
    with pytest.raises(OSError, match="sysname unavailable"):
        linux_uinput.LinuxUinputTransport().open()
    assert native_input.closed == [10]
    assert any(call[:3] == ("ioctl", 10, 0x5502) for call in native_input.calls)


def test_uinput_close_error_does_not_block_second_fd_cleanup(native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()

    def close(fd):
        native_input.closed.append(fd)
        if fd == 10:
            raise OSError("close failed")

    native_input.os.close = close
    with pytest.raises(InputEmulationError, match="close fd 10"):
        transport.close()
    assert native_input.closed == [10, 11]
    assert [call[1] for call in native_input.calls if call[:1] == ("ioctl",) and call[2] == 0x5502] == [10, 11]
    assert not transport.is_open
    transport.close()  # A closed Linux fd is never retried after an uncertain close.
    assert native_input.closed == [10, 11]


def test_uinput_release_failure_still_releases_pointer_and_destroys_devices(native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()
    transport.key_down(ord("A"))
    transport.mouse_button(1, True)

    def write(fd, packet):
        native_input.writes.append((fd, packet))
        if fd == 10:
            raise OSError("keyboard release failed")
        return len(packet)

    native_input.os.write = write
    with pytest.raises(InputEmulationError, match="release is unconfirmed"):
        transport.close()
    assert native_input.closed == [10, 11]
    assert _events(native_input.writes[-1][1]) == [(1, 272, 0), (0, 0, 0)]


def test_uinput_discovery_requires_matching_owned_character_device(native_input):
    transport = linux_uinput.LinuxUinputTransport()
    transport.open()
    native_input.nodes["/dev/input/event110"] = (13 << 8) | 1
    assert transport.event_nodes() == {"mouse": "/dev/input/event111"}
    transport.close()


def test_uinput_discovery_timeout_and_cancellation_clean_all_devices(native_input, monkeypatch):
    transport = linux_uinput.LinuxUinputTransport()
    monkeypatch.setattr(transport, "event_nodes", dict)
    with pytest.raises(InputEmulationError, match="not discovered"):
        transport.open()
    assert native_input.clock.now == pytest.approx(3.0)
    assert native_input.closed == [10, 11]
    assert not native_input.writes

    cancelled = threading.Event()
    monkeypatch.setattr(transport, "event_nodes", lambda: cancelled.set() or {})
    with pytest.raises(InputCancelled):
        transport.open(cancel_event=cancelled)
    assert native_input.closed == [10, 11, 12, 13]


def test_uinput_probe_is_passive_and_rejects_unavailable_or_unqualified_abi(native_input, monkeypatch):
    assert linux_uinput.probe_uinput().ready
    assert native_input.calls == []
    native_input.os.access = lambda *_a: False
    denied = linux_uinput.probe_uinput().detail
    assert "denied" in denied and "install_uinput_access.sh" in denied and linux_uinput.ACCESS_SCRIPT.is_file()
    monkeypatch.setattr(linux_uinput, "platform", SimpleNamespace(machine=lambda: "armv7l"))
    assert "ABI" in linux_uinput.probe_uinput().detail
    assert native_input.calls == []


@pytest.fixture
def native_serial(monkeypatch):
    calls, writes, closed, applied = [], [], [], []
    fake_os = SimpleNamespace(**vars(os))
    fake_os.O_NONBLOCK, fake_os.O_CLOEXEC, fake_os.O_NOCTTY = 0x800, 0x80000, 0x100
    fake_os.open = lambda path, flags: calls.append(("open", path, flags)) or 7
    fake_os.fstat = lambda _fd: SimpleNamespace(st_mode=stat.S_IFCHR)
    fake_os.close = closed.append
    fake_os.write = lambda fd, packet: writes.append((fd, packet)) or len(packet)
    tty = SimpleNamespace(TIOCEXCL=0x540C, CLOCAL=0x800, CREAD=0x80, CS8=0x30,
                          B115200=0x1002, VMIN=6, VTIME=5, TCSANOW=0,
                          tcgetattr=lambda _fd: [1, 2, 3, 4, 0, 0, [9] * 32],
                          tcsetattr=lambda *args: applied.append(args))
    monkeypatch.setattr(linux_serial, "os", fake_os)
    monkeypatch.setattr(linux_serial, "select", SimpleNamespace(select=lambda _r, w, _x, _t: ([], w, [])))
    monkeypatch.setattr(linux_serial, "time", _Clock())
    monkeypatch.setitem(sys.modules, "fcntl", SimpleNamespace(
        LOCK_EX=2, LOCK_NB=4,
        flock=lambda *args: calls.append(("flock", *args)),
        ioctl=lambda *args: calls.append(("ioctl", *args)),
    ))
    monkeypatch.setitem(sys.modules, "termios", tty)
    return SimpleNamespace(calls=calls, writes=writes, closed=closed, applied=applied, os=fake_os, tty=tty)


def test_linux_serial_move_checks_dispatch_once_per_write(isolated_input_safety, native_serial):
    owner = arduino_protocol.ArduinoInputEmulator()
    owner.serial = linux_serial.LinuxSerialConnection("/dev/ttyACM0")
    owner.serial.open()
    try:
        assert_move_dispatch(isolated_input_safety, owner, lambda: len(native_serial.writes))
    finally:
        owner.serial.close()


def test_linux_serial_exclusive_115200_8n1_and_partial_packet_is_not_retried(native_serial):
    connection = linux_serial.LinuxSerialConnection("/dev/ttyACM0")
    connection.open()
    assert ("flock", 7, 6) in native_serial.calls
    assert ("ioctl", 7, 0x540C) in native_serial.calls
    attrs = native_serial.applied[0][2]
    assert attrs[:6] == [0, 0, 0x8B0, 0, 0x1002, 0x1002]
    assert attrs[6][5:7] == [0, 0]
    native_serial.os.write = lambda fd, packet: native_serial.writes.append((fd, packet)) or 1
    with pytest.raises(InputEmulationError, match="uncertain"):
        connection.write(b"packet")
    assert native_serial.writes == [(7, b"packet")]
    connection.close()
    connection.close()
    assert native_serial.closed == [7]


def test_linux_serial_setup_error_closes_endpoint(native_serial):
    native_serial.tty.tcsetattr = lambda *_a: (_ for _ in ()).throw(OSError("setup failed"))
    connection = linux_serial.LinuxSerialConnection("/dev/ttyACM0")
    with pytest.raises(OSError, match="setup failed"):
        connection.open()
    assert not connection.is_open
    assert native_serial.closed == [7]


@pytest.mark.parametrize("path", ["COM7", "/tmp/tty", "/dev/../etc/file", "/dev/tty\0"])
def test_linux_serial_rejects_non_device_paths_before_open(path):
    with pytest.raises(InputEmulationError, match="path"):
        linux_serial.LinuxSerialConnection(path)


def test_linux_serial_preflight_and_open_match_exact_case_sensitive_endpoint(monkeypatch):
    monkeypatch.setattr(serial_transport, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(serial_transport, "available_ports", lambda: [{"port": "/dev/ttyACM0"}])
    profile = get_gui_input_backend_profile("serial", platform_name="linux")
    assert preflight._probe_serial_port(actuation.ActuationMode.LIVE, profile, {"port": "/dev/ttyACM0"}) is None
    assert not preflight._probe_serial_port(actuation.ActuationMode.LIVE, profile, {"port": "/dev/ttyacm0"}).ready
    monkeypatch.setattr(arduino_protocol, "available_ports", serial_transport.available_ports)
    monkeypatch.setattr(arduino_protocol, "serial_connection", lambda _p: pytest.fail("invalid selection must not open"))
    emulator = arduino_protocol.ArduinoInputEmulator()
    emulator.configure({"port": "/dev/ttyacm0"}, cancel_event=threading.Event())
    with pytest.raises(InputEmulationError, match="unavailable"):
        emulator.initialize()


def test_wayland_coordinates_and_uinput_initialization_fail_before_x_or_device_calls(monkeypatch):
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(linux_desktop, "X11Connection", lambda: pytest.fail("Wayland must not call X11"))
    with pytest.raises(InputEmulationError, match="Wayland"):
        linux_desktop.cursor_position()
    with pytest.raises(InputEmulationError, match="Wayland"):
        linux_desktop.list_monitors()
    transport = SimpleNamespace(is_open=False, open=lambda **_k: pytest.fail("Wayland must not open uinput"))
    with pytest.raises(InputEmulationError, match="Wayland"):
        uinput_protocol.UinputInputEmulator(transport=transport).initialize()


@pytest.mark.parametrize("display", [":0", ":12.3", "unix:0", "unix:12.3", "unix/:0", "unix/:12.3"])
def test_local_x11_display_address_is_accepted_without_normalization(monkeypatch, display):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", display)
    monkeypatch.setattr(linux_desktop, "is_linux_x11_session", lambda: True)
    linux_desktop.require_x11_session()
    assert os.environ["DISPLAY"] == display


@pytest.mark.parametrize("display", [
    "hostname:0", "localhost:10.0", "127.0.0.1:0", "tcp/localhost:0",
    "inet6/[::1]:0", "unix/hostname:0", "unix:0 ", ":0junk", ":0.-1", "Unix:0",
])
def test_remote_or_invalid_x11_display_rejects_coordinates_and_uinput_before_native_calls(monkeypatch, display):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", display)
    monkeypatch.setattr(linux_desktop, "is_linux_x11_session", lambda: True)
    monkeypatch.setattr(linux_desktop, "X11Connection", lambda: pytest.fail("rejected address must not call X11"))
    transport = SimpleNamespace(is_open=False, open=lambda **_k: pytest.fail("rejected address must not open uinput"))
    for operation in (linux_desktop.cursor_position, linux_desktop.list_monitors,
                      uinput_protocol.UinputInputEmulator(transport=transport).initialize):
        with pytest.raises(InputEmulationError, match="local Unix X11 DISPLAY"):
            operation()
    assert os.environ["DISPLAY"] == display


@pytest.mark.parametrize("display", ["hostname:0", "localhost:10.0"])
@pytest.mark.parametrize("mode", ["uinput", "serial", "hid"])
def test_remote_x11_preflight_and_public_api_refuse_before_backend_or_device_calls(native_input, monkeypatch, tmp_path, mode, display):
    from automation_runtime import close_input, press_key
    from screph_input import backend_profiles as input_backend_profiles

    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", display)
    monkeypatch.setattr(linux_desktop, "is_linux_x11_session", lambda: True)
    for module in (preflight, input_backend_profiles, wrapper):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(settings, "settings_file_path", lambda: tmp_path / "selected-input.json")
    selected = {**settings.default_input_emulation_settings(), "connection_mode": mode, "port": "/dev/ttyACM0"}
    settings.save_input_emulation_settings(selected)
    monkeypatch.setattr(preflight, "qualify_gui_input_backend", lambda _profile: SimpleNamespace(ready=True))
    monkeypatch.setattr(preflight, "_DEVICE_PROBES", {
        kind: lambda *_a: pytest.fail("rejected address must not probe devices")
        for kind in preflight._DEVICE_PROBES
    })
    monkeypatch.setattr(wrapper.InputEmulatorWrapper, "_backend_for_mode", lambda *_a: pytest.fail("rejected address must not construct any backend"))
    monkeypatch.setattr(linux_desktop, "X11Connection", lambda: pytest.fail("rejected address must not call X11"))

    report = preflight.preflight_gui_actuation({"actuation_mode": "live", "allow_live_actuation": True})
    assert not report.ready and report.backend == mode
    assert "local Unix X11 DISPLAY" in report.detail
    live = actuation.LiveGuiActuator({"allow_live_actuation": True})
    with actuation.gui_actuator_scope(live):
        with pytest.raises(InputEmulationError, match="local Unix X11 DISPLAY"):
            press_key("A", delay=0)
        close_input()
    assert not native_input.calls and not native_input.writes and not native_input.closed
    assert settings.load_input_emulation_settings(allow_missing=False)["connection_mode"] == mode
    assert os.environ["DISPLAY"] == display


def test_generated_program_public_key_api_resolves_uinput_and_close_prevents_reopen(native_input, monkeypatch, tmp_path):
    from automation_runtime import close_input, press_key
    from screph_input import backend_qualification
    from screph_input import backend_profiles as input_backend_profiles

    monkeypatch.setattr(settings, "settings_file_path", lambda: tmp_path / "selected-input.json")
    settings.save_input_emulation_settings({**settings.default_input_emulation_settings(), "connection_mode": "uinput"})
    for module in (preflight, backend_qualification, input_backend_profiles, wrapper):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(linux_desktop, "require_x11_session", lambda: None)

    def wait(seconds, cancel_event):
        if cancel_event is not None and cancel_event.is_set():
            raise InputCancelled("cancelled")
        native_input.clock.sleep(seconds)

    monkeypatch.setattr(linux_uinput, "_wait", wait)
    monkeypatch.setattr(uinput_protocol, "require_x11_session", lambda: None)
    monkeypatch.setattr(uinput_protocol, "desktop_connection", lambda: nullcontext("x11"))
    accepted = []
    monkeypatch.setattr(uinput_protocol, "wait_for_acceptance", lambda x11, nodes, **_: accepted.append(nodes) or {})
    live = actuation.LiveGuiActuator({"allow_live_actuation": True})
    with actuation.gui_actuator_scope(live):
        press_key("A", delay=0)
        close_input()
        with pytest.raises(actuation.GuiActuationError, match="closed"):
            press_key("a", delay=0)
    assert accepted == [{"keyboard": "/dev/input/event110", "mouse": "/dev/input/event111"}]
    assert [_events(packet) for _fd, packet in native_input.writes] == [
        [(1, 42, 1), (1, 30, 1), (0, 0, 0)],
        [(1, 30, 0), (1, 42, 0), (0, 0, 0)],
    ]
    assert native_input.closed == [10, 11]


def test_recorded_movement_and_click_reach_the_pointer_as_kernel_events(native_input, monkeypatch, tmp_path):
    """The whole public path: a cursor that follows the decoded REL events is all the desktop there is."""
    from screph_input import backend_profiles as input_backend_profiles
    from screph_input.input_devices import actions, desktop

    cursor, steps = [100, 100], []

    def write(fd, packet):
        native_input.writes.append((fd, packet))
        moved = dict((code, value) for kind, code, value in _events(packet) if kind == 2 and code in (0, 1))
        if moved:
            steps.append((moved[0], moved[1]))
            cursor[0] += moved[0]
            cursor[1] += moved[1]
        return len(packet)

    native_input.os.write = write
    monkeypatch.setattr(settings, "settings_file_path", lambda: tmp_path / "input.json")
    settings.save_input_emulation_settings({**settings.default_input_emulation_settings(), "connection_mode": "uinput",
                                            "mouse_move_duration": .3})
    for module in (input_backend_profiles, wrapper):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(linux_desktop, "require_x11_session", lambda: None)
    monkeypatch.setattr(desktop, "cursor_position", lambda: tuple(cursor))
    monkeypatch.setattr(desktop, "list_monitors", lambda: [dict(id="Virtual-1", rect=(0, 0, 1920, 1080))])
    monkeypatch.setattr(uinput_protocol, "require_x11_session", lambda: None)
    monkeypatch.setattr(uinput_protocol, "desktop_connection", lambda: nullcontext("x11"))
    monkeypatch.setattr(uinput_protocol, "wait_for_acceptance", lambda _x11, nodes, **_: dict.fromkeys(nodes, 13))
    flat = []
    monkeypatch.setattr(uinput_protocol, "disable_pointer_acceleration", lambda _x11, device: flat.append(device))
    owner = actions.InputActions(emulator=wrapper.InputEmulatorWrapper())
    try:
        owner.click_in_area((420, 260, 1, 1), button="x2", pause_before=0, pause_after=0)
    finally:
        owner.close()
    assert all(abs(actual - wanted) <= 1 for actual, wanted in zip(cursor, (420, 260)))
    # A path of small observed steps, not one jump; the acceleration check precedes it.
    assert len(steps) > 40 and max(max(abs(x), abs(y)) for x, y in steps) <= 5 and flat == [13]
    buttons = [_events(packet) for _fd, packet in native_input.writes if _events(packet)[0][0] == 1]
    assert buttons == [[(1, 276, 1), (0, 0, 0)], [(1, 276, 0), (0, 0, 0)]]
    assert native_input.closed == [10, 11]


def test_uinput_settings_and_wrapper_preserve_explicit_selection(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "settings_file_path", lambda: tmp_path / "input.json")
    saved = {**settings.default_input_emulation_settings(), "connection_mode": "uinput"}
    settings.save_input_emulation_settings(saved)
    assert settings.load_input_emulation_settings(allow_missing=False)["connection_mode"] == "uinput"
    monkeypatch.setattr(wrapper, "gui_input_backend_supported", lambda _mode: True)
    monkeypatch.setattr(linux_desktop, "require_x11_session", lambda: None)
    backend = SimpleNamespace(configure=lambda *_a, **_k: None)
    owner = wrapper.InputEmulatorWrapper(uinput_backend=backend)
    with owner.action(threading.Event()) as (selected, snapshot):
        assert selected is backend
        assert snapshot["connection_mode"] == "uinput"
    monkeypatch.setattr(wrapper, "gui_input_backend_supported", lambda _mode: False)
    with pytest.raises(InputEmulationError, match="unsupported"):
        owner.initialize()
    assert owner.current_connection_mode() == "uinput"


def test_project_monitor_uses_platform_neutral_capture_target_owner(monkeypatch):
    from automation_runtime.manager_gui.gui_automation import projects
    from screph_capture import desktop_targets
    identity = "x11::0:-1920,0,1920,1080"
    calls = []
    monkeypatch.setattr(desktop_targets, "get_monitor_by_device_name", lambda name: calls.append(name) or
                        SimpleNamespace(rect=SimpleNamespace(left=-1920, top=0, width=1920, height=1080)))
    assert projects._resolve_monitor_target({"monitor_device_name": identity}) == {"x": -1920, "y": 0, "w": 1920, "h": 1080}
    assert calls == [identity]


def test_saved_native_window_identity_never_binds_automation_project(monkeypatch):
    from automation_runtime.manager_gui.gui_automation import projects
    monkeypatch.setitem(sys.modules, "screph_capture.win32_targets", None)
    with pytest.raises(projects.ProjectCoordinateError, match="явный выбор"):
        projects._resolve_window_target({"window_hwnd": 123})
