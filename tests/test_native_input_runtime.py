from tests.input_safety_test_support import assert_move_dispatch, isolated_input_safety, input_dispatch_ticket
"""Native runtime integration with synthetic devices; never installs or sends input."""

import threading

import pytest

from screph_input.input_devices.errors import (
    InputCancelled, InputEmulationError,
)
from screph_input.input_devices.native_driver import (
    NativeDriverInputEmulator,
)
from screph_input.input_devices.wrapper import (
    InputEmulatorWrapper,
)
from screph_input.windows_native import driver_transport
from screph_input.windows_native.driver_devices import (
    probe_driver_device_paths,
)
from screph_input.windows_native.driver_transport import (
    ACK_PACKET, COMMAND_PACKET, BackendError, DriverCommand, DriverTransport,
)


class Transport:
    def __init__(self):
        self.commands = []
        self.opens = self.closes = 0
        self.failure = None

    def open(self):
        self.opens += 1

    def command(self, command, *args):
        self.commands.append((command, args))
        if self.failure:
            raise BackendError(self.failure)

    def close(self):
        self.closes += 1


@pytest.fixture(params=["vhf", "ps2_filter"])
def device(request, monkeypatch):
    owner = NativeDriverInputEmulator(request.param, transport=Transport())
    owner.configure({}, cancel_event=threading.Event())
    monkeypatch.setattr(owner, "_load_mouse_tracks", lambda: None)
    monkeypatch.setattr(owner, "refresh_windows_mouse_tuning", lambda **_kwargs: None)
    yield owner
    owner.transport.failure = None
    owner.cleanup()


def key_commands(device):
    return [args for command, args in device.transport.commands if command == DriverCommand.KEY_SCAN]


def test_shared_shift_and_same_physical_key_are_released_only_after_last_owner(device):
    device.key_down("shift")
    device.key_down("A")
    device.key_down("a")
    device.key_up("A")
    assert key_commands(device) == [(0x2A, 0, 1), (0x1E, 0, 1)]
    device.key_up("shift")
    device.key_up("a")
    assert key_commands(device)[-2:] == [(0x2A, 0, 0), (0x1E, 0, 0)]


def test_cancelled_hold_can_still_release_but_cannot_start_another_press(device):
    device.key_down("A")
    device._cancel_event.set()
    device.key_up("A")
    assert key_commands(device) == [
        (0x2A, 0, 1), (0x1E, 0, 1), (0x1E, 0, 0), (0x2A, 0, 0),
    ]
    with pytest.raises(InputCancelled):
        device.key_down("b")


def test_uncertain_delivery_blocks_backend_switch_until_original_owner_releases(device):
    device.key_down("ctrl")
    device.transport.failure = "uncertain delivery"
    with pytest.raises(InputEmulationError) as failure:
        device.key_down("a")
    assert failure.value.cleanup_owner is device
    alternate = Transport()
    wrapper = InputEmulatorWrapper(**{f"{device.backend_id}_backend": device, "hid_backend": alternate})
    wrapper.set_connection_mode(device.backend_id)
    wrapper._active_mode = device.backend_id
    with pytest.raises(InputEmulationError, match="cleanup.*pending"):
        wrapper.set_connection_mode("hid")
    assert device.transport.closes == 0 and alternate.opens == 0
    device.transport.failure = None
    wrapper.set_connection_mode("hid")
    assert device.transport.commands[-1] == (DriverCommand.RELEASE_ALL, ())
    assert device.transport.closes == 1


def test_scroll_splits_both_axes_without_losing_displacement(device):
    device.scroll(300, -260)
    packets = [args for command, args in device.transport.commands if command == DriverCommand.MOUSE_WHEEL]
    assert packets == [(127, -127), (127, -127), (46, -6)]


@pytest.mark.parametrize("key", [True, 0, 255, "Ж"])
def test_invalid_physical_key_is_rejected_before_open(device, key):
    with pytest.raises(InputEmulationError):
        device.key_down(key)
    assert device.transport.opens == 0 and not device.transport.commands


def test_passive_probe_requires_both_ps2_endpoints_and_never_opens_a_handle():
    class Namespace:
        def __init__(self):
            self.seen = []
            self.mouse_present = False

        def QueryDosDeviceW(self, name, *_args):
            self.seen.append(name)
            return name == "ScrephPs2Keyboard" or self.mouse_present

    namespace = Namespace()
    ready, detail = probe_driver_device_paths("ps2_filter", kernel32=namespace)
    assert not ready and "ScrephPs2Mouse" in detail
    assert namespace.seen == ["ScrephPs2Keyboard", "ScrephPs2Mouse"]
    namespace.mouse_present = True
    assert probe_driver_device_paths("ps2_filter", kernel32=namespace)[0]


class Loopback(DriverTransport):
    def __init__(self):
        super().__init__("synthetic", kernel32=self)
        self.requests = []
        self.ping_failed = threading.Event()
        self.fail_ping = False
        self.closed = 0

    def CreateFileW(self, *_args):
        return 123

    def CloseHandle(self, _handle):
        self.closed += 1
        return True

    def _device_io_control(self, packet, _output_size):
        magic, version, command, sequence, *arguments = COMMAND_PACKET.unpack(packet)
        self.requests.append((command, arguments))
        if command == DriverCommand.PING and self.fail_ping:
            self.ping_failed.set()
            raise BackendError("lease expired")
        return ACK_PACKET.pack(magic, version, command, sequence, 0)


def test_driver_move_checks_dispatch_once_per_write(isolated_input_safety):
    transport = Loopback()
    owner = NativeDriverInputEmulator("vhf", transport=transport)
    transport.open()
    owner._connected = True
    try:
        assert_move_dispatch(isolated_input_safety, owner, lambda: sum(
            cmd == DriverCommand.MOVE_RELATIVE for cmd, _ in transport.requests))
    finally:
        owner.cleanup()


def test_heartbeat_failure_revokes_input_keeps_release_available_and_joins_on_close(monkeypatch):
    monkeypatch.setattr(driver_transport, "HEARTBEAT_INTERVAL_SECONDS", 0.01)
    transport = Loopback()
    transport.fail_ping = True
    try:
        transport.open()
        thread = transport._heartbeat_thread
        assert transport.ping_failed.wait(2)
        thread.join(2)
        assert not thread.is_alive()
        with pytest.raises(BackendError, match="lease failed"):
            transport.command(DriverCommand.KEY_SCAN, 0x1E, 0, 1)
        transport.command(DriverCommand.RELEASE_ALL)
    finally:
        transport.close()
    assert transport.cleanup_complete and transport.closed == 1
    assert [command for command, _ in transport.requests] == [DriverCommand.PING, DriverCommand.RELEASE_ALL]


@pytest.mark.parametrize("arguments", [(1, 2, 3, 4, 5), (True,), (2**31,), (-2**31 - 1,), (1.2,)])
def test_wire_rejects_truncation_or_non_integer_arguments_before_io(arguments):
    transport = Loopback()
    with pytest.raises(BackendError, match="four signed 32-bit"):
        transport.command(DriverCommand.MOVE_RELATIVE, *arguments)
    assert not transport.requests


@pytest.mark.parametrize("backend_id", ["vhf", "ps2_filter"])
@pytest.mark.parametrize("available", [False, True])
def test_generated_program_public_api_selects_native_driver_and_obeys_passive_preflight(
    backend_id, available, monkeypatch,
):
    from automation_runtime import type_text, press_hotkey, scroll, close_input
    from screph_input.actuation import (
        GuiActuationError, LiveGuiActuator, gui_actuator_scope,
    )
    from screph_input.input_devices import (
        actions, native_driver, wrapper,
    )
    from screph_input.settings import (
        default_input_emulation_settings,
    )
    from screph_input.windows_native import driver_devices

    settings = {**default_input_emulation_settings(), "connection_mode": backend_id, "keyboard_layout": "ru_RU"}
    transport = Transport()
    selected = []

    def create(selected_id):
        selected.append(selected_id)
        return transport

    monkeypatch.delenv("AM_CONTROL_FILE", raising=False)
    monkeypatch.setattr(wrapper, "load_input_emulation_settings", lambda **_kw: dict(settings))
    monkeypatch.setattr("screph_input.settings.load_input_emulation_settings", wrapper.load_input_emulation_settings)
    monkeypatch.setattr(native_driver, "create_driver_transport", create)
    monkeypatch.setattr(driver_devices, "probe_driver_device_paths", lambda _id: (available, "missing endpoint"))
    monkeypatch.setattr(NativeDriverInputEmulator, "_load_mouse_tracks", lambda _self: None)
    monkeypatch.setattr(NativeDriverInputEmulator, "refresh_windows_mouse_tuning", lambda _self, **_kw: None)
    monkeypatch.setattr(NativeDriverInputEmulator, "_wait", lambda self, _seconds: self._check_cancelled())
    monkeypatch.setattr(actions.InputActions, "_wait", lambda self, _seconds: self._check())
    monkeypatch.setattr(actions.windows_keyboard_layout, "_read_foreground",
                        lambda: actions.windows_keyboard_layout.ForegroundTextLayout(1, 2, 3, 0x04190419))
    actuator = LiveGuiActuator({"allow_live_actuation": True})
    with gui_actuator_scope(actuator):
        try:
            if not available:
                with pytest.raises(GuiActuationError, match="missing endpoint"):
                    press_hotkey("ctrl", "a")
                assert transport.opens == 0 and not transport.commands
                return
            press_hotkey("ctrl", "a")
            type_text("Я", profile="exact")  # ru_RU physical Z + Shift, no layout switching.
            scroll(2, direction="right", pause_after=0)
        finally:
            close_input()
    assert selected == [backend_id] and transport.opens == transport.closes == 1
    key_packets = [args for command, args in transport.commands if command == DriverCommand.KEY_SCAN]
    assert key_packets == [
        (0x1D, 0, 1), (0x1E, 0, 1), (0x1E, 0, 0), (0x1D, 0, 0),
        (0x2A, 0, 1), (0x2C, 0, 1), (0x2C, 0, 0), (0x2A, 0, 0),
    ]
    assert [args for command, args in transport.commands if command == DriverCommand.MOUSE_WHEEL] == [(0, 1), (0, 1)]
    assert transport.commands[-1] == (DriverCommand.RELEASE_ALL, ())
