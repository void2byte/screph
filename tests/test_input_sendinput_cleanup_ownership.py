"""Diagnostic SendInput ownership checks with a synthetic User32 facade."""

from contextlib import contextmanager
import threading

import pytest

from screph_input.windows_native.backends import (
    Win32InputApi, Win32SendInputBackend,
)
from screph_input.windows_native.driver_transport import BackendError


class Api:
    def __init__(self):
        self.mouse_events = []
        self.key_events = []
        self.cursor_reads = 0
        self.on_key = self.on_mouse = self.on_cursor = None
        self.key_error = None
        self.fail_up_keys = set()
        self.fail_up_buttons = set()

    def cursor_position(self):
        self.cursor_reads += 1
        if self.on_cursor:
            self.on_cursor()
        return 0, 0

    def virtual_screen(self):
        return -1920, 0, 3840, 1080

    def send_mouse(self, x, y, data, flags):
        self.mouse_events.append((x, y, data, flags))
        if self.on_mouse:
            self.on_mouse(flags)
        if flags in self.fail_up_buttons:
            raise RuntimeError("mouse release unconfirmed")

    def send_key(self, scan_code, *, key_up, extended):
        self.key_events.append((scan_code, key_up, extended))
        if self.on_key:
            self.on_key(scan_code, key_up)
        if key_up and scan_code in self.fail_up_keys:
            raise RuntimeError("key release unconfirmed")
        if not key_up and self.key_error and scan_code == 0x1E:
            raise self.key_error

    def vk_key_scan(self, character):
        return {"a": 0x41, "A": 0x141}.get(character, -1)

    def scan_for_vk(self, virtual_key):
        return {0x41: (0x1E, False), 0x10: (0x2A, False)}[virtual_key]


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


def test_closed_owner_requires_explicit_initialize_and_old_actions_cannot_reopen():
    api = Api()
    owner = Win32SendInputBackend(api)
    owner.mouse_press("left")
    owner.cleanup()
    assert owner.cleanup_complete and not owner._held_buttons
    reads, effects = api.cursor_reads, len(api.mouse_events)
    for operation in (lambda: owner.mouse_press("left"), lambda: owner.mouse_release("left"),
                      lambda: owner.move_to(1, 1), lambda: owner.scroll(1),
                      lambda: owner.key_press_with_delay("A", 0)):
        with pytest.raises(BackendError):
            operation()
    assert api.cursor_reads == reads and len(api.mouse_events) == effects
    owner.initialize()
    assert owner.mouse_press("left")
    owner.cleanup()


def test_uncertain_button_press_is_retained_and_all_releases_are_independent():
    api = Api()
    owner = Win32SendInputBackend(api)
    owner.mouse_press("left")
    owner.mouse_press("right")
    original = RuntimeError("button delivery unknown")

    def fail_after_effect(flags):
        if flags == Win32InputApi.MOUSEEVENTF_MIDDLEDOWN:
            raise original

    api.on_mouse = fail_after_effect
    with pytest.raises(RuntimeError) as error:
        owner.mouse_press("middle")
    assert error.value is original and error.value.cleanup_owner is owner
    assert owner._held_buttons == {"left", "right", "middle"}
    api.on_mouse = None
    api.fail_up_buttons = {Win32InputApi.MOUSEEVENTF_RIGHTUP}
    with pytest.raises(BackendError, match="mouse release unconfirmed"):
        owner.cleanup()
    assert owner._held_buttons == {"right"} and not owner.cleanup_complete
    attempts = list(api.mouse_events)
    for operation in (owner.initialize, owner.probe, lambda: owner.mouse_press("left")):
        with pytest.raises(BackendError):
            operation()
    assert api.mouse_events == attempts
    api.fail_up_buttons.clear()
    owner.cleanup()
    assert owner.cleanup_complete
    flags = [event[3] for event in api.mouse_events]
    assert flags.count(Win32InputApi.MOUSEEVENTF_LEFTUP) == 1
    assert flags.count(Win32InputApi.MOUSEEVENTF_MIDDLEUP) == 1
    assert flags.count(Win32InputApi.MOUSEEVENTF_RIGHTUP) == 2


@pytest.mark.parametrize("release_fails", [False, True])
def test_key_failure_releases_modifiers_and_preserves_primary_error(release_fails):
    api = Api()
    owner = Win32SendInputBackend(api)
    original = RuntimeError("key delivery unknown")
    api.key_error = original
    if release_fails:
        api.fail_up_keys = {0x1E}
    with pytest.raises(RuntimeError) as error:
        owner.key_press_with_delay("A", 0)
    assert error.value is original and error.value.cleanup_owner is owner
    assert (0x2A, True, False) in api.key_events
    assert (0x1E, True, False) in api.key_events
    assert (0x2A, False) not in owner._held_keys
    if release_fails:
        assert "key release unconfirmed" in str(error.value.cleanup_error)
        assert owner._held_keys == {(0x1E, False)}
        with pytest.raises(BackendError):
            owner.cleanup()
    else:
        assert owner._held_keys == set()
    api.fail_up_keys.clear()
    owner.cleanup()
    assert owner.cleanup_complete
    assert api.key_events.count((0x2A, True, False)) == 1


def test_stop_revokes_typing_during_modifier_dispatch_and_preserves_same_owner():
    api = Api()
    owner = Win32SendInputBackend(api)
    entered, unblock = threading.Event(), threading.Event()

    def block(scan, key_up):
        if not key_up:
            entered.set()
            assert unblock.wait(3)

    api.on_key = block
    typer, errors = spawn(lambda: owner.key_press_with_delay("A", 60000))
    assert entered.wait(3)
    stopper, stop_errors = spawn(owner.stop_input)
    assert owner._cancel.wait(3)
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    unblock.set()
    finish(typer)
    finish(stopper)
    assert len(errors) == 1 and not stop_errors
    assert api.key_events == [(0x2A, False, False), (0x2A, True, False)]
    api.on_key = None
    assert owner.mouse_press("left")
    owner.cleanup()


def test_stop_interrupts_delay_and_releases_all_held_inputs_even_when_one_fails():
    api = Api()
    owner = Win32SendInputBackend(api)
    owner.mouse_press("left")
    entered = threading.Event()
    api.on_key = lambda scan, up: entered.set() if scan == 0x1E and not up else None
    typer, errors = spawn(lambda: owner.key_press_with_delay("A", 60000))
    assert entered.wait(3)
    api.fail_up_keys = {0x1E}
    with pytest.raises(BackendError):
        owner.stop_input()
    finish(typer)
    assert len(errors) == 1
    assert owner._held_keys == {(0x1E, False)} and not owner._held_buttons
    assert api.key_events.count((0x2A, True, False)) == 1
    assert [event[3] for event in api.mouse_events].count(Win32InputApi.MOUSEEVENTF_LEFTUP) == 1
    with pytest.raises(BackendError):
        owner.initialize()
    api.fail_up_keys.clear()
    owner.stop_input()
    assert not owner._held_keys
    assert owner.mouse_press("right")
    owner.cleanup()


@pytest.mark.parametrize("cleanup", [False, True])
def test_reentrant_stop_or_cleanup_during_down_never_forgets_unconfirmed_press(cleanup):
    api = Api()
    owner = Win32SendInputBackend(api)

    def cancel_inside_send(flags):
        if flags == Win32InputApi.MOUSEEVENTF_LEFTDOWN:
            with pytest.raises(BackendError, match="pending"):
                (owner.cleanup if cleanup else owner.stop_input)()

    api.on_mouse = cancel_inside_send
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    assert owner._held_buttons == {"left"}
    assert [event[3] for event in api.mouse_events] == [Win32InputApi.MOUSEEVENTF_LEFTDOWN]
    api.on_mouse = None
    owner.cleanup()
    assert not owner._held_buttons and owner.cleanup_complete


def test_cleanup_during_initialize_does_not_publish_late_initialized_state():
    api = Api()
    owner = Win32SendInputBackend(api)
    entered, unblock = threading.Event(), threading.Event()

    def block():
        entered.set()
        assert unblock.wait(3)

    api.on_cursor = block
    initializer, errors = spawn(owner.initialize)
    assert entered.wait(3)
    closer, close_errors = spawn(owner.cleanup)
    assert owner._cancel.wait(3)
    with pytest.raises(BackendError):
        owner.initialize()
    unblock.set()
    finish(initializer)
    finish(closer)
    assert len(errors) == 1 and not close_errors
    assert not owner._initialized and owner.cleanup_complete
    assert not api.key_events and not api.mouse_events


def test_cleanup_between_check_and_native_admission_keeps_closed_owner_clean():
    api = Api()
    owner = Win32SendInputBackend(api)
    owner.initialize()
    native_io = owner._native_io
    revoked = False

    @contextmanager
    def revoke(generation=None, **options):
        nonlocal revoked
        if generation is not None and not revoked:
            revoked = True
            owner.cleanup()
        with native_io(generation, **options):
            yield

    owner._native_io = revoke
    with pytest.raises(BackendError):
        owner.mouse_press("left")
    assert not api.mouse_events and not owner._held_buttons
    owner.cleanup()
    assert owner.cleanup_complete


def test_earlier_stop_does_not_clear_newer_reentrant_stop():
    api = Api()
    owner = Win32SendInputBackend(api)
    owner.mouse_press("left")

    def newer_stop(flags):
        if flags == Win32InputApi.MOUSEEVENTF_LEFTUP:
            with pytest.raises(BackendError, match="pending"):
                owner.stop_input()

    api.on_mouse = newer_stop
    owner.stop_input()
    with pytest.raises(BackendError):
        owner.mouse_press("right")
    api.on_mouse = None
    owner.stop_input()
    assert owner.mouse_press("right")
    owner.cleanup()


def test_cleanup_after_vertical_wheel_rejects_late_horizontal_wheel():
    api = Api()
    owner = Win32SendInputBackend(api)

    def revoke(flags):
        if flags == Win32InputApi.MOUSEEVENTF_WHEEL:
            with pytest.raises(BackendError, match="pending"):
                owner.cleanup()

    api.on_mouse = revoke
    with pytest.raises(BackendError):
        owner.scroll(1, 1)
    assert len(api.mouse_events) == 1
    owner.cleanup()
    assert owner.cleanup_complete


def test_cleanup_waits_for_inflight_send_and_old_operation_cannot_reopen():
    api = Api()
    owner = Win32SendInputBackend(api)
    entered, unblock = threading.Event(), threading.Event()

    def block(flags):
        if flags == Win32InputApi.MOUSEEVENTF_LEFTDOWN:
            entered.set()
            assert unblock.wait(3)

    api.on_mouse = block
    presser, errors = spawn(lambda: owner.mouse_press("left"))
    assert entered.wait(3)
    closer, close_errors = spawn(owner.cleanup)
    assert owner._cancel.wait(3)
    assert not owner.cleanup_complete
    with pytest.raises(BackendError):
        owner.initialize()
    unblock.set()
    finish(presser)
    finish(closer)
    assert len(errors) == 1 and not close_errors
    assert [event[3] for event in api.mouse_events] == [Win32InputApi.MOUSEEVENTF_LEFTDOWN, Win32InputApi.MOUSEEVENTF_LEFTUP]
    assert owner.cleanup_complete
