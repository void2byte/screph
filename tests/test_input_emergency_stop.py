from contextlib import contextmanager
import threading
import time
from types import SimpleNamespace

import pytest

from screph_input.input_devices import emergency
from screph_input.input_devices.actions import InputActions, _INPUT_OPERATION_LOCK
from screph_input.input_devices.capabilities import InputCapabilities
from screph_input.input_devices.relative_input import RelativeInputEmulator
from tests.input_safety_test_support import isolated_input_safety


def decision(owner, button="continue"):
    description = owner.describe_dialog()
    return owner.resolve_dialog(dialog_id=description["dialog_id"], generation=description["generation"], button=button)


def released(owner):
    owner.service_latch()
    assert owner._worker is not None
    owner._worker.join(2)
    assert not owner._worker.is_alive()


def test_three_distinct_escapes_ignore_repeat_and_sustained_hold():
    calls, now = [], [0.0]
    detector = emergency.EscapePressDetector(calls.append, now=lambda: now[0])
    for _ in range(10):
        detector.feed("escape", True)
    assert calls == []
    detector.feed("escape", False)
    for tick in (0.2, 0.4):
        now[0] = tick
        detector.feed("escape", True)
        detector.feed("escape", False)
    assert calls == ["Escape x3"]


def test_triple_window_expires_and_injected_events_do_not_count():
    calls, now = [], [0.0]
    detector = emergency.EscapePressDetector(calls.append, now=lambda: now[0])
    for tick in (0, 3, 6):
        now[0] = tick
        detector.feed("escape", True)
        detector.feed("escape", False)
    for _ in range(3):
        detector.feed("escape", True, injected=True)
        detector.feed("escape", False, injected=True)
    assert calls == []
    for key in ("control", "alt", "pause"):
        detector.feed(key, True)
    assert calls == ["Ctrl+Alt+Pause"]


def test_make_only_pause_and_independent_modifier_sides():
    calls, now = [], [0.0]
    detector = emergency.EscapePressDetector(calls.append, now=lambda: now[0])
    detector.feed("control_left", True)
    detector.feed("control_right", True)
    detector.feed("control_left", False)
    detector.feed("alt_right", True)
    detector.feed("pause", True)
    detector.feed("pause", True)  # Chatter, not a second operator press.
    now[0] = 1.0
    detector.feed("pause", True)  # A new make-only Pause after Continue.
    assert calls == ["Ctrl+Alt+Pause", "Ctrl+Alt+Pause"]


def test_latch_survives_new_owners_and_operator_resume_never_revives_old_ticket(isolated_input_safety):
    owner = isolated_input_safety
    old = owner.capture_ticket()
    owner.latch("Escape x3")
    with pytest.raises(emergency.InputEmergencyStopped):
        InputActions()._safety.capture_ticket()
    released(owner)
    decision(owner)
    with pytest.raises(emergency.InputEmergencyStopped):
        owner.check(old)
    owner.check(owner.capture_ticket())


def test_stale_double_dialog_action_and_unknown_release_cannot_resume(isolated_input_safety):
    owner = isolated_input_safety
    owner.capture_ticket()
    class Unknown:
        def release_for_emergency(self):
            return {"status": "sent_unconfirmed", "backend": "serial"}
    participant = Unknown()
    owner.register(participant)
    owner.latch()
    released(owner)
    assert owner.status().release_status == "unknown"
    with pytest.raises(Exception, match="unconfirmed"):
        decision(owner)
    assert owner.status().state == "latched"


class FakeDevice(RelativeInputEmulator):
    capabilities = InputCapabilities()
    def __init__(self):
        super().__init__()
        self.events = []
        self.down = threading.Event()
    def initialize(self):
        self._check_cancelled()
        return True
    def _send_command(self, flag, x=0, y=0, key=0, modifier=0):
        if flag not in (5, 7):
            emergency.check_input_dispatch()
        self.events.append((flag, key))
        if flag == 4:
            self.down.set()
    def stop_input(self):
        for key in tuple(self._pressed_keys):
            self.key_up(key)
        return True


class FakeWrapper:
    def __init__(self, device):
        self.device = device
    @contextmanager
    def action(self, cancel_event):
        settings = {"typing_profile": "exact", "keyboard_layout": "en_US"}
        self.device.configure(settings, cancel_event=cancel_event)
        yield self.device, settings
    def release_for_emergency(self):
        self.device.stop_input()
        return {"status": "confirmed", "backend": "hid"}
    def cleanup(self):
        self.device.stop_input()


def test_panic_interrupts_held_key_release_runs_and_new_commands_are_dropped(isolated_input_safety):
    owner = isolated_input_safety
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    errors = []
    def run():
        try:
            actions.press_key("a", delay=10000)
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=run)
    thread.start()
    assert device.down.wait(1)
    owner.latch()
    released(owner)
    thread.join(1)
    assert not thread.is_alive()
    assert isinstance(errors[0], emergency.InputEmergencyStopped)
    assert [flag for flag, _key in device.events] == [4, 5]
    assert not actions._cancel.is_set()
    with pytest.raises(emergency.InputEmergencyStopped):
        actions.press_key("b")
    decision(owner)
    actions.press_key("c", delay=0)
    assert [flag for flag, _key in device.events] == [4, 5, 4, 5]
    actions.close()


def test_old_generation_waiting_for_operation_lock_is_discarded_even_after_resume(isolated_input_safety):
    owner = isolated_input_safety
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    captured, release_capture = threading.Event(), threading.Event()
    original = owner.wait_until_armed
    def capture(ticket, **kwargs):
        original(ticket, **kwargs)
        captured.set()
        release_capture.wait(2)
    owner.wait_until_armed = capture
    errors = []
    def run():
        try:
            actions.press_key("a", delay=0)
        except BaseException as exc:
            errors.append(exc)
    thread = threading.Thread(target=run)
    thread.start()
    assert captured.wait(1)
    owner.latch()
    released(owner)
    decision(owner)
    release_capture.set()
    thread.join(1)
    assert isinstance(errors[0], emergency.InputEmergencyStopped)
    assert device.events == []


def test_finish_is_owner_scoped_and_no_host_process_is_terminated(isolated_input_safety):
    owner = isolated_input_safety
    called = threading.Event()
    owner.register_execution_owner(name="Test run", finish_callback=called.set)
    owner.capture_ticket()
    owner.latch()
    released(owner)
    assert owner.describe_dialog()["buttons"][1]["label"] == "Завершить выполнение ввода"
    decision(owner, "finish")
    assert called.wait(1)
    assert owner.status().state == "finished"
    with pytest.raises(emergency.InputEmergencyStopped):
        InputActions()._safety.capture_ticket()


def test_unavailable_indicator_blocks_before_device_preparation(monkeypatch):
    class FailedHost:
        def __init__(self, _owner): pass
        def start(self): raise RuntimeError("capture exclusion unavailable")
    owner = emergency.InputSafetyCoordinator(platform_factory=FailedHost)
    monkeypatch.setattr(emergency, "_GLOBAL", owner)
    device = FakeDevice()
    with pytest.raises(emergency.InputEmergencyStopped, match="not ready"):
        InputActions(emulator=FakeWrapper(device)).press_key("a")
    assert device.events == []
    assert owner.status().state == "latched"


def test_hid_feature_snapshot_latch_prevents_effect_set_but_allows_release(isolated_input_safety):
    from tests.test_input_hid_reopen_ack import Clock, CachedFeatureDevice, transport, ack
    from screph_input.input_devices import hid_transport as hid
    owner = isolated_input_safety
    device = CachedFeatureDevice(Clock(), ack(12, hid.COMMAND_RELEASE_ALL))
    link = transport(device)
    original = device.get_feature_report
    def snapshot(*args):
        result = original(*args)
        owner.latch("during GET_REPORT")
        return result
    device.get_feature_report = snapshot
    with pytest.raises(emergency.InputEmergencyStopped):
        link.send_command(4, key=ord("a"))
    assert device.writes == []
    device.get_feature_report = original
    link.send_command(hid.COMMAND_RELEASE_ALL)
    assert [data[4] for data in device.writes] == [hid.COMMAND_RELEASE_ALL]


def test_operator_dialog_decision_is_single_use_and_public_read_does_not_resume(isolated_input_safety):
    from screph_input import input_controller
    owner = isolated_input_safety
    owner.capture_ticket()
    input_controller.request_input_emergency_stop()
    released(owner)
    description = input_controller.describe_input_safety_dialog()
    assert input_controller.input_safety_status().state == "latched"
    input_controller.resolve_input_safety_dialog(dialog_id=description["dialog_id"],
        generation=description["generation"], button="continue")
    with pytest.raises(Exception, match="stale"):
        input_controller.resolve_input_safety_dialog(dialog_id=description["dialog_id"],
            generation=description["generation"], button="continue")


def test_close_is_observable_and_never_reopens_same_generation(isolated_input_safety):
    owner = isolated_input_safety
    owner.capture_ticket()
    owner.latch()
    released(owner)
    before = owner.describe_dialog()
    assert before["buttons"][2] == {"id": "close", "label": "Закрыть", "enabled": True}
    owner.publish_dialog_visibility(before["generation"], True)
    result = decision(owner, "close")
    assert result["status"] == "close_requested"
    assert result["dialog"]["visible"]  # Native lane has not hidden it yet.
    assert result["dialog"]["close_requested"]
    assert not result["dialog"]["buttons"][2]["enabled"]
    owner.publish_dialog_visibility(before["generation"], False)
    for _ in range(3):
        description = owner.describe_dialog()
        assert not description["presentation_requested"] and not description["visible"]
        assert description["generation"] == before["generation"] and description["pending"]
    assert owner.status().state == "latched"


def test_late_platform_start_return_never_restores_failed_readiness(monkeypatch):
    class RaceHost:
        def __init__(self, owner): self.owner = owner
        def start(self): self.owner.platform_failed("Raw Input callback failed during startup")
    owner = emergency.InputSafetyCoordinator(platform_factory=RaceHost)
    with pytest.raises(emergency.InputEmergencyStopped):
        owner.capture_ticket()
    assert not owner.status().ready
    assert owner.status().state == "latched"


def test_pending_native_release_remains_observable_and_finish_does_not_claim_exit(isolated_input_safety):
    owner = isolated_input_safety
    gate, finished = threading.Event(), threading.Event()
    class Pending:
        def release_for_emergency(self):
            gate.wait(3)
            return {"status": "confirmed"}
    pending = Pending()
    owner.register(pending)
    owner.register_execution_owner(name="Owner", finish_callback=finished.set)
    owner.capture_ticket()
    owner.latch()
    owner.service_latch()
    owner._release_started -= 3
    assert owner.status().release_status == "pending_native_io"
    result = decision(owner, "finish")
    assert result["safety"]["finish_status"] == "waiting_for_release"
    assert not finished.is_set()
    gate.set()
    assert finished.wait(1)


def test_closed_input_clients_are_not_presented_as_active(isolated_input_safety):
    owner = isolated_input_safety
    actions = InputActions(emulator=FakeWrapper(FakeDevice()))
    assert owner.status().active_clients == 0
    owner.reserve_ticket(receiver=actions)
    assert owner.status().active_clients == 1
    actions.close()
    assert owner.status().active_clients == 0


def test_raw_backend_and_transport_require_owned_ticket_before_any_effect(isolated_input_safety):
    from tests.test_input_hid_reopen_ack import Clock, CachedFeatureDevice, transport
    from screph_input.input_devices import hid_transport as hid
    device = FakeDevice()
    with pytest.raises(emergency.InputEmergencyStopped, match="owned input execution"):
        device.key_down("a")
    assert device.events == []
    assert isolated_input_safety.status().platform_status == "not_started"
    native = CachedFeatureDevice(Clock())
    link = transport(native)
    with pytest.raises(emergency.InputEmergencyStopped, match="owned input execution"):
        link.send_command(4, key=ord("a"))
    assert native.writes == []
    link.send_command(hid.COMMAND_RELEASE_ALL)
    assert len(native.writes) == 1


def test_native_write_waiter_retains_ticket_after_resume(isolated_input_safety):
    from tests.test_input_hid_reopen_ack import Clock, CachedFeatureDevice, transport
    owner = isolated_input_safety
    native = CachedFeatureDevice(Clock())
    link = transport(native)
    entered, errors = threading.Event(), []
    ticket = owner.capture_ticket()
    def command():
        try:
            with owner.command_scope(ticket):
                entered.set()
                link.send_command(4, key=ord("a"))
        except BaseException as exc:
            errors.append(exc)
    with link._io_lock:
        worker = threading.Thread(target=command)
        worker.start()
        assert entered.wait(1)
        owner.latch("waiting for native lock")
        released(owner)
        decision(owner)
    worker.join(1)
    assert not worker.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], emergency.InputEmergencyStopped)
    assert native.writes == []


def test_native_registration_loss_fails_closed_before_dispatch(isolated_input_safety, monkeypatch):
    owner = isolated_input_safety
    owner.capture_ticket()
    def lost():
        raise RuntimeError("keyboard registration moved to Capture HWND")
    monkeypatch.setattr(owner._platform, "assert_dispatch_ready", lost)
    device = FakeDevice()
    with pytest.raises(emergency.InputEmergencyStopped, match="native ownership"):
        InputActions(emulator=FakeWrapper(device)).press_key("a")
    assert device.events == []
    assert not owner.status().ready and owner.status().state == "latched"


def test_finite_raw_keyboard_inventory_and_foreign_owner_detection(monkeypatch):
    from screph_input.input_devices import emergency_windows as native
    class Function:
        def __call__(self, rows, count, size):
            count._obj.value = 2
            if rows is not None:
                rows[0] = native._Device(1, 2, 0x100, 111)
                rows[1] = native._Device(1, 6, native._KEYBOARD_FLAGS, 222)
                return 2
            return 0
    user = SimpleNamespace(GetRegisteredRawInputDevices=Function())
    assert native._keyboard_registrations(user) == ((222, native._KEYBOARD_FLAGS),)
    observer = native.WindowsEscapeObserver(lambda _reason: None, lambda: None)
    observer._hwnd = 333
    monkeypatch.setattr(native.ctypes, "WinDLL", lambda *_args, **_kwargs: user)
    with pytest.raises(RuntimeError, match="another HWND"):
        observer.assert_registration_owned()
    observer._hwnd = 222
    observer.assert_registration_owned()


@pytest.mark.parametrize("flags", [0x100, 0x2100])
def test_raw_keyboard_ownership_accepts_devnotify_readback_variants(monkeypatch, flags):
    from screph_input.input_devices import emergency_windows as native
    monkeypatch.setattr(native, "_keyboard_registrations", lambda _user: ((222, flags),))
    monkeypatch.setattr(native.ctypes, "WinDLL", lambda *_args, **_kwargs: object())
    observer = native.WindowsEscapeObserver(lambda _reason: None, lambda: None)
    observer._hwnd = 222
    observer.assert_registration_owned()
    observer._error = RuntimeError("callback failed")
    with pytest.raises(RuntimeError, match="unavailable"):
        observer.assert_registration_owned()


@pytest.mark.parametrize("registrations", [
    (), ((333, 0x100),), ((222, 0x100), (333, 0x100)),
    ((222, 0),), ((222, 0x2000),),  # No INPUTSINK.
    ((222, 0x130),),  # NOLEGACY.
    ((222, 0x300),),  # NOHOTKEYS.
    ((222, 0x1100),), ((222, 0x1000),),  # EXINPUTSINK.
])
def test_raw_keyboard_ownership_rejects_lost_foreign_or_changed_registration(monkeypatch, registrations):
    from screph_input.input_devices import emergency_windows as native
    current = [((222, 0x100),)]
    monkeypatch.setattr(native, "_keyboard_registrations", lambda _user: current[0])
    monkeypatch.setattr(native.ctypes, "WinDLL", lambda *_args, **_kwargs: object())
    observer = native.WindowsEscapeObserver(lambda _reason: None, lambda: None)
    observer._hwnd = 222
    observer.assert_registration_owned()
    current[0] = registrations
    with pytest.raises(RuntimeError, match="unavailable|another HWND"):
        observer.assert_registration_owned()


@pytest.mark.parametrize("hwnd", [0, -1])
def test_raw_keyboard_ownership_requires_positive_hwnd(monkeypatch, hwnd):
    from screph_input.input_devices import emergency_windows as native
    monkeypatch.setattr(native, "_keyboard_registrations", lambda _user: ((hwnd, 0x100),))
    assert not native._keyboard_registration_owned(object(), hwnd)


@pytest.fixture
def raw_keyboard_run_stub(monkeypatch):
    """Run the actual observer lifecycle with no native window or registration."""
    import sys
    from screph_input.input_devices import emergency_windows as native
    state = SimpleNamespace(registrations=(), calls=[], flags=0x100,
                            cleanup=None, fail_inventory=False, callback_error=False,
                            removed_devices=[])
    observer = native.WindowsEscapeObserver(lambda _reason: None, lambda: None)
    observer._pause_detector.remove_device = state.removed_devices.append

    def inventory(_user):
        if state.fail_inventory:
            raise RuntimeError("inventory unavailable")
        return state.registrations

    def register(device_pointer, count, size):
        device = device_pointer._obj
        state.calls.append((device.usagePage, device.usage, device.flags, device.hwnd))
        state.registrations = () if device.flags == 1 else ((device.hwnd, state.flags),)
        return True

    def pump():
        # Exercise the existing DEVNOTIFY consumer as well as cleanup.
        state.procedure(222, 0xFE, 2, 91)
        if state.cleanup is not None:
            state.registrations = state.cleanup
        state.fail_inventory = state.fail_cleanup_inventory
        if state.callback_error:
            observer._error = RuntimeError("Raw Input callback failed")

    def register_class(cls):
        state.procedure = cls.lpfnWndProc

    class Function:
        def __call__(self, *args):
            return register(*args)

    state.fail_cleanup_inventory = False
    user = SimpleNamespace(RegisterRawInputDevices=Function(), GetRawInputData=Function())
    monkeypatch.setattr(native, "_keyboard_registrations", inventory)
    monkeypatch.setattr(native.ctypes, "WinDLL", lambda *_args, **_kwargs: user)
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetModuleHandle=lambda _: 1))
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(WS_POPUP=0))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(
        WNDCLASS=SimpleNamespace, RegisterClass=register_class,
        CreateWindowEx=lambda *args: 222, PumpMessages=pump,
        DefWindowProc=lambda *args: 0, IsWindow=lambda _: True,
        DestroyWindow=lambda _: None, UnregisterClass=lambda *args: None))
    return observer, state


@pytest.mark.parametrize("flags", [0x100, 0x2100])
@pytest.mark.parametrize("callback_error", [False, True])
def test_raw_keyboard_run_cleans_owned_registration_despite_optional_flag_or_error(
        raw_keyboard_run_stub, flags, callback_error):
    observer, state = raw_keyboard_run_stub
    state.flags, state.callback_error = flags, callback_error
    observer._run()
    assert observer._ready.is_set()
    assert (observer._error is not None) == callback_error
    assert state.calls == [(1, 6, 0x2100, 222), (1, 6, 1, None)]
    assert state.removed_devices == [91]
    assert state.registrations == ()


@pytest.mark.parametrize("cleanup,unknown", [
    ((), False), (((333, 0x100),), False),
    (((222, 0x100), (333, 0x100)), False),
    (((222, 0x130),), False), (((222, 0x2100),), True),
])
def test_raw_keyboard_run_never_removes_foreign_changed_or_unknown_registration(
        raw_keyboard_run_stub, cleanup, unknown):
    observer, state = raw_keyboard_run_stub
    state.cleanup, state.fail_cleanup_inventory = cleanup, unknown
    observer._run()
    assert observer._error is None
    assert state.calls == [(1, 6, 0x2100, 222)]


def test_continue_revalidates_native_registration_without_waiting_for_timer(isolated_input_safety, monkeypatch):
    owner = isolated_input_safety
    owner.capture_ticket()
    owner.latch()
    released(owner)
    def lost():
        raise RuntimeError("Raw Input registration replaced")
    monkeypatch.setattr(owner._platform, "assert_dispatch_ready", lost)
    with pytest.raises(Exception, match="Continue is blocked"):
        decision(owner)
    assert not owner.status().ready and owner.status().state == "latched"
