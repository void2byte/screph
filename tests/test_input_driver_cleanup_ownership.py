"""Driver lifecycle regressions using only synthetic API/transport owners."""

import threading
import time
from contextlib import contextmanager

import pytest

from screph_input.windows_native.backends import DriverInputBackend
from screph_input.windows_native.driver_transport import (
    ACK_PACKET, COMMAND_PACKET, BackendError, DriverCommand, DriverTransport,
    Ps2FilterTransportPair,
)


class Api:
    def cursor_position(self):
        return 0, 0

    def vk_key_scan(self, character):
        return {"a": 0x41, "A": 0x141}[character]

    def scan_for_vk(self, key):
        return {0x41: (0x1E, False), 0x10: (0x2A, False)}[key]


class Transport:
    def __init__(self):
        self.commands = []
        self.opens = 0
        self.closes = 0
        self.opened = False
        self.on_open = self.on_command = self.on_close = None
        self.release_error = self.close_error = self.open_error = None

    def open(self):
        self.opens += 1
        self.opened = True
        if self.on_open:
            self.on_open()
        if self.open_error:
            raise self.open_error

    def command(self, command, *arguments):
        assert self.opened
        self.commands.append((command, arguments))
        if self.on_command:
            self.on_command(command)
        if command == DriverCommand.RELEASE_ALL and self.release_error:
            raise self.release_error

    def close(self):
        self.closes += 1
        if self.on_close:
            self.on_close()
        if self.close_error:
            raise self.close_error
        self.opened = False

    def probe(self):
        return True, "synthetic"


class Kernel:
    def __init__(self):
        self.opened = 0
        self.closed = []
        self.close_result = True
        self.close_error = None
        self.on_open = self.on_close = None

    def CreateFileW(self, *args):
        self.opened += 1
        if self.on_open:
            self.on_open()
        return 41

    def CloseHandle(self, handle):
        self.closed.append(handle)
        if self.on_close:
            self.on_close()
        if self.close_error:
            raise self.close_error
        return self.close_result


class NativeTransport(DriverTransport):
    def __init__(self, kernel):
        super().__init__("synthetic", kernel)
        self.commands = []
        self.on_command = None

    def _device_io_control(self, request, output_size):
        magic, version, command, sequence, *args = COMMAND_PACKET.unpack(request)
        self.commands.append(command)
        if self.on_command:
            self.on_command(command)
        return ACK_PACKET.pack(magic, version, command, sequence, 0)


def backend(transport):
    return DriverInputBackend("ps2_filter", "synthetic", "synthetic",
                              transport=transport, api=Api())


def spawn(operation):
    errors = []

    def run():
        try:
            operation()
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, errors


def finish(thread):
    thread.join(3)
    assert not thread.is_alive()


@pytest.mark.parametrize("unknown_exception", [False, True])
def test_native_close_uncertainty_retains_owner_without_numeric_retry(unknown_exception):
    api = Kernel()
    transport = NativeTransport(api)
    transport.open()
    if unknown_exception:
        api.close_error = RuntimeError("native outcome unknown")
    else:
        api.close_result = False
    for _ in range(2):
        with pytest.raises((RuntimeError, BackendError)) as captured:
            transport.close()
        assert captured.value.cleanup_owner is transport
        assert transport.handle == 41 and not transport.cleanup_complete
        with pytest.raises(BackendError):
            transport.open()
        with pytest.raises(BackendError):
            transport.command(DriverCommand.MOUSE_BUTTON, 1, 1)
    assert api.closed == [41]
    assert api.opened == 1


def test_release_failure_keeps_same_connection_until_confirmed_cleanup():
    transport = Transport()
    owner = backend(transport)
    owner.mouse_press("left")
    transport.release_error = RuntimeError("release unconfirmed")
    with pytest.raises(RuntimeError, match="release unconfirmed") as captured:
        owner.cleanup()
    assert captured.value.cleanup_owner is owner
    assert transport.opened and transport.closes == 0
    for operation in (owner.initialize, lambda: owner.mouse_press("left"), owner.probe):
        with pytest.raises(BackendError):
            operation()
    transport.release_error = None
    owner.cleanup()
    assert owner.cleanup_complete and transport.closes == 1
    with pytest.raises(BackendError):
        owner.move_to(1, 1)
    owner.initialize()
    assert transport.opens == 2
    assert owner.mouse_press("left")
    owner.cleanup()


def test_successful_release_is_not_repeated_while_native_close_remains_pending():
    transport = Transport()
    owner = backend(transport)
    owner.mouse_press("left")
    transport.close_error = RuntimeError("close pending")
    for _ in range(2):
        with pytest.raises(RuntimeError, match="close pending"):
            owner.cleanup()
    assert [command for command, _ in transport.commands].count(DriverCommand.RELEASE_ALL) == 1
    assert owner._connected and not owner.cleanup_complete


def test_stop_revokes_move_sequence_and_releases_before_next_operation():
    transport = Transport()
    owner = backend(transport)
    entered, unblock = threading.Event(), threading.Event()

    def block(command):
        if command == DriverCommand.MOVE_RELATIVE:
            entered.set()
            assert unblock.wait(3)

    transport.on_command = block
    mover, move_errors = spawn(lambda: owner.move_to(1000, 0))
    assert entered.wait(3)
    stopper, stop_errors = spawn(owner.stop_input)
    assert owner._cancel.wait(3)
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    unblock.set()
    finish(mover)
    finish(stopper)
    assert len(move_errors) == 1 and not stop_errors
    commands = [command for command, _ in transport.commands]
    assert commands == [DriverCommand.PING, DriverCommand.MOVE_RELATIVE, DriverCommand.RELEASE_ALL]
    transport.on_command = None
    assert owner.mouse_press("left")
    owner.cleanup()


def test_cleanup_during_command_prevents_late_steps_and_implicit_reopen():
    transport = Transport()
    owner = backend(transport)
    entered, unblock = threading.Event(), threading.Event()

    def block(command):
        if command == DriverCommand.MOVE_RELATIVE:
            entered.set()
            assert unblock.wait(3)

    transport.on_command = block
    mover, move_errors = spawn(lambda: owner.move_to(1000, 0))
    assert entered.wait(3)
    closer, close_errors = spawn(owner.cleanup)
    assert owner._cancel.wait(3)
    assert transport.closes == 0
    with pytest.raises(BackendError):
        owner.initialize()
    unblock.set()
    finish(mover)
    finish(closer)
    assert len(move_errors) == 1 and not close_errors
    assert transport.opens == transport.closes == 1
    assert owner.cleanup_complete
    with pytest.raises(BackendError):
        owner.scroll(1)


def test_reentrant_cleanup_during_command_keeps_resource_for_retry():
    transport = Transport()
    owner = backend(transport)
    captured = []

    def close_inside_command(command):
        if command == DriverCommand.MOVE_RELATIVE:
            with pytest.raises(BackendError) as error:
                owner.cleanup()
            captured.append(error.value)

    transport.on_command = close_inside_command
    with pytest.raises(BackendError):
        owner.move_to(1000, 0)
    assert captured[0].cleanup_owner is owner
    assert transport.closes == 0 and transport.opened
    owner.cleanup()
    assert transport.closes == 1 and owner.cleanup_complete


def test_stop_interrupts_key_delay_and_retry_releases_failed_modifier_state():
    transport = Transport()
    owner = backend(transport)
    pressed = threading.Event()
    transport.on_command = lambda command: pressed.set() if command == DriverCommand.KEY_SCAN else None
    typer, errors = spawn(lambda: owner.key_press_with_delay("A", 60000))
    assert pressed.wait(3)
    owner.stop_input()
    finish(typer)
    assert len(errors) == 1
    assert transport.commands[-1][0] == DriverCommand.RELEASE_ALL
    assert len([c for c, _ in transport.commands if c == DriverCommand.KEY_SCAN]) <= 2
    owner.cleanup()


def test_delayed_open_retains_returned_handle_and_cannot_start_ping_after_cleanup():
    transport = Transport()
    owner = backend(transport)
    entered, unblock = threading.Event(), threading.Event()

    def block():
        entered.set()
        assert unblock.wait(3)

    transport.on_open = block
    opener, open_errors = spawn(owner.initialize)
    assert entered.wait(3)
    closer, close_errors = spawn(owner.cleanup)
    assert owner._cancel.wait(3)
    with pytest.raises(BackendError):
        owner.initialize()
    unblock.set()
    finish(opener)
    finish(closer)
    assert len(open_errors) == 1 and not close_errors
    assert transport.commands == []
    assert transport.closes == 1 and owner.cleanup_complete


def test_delayed_native_close_rejects_open_and_reentrant_close():
    api = Kernel()
    transport = NativeTransport(api)
    transport.open()
    entered, unblock = threading.Event(), threading.Event()

    def block():
        with pytest.raises(BackendError):
            transport.close()
        entered.set()
        assert unblock.wait(3)

    api.on_close = block
    closer, errors = spawn(transport.close)
    assert entered.wait(3)
    assert not transport.cleanup_complete
    with pytest.raises(BackendError):
        transport.open()
    unblock.set()
    finish(closer)
    assert not errors and api.closed == [41] and transport.cleanup_complete
    api.on_close = None
    transport.open()
    assert api.opened == 2
    transport.close()


def test_native_close_during_delayed_open_never_loses_returned_handle():
    api = Kernel()
    transport = NativeTransport(api)
    entered, unblock = threading.Event(), threading.Event()

    def block():
        entered.set()
        assert unblock.wait(3)

    api.on_open = block
    opener, open_errors = spawn(transport.open)
    assert entered.wait(3)
    closer, close_errors = spawn(transport.close)
    # Close revocation is observable without acquiring the native I/O lock.
    deadline = time.monotonic() + 3
    while True:
        with transport._state_lock:
            revoked = transport._closing
        if revoked or time.monotonic() > deadline:
            break
        time.sleep(0.001)
    assert revoked
    unblock.set()
    finish(opener)
    finish(closer)
    assert len(open_errors) == 1 and not close_errors
    assert api.closed == [41] and transport.cleanup_complete


def test_pair_release_retries_only_unconfirmed_device_and_close_keeps_both_owners():
    keyboard, mouse = Transport(), Transport()
    pair = Ps2FilterTransportPair(keyboard, mouse)
    owner = backend(pair)
    owner.key_press_with_delay("a", 0)
    owner.mouse_press("left")
    mouse.release_error = RuntimeError("mouse release failed")
    with pytest.raises(BackendError, match="mouse release failed"):
        owner.cleanup()
    assert keyboard.closes == mouse.closes == 0
    mouse.release_error = None
    owner.cleanup()
    assert [c for c, _ in keyboard.commands].count(DriverCommand.RELEASE_ALL) == 1
    assert [c for c, _ in mouse.commands].count(DriverCommand.RELEASE_ALL) == 2
    assert keyboard.closes == mouse.closes == 1


def test_pair_partial_open_preserves_original_error_and_cleanup_owner():
    keyboard, mouse = Transport(), Transport()
    pair = Ps2FilterTransportPair(keyboard, mouse)
    original = RuntimeError("mouse open failed after acquiring handle")
    mouse.open_error = original
    keyboard.close_error = RuntimeError("keyboard close pending")
    with pytest.raises(RuntimeError) as error:
        pair.open()
    assert error.value is original and error.value.cleanup_owner is pair
    assert "keyboard close pending" in str(error.value.cleanup_error)
    assert mouse.closes == 1 and keyboard.opened
    with pytest.raises(BackendError):
        pair.open()
    keyboard.close_error = None
    pair.close()
    assert mouse.closes == 1 and keyboard.closes == 2


def test_failed_probe_close_does_not_report_ready_or_lose_native_owner():
    api = Kernel()
    api.close_result = False
    transport = NativeTransport(api)
    with pytest.raises(BackendError, match="CloseHandle") as error:
        transport.probe()
    assert error.value.cleanup_owner is transport
    assert transport.handle == 41 and api.closed == [41]
    with pytest.raises(BackendError):
        transport.probe()
    assert api.closed == [41]


def test_backend_retains_failed_temporary_probe_owner_instead_of_noop_cleanup():
    api = Kernel()
    api.close_result = False
    transport = NativeTransport(api)
    owner = backend(transport)
    with pytest.raises(BackendError) as error:
        owner.probe()
    assert error.value.cleanup_owner is owner
    for operation in (owner.cleanup, owner.initialize, owner.probe):
        with pytest.raises(BackendError):
            operation()
    assert not owner.cleanup_complete and transport.handle == 41
    assert api.closed == [41] and api.opened == 1


def test_pair_close_callback_cannot_close_same_native_owner_reentrantly():
    keyboard, mouse = Transport(), Transport()
    pair = Ps2FilterTransportPair(keyboard, mouse)
    pair.open()

    def nested_close():
        with pytest.raises(BackendError, match="pending"):
            pair.close()

    keyboard.on_close = nested_close
    pair.close()
    assert keyboard.closes == mouse.closes == 1


def test_cleanup_between_sequence_check_and_dispatch_revokes_packet_admission():
    transport = Transport()
    owner = backend(transport)
    owner.initialize()
    native_io = owner._native_io
    revoked = False

    @contextmanager
    def revoke_before_reservation(generation=None, **options):
        nonlocal revoked
        if generation is not None and not revoked:
            revoked = True
            owner.cleanup()
        with native_io(generation, **options):
            yield

    owner._native_io = revoke_before_reservation
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    assert [command for command, _ in transport.commands] == [DriverCommand.PING]
    assert transport.opens == transport.closes == 1
    owner.cleanup()
    assert owner.cleanup_complete and not owner._release_required
    assert transport.closes == 1


def test_uncertain_dispatch_blocks_repeating_action_until_release():
    transport = Transport()
    owner = backend(transport)

    def fail_after_effect(command):
        if command == DriverCommand.MOUSE_BUTTON:
            raise RuntimeError("delivery outcome unknown")

    transport.on_command = fail_after_effect
    with pytest.raises(RuntimeError, match="outcome unknown"):
        owner.mouse_press("left")
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    assert [command for command, _ in transport.commands].count(DriverCommand.MOUSE_BUTTON) == 1
    transport.on_command = None
    owner.stop_input()
    assert transport.commands[-1][0] == DriverCommand.RELEASE_ALL
    owner.cleanup()


def test_earlier_stop_cannot_clear_later_reentrant_revocation():
    transport = Transport()
    owner = backend(transport)
    owner.mouse_press("left")

    def revoke_again(command):
        if command == DriverCommand.RELEASE_ALL:
            with pytest.raises(BackendError, match="pending"):
                owner.stop_input()

    transport.on_command = revoke_again
    owner.stop_input()
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    transport.on_command = None
    owner.stop_input()
    assert owner.mouse_press("left")
    owner.cleanup()


@pytest.mark.parametrize("release_fails", [False, True])
def test_key_failure_attempts_release_and_retains_primary_error(release_fails):
    transport = Transport()
    owner = backend(transport)
    original = RuntimeError("key dispatch outcome unknown")
    key_commands = 0

    def fail_second_key(command):
        nonlocal key_commands
        if command == DriverCommand.KEY_SCAN:
            key_commands += 1
            if key_commands == 2:
                raise original

    transport.on_command = fail_second_key
    if release_fails:
        transport.release_error = RuntimeError("release unconfirmed")
    with pytest.raises(RuntimeError) as captured:
        owner.key_press_with_delay("A", 0)
    assert captured.value is original and captured.value.cleanup_owner is owner
    assert transport.commands[-1][0] == DriverCommand.RELEASE_ALL
    assert key_commands == 2 and transport.closes == 0
    if release_fails:
        assert "release unconfirmed" in str(captured.value.cleanup_error)
        with pytest.raises(RuntimeError, match="release unconfirmed"):
            owner.cleanup()
        assert transport.closes == 0
    transport.on_command = None
    transport.release_error = None
    owner.cleanup()
    assert owner.cleanup_complete and transport.closes == 1
