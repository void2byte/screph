"""Admission is measured from a native visible receipt, never request time."""
import threading
import time
import pytest
from tests.input_safety_test_support import SafetyClock
from tests.test_input_emergency_stop import FakeDevice, FakeWrapper, decision, released
from screph_input.input_devices import emergency
from screph_input.input_devices.actions import InputActions


class ManualPresentation:
    def __init__(self, owner):
        self.owner, self.requests = owner, []
    def start(self):
        self.request_warning(self.owner.status().generation)
    def request_warning(self, generation):
        self.requests.append(generation)
    def assert_dispatch_ready(self):
        pass


@pytest.fixture
def admission(monkeypatch):
    from screph_input import input_warning
    monkeypatch.setattr(input_warning, "_defaults", input_warning.InputWarning())
    monkeypatch.setattr(input_warning, "_virtual_desktop", lambda: False)
    clock = SafetyClock()
    owner = emergency.InputSafetyCoordinator(platform_factory=ManualPresentation, _clock=clock)
    monkeypatch.setattr(emergency, "_GLOBAL", owner)
    yield owner, clock
    owner.latch("test cleanup")
    owner.service_latch()
    if owner._worker is not None:
        owner._worker.join(1)


def run(action):
    done, errors = threading.Event(), []
    def invoke():
        try:
            action()
        except Exception as exc:
            errors.append(exc)
        finally:
            done.set()
    worker = threading.Thread(target=invoke)
    worker.start()
    return worker, done, errors


def await_preparing(owner):
    deadline = time.monotonic() + 1
    while owner.status().phase != "preparing" or not owner.status().ready:
        assert time.monotonic() < deadline
        time.sleep(.005)


def test_process_defaults_and_one_action_do_not_leak_between_calls(admission, monkeypatch):
    from screph_input import configure_input_warning, input_controller
    from screph_input.actuation import LiveGuiActuator, gui_actuator_scope
    from screph_input import input_warning
    owner, clock = admission
    monkeypatch.setattr(input_warning, "_virtual_desktop", lambda: True)
    configure_input_warning(input_warning_timer=False, input_warning_ms=1500)
    device = FakeDevice()
    actuator = LiveGuiActuator()
    actuator._api = InputActions(emulator=FakeWrapper(device))

    def issue(**options):
        with gui_actuator_scope(actuator):
            input_controller.press_key("a", delay=0, **options)

    def verify(expected, **options):
        sent = len(device.events)
        worker, done, errors = run(lambda: issue(**options))
        try:
            await_preparing(owner)
            status = owner.status()
            assert status.remaining_ms == expected and not status.armed and len(device.events) == sent
            owner.publish_warning_visible(status.generation)
            if expected:
                clock.advance((expected - 1) / 1000)
                assert not done.wait(.04) and len(device.events) == sent
                clock.advance(.0011)
            assert done.wait(1) and not errors and owner.status().armed and len(device.events) == sent + 2
        finally:
            worker.join(1)
    try:
        verify(0)
        verify(1500, input_warning_timer=True)
        verify(0)
        configure_input_warning(input_warning_timer=True)
        verify(1500)
        verify(125, input_warning_ms=125)
        verify(1500)
        verify(0, input_warning_timer=False)
        verify(1500)
        configure_input_warning()
        verify(0)
    finally:
        actuator.close()


def test_warning_defaults_are_independent_and_strict(admission, monkeypatch):
    import automation_runtime
    from screph_input import InputWarning, configure_input_warning, input_warning
    assert automation_runtime.configure_input_warning is configure_input_warning
    monkeypatch.setattr(input_warning, "_virtual_desktop", lambda: False)
    assert InputWarning().effective_ms() == 4000
    assert InputWarning(False, 1500).effective_ms() == 0
    configure_input_warning(input_warning_ms=71)
    assert InputWarning().effective_ms() == 71
    assert InputWarning(True, 55).effective_ms() == 55
    assert InputWarning(False).effective_ms() == 0
    for invalid in (False, 0, -1, 1.2, "50", 60_001):
        with pytest.raises(ValueError):
            configure_input_warning(input_warning_ms=invalid)
    for invalid in ("off", 0, 1):
        with pytest.raises(TypeError):
            configure_input_warning(input_warning_timer=invalid)
    assert InputWarning().effective_ms() == 71
    configure_input_warning(input_warning_ms=None)
    assert InputWarning().effective_ms() == 4000


def test_new_timer_cannot_shorten_another_wait_or_steal_an_active_generation(admission):
    from screph_input import InputWarning
    owner, clock = admission
    actions = InputActions(emulator=FakeWrapper(FakeDevice()), input_warning_ms=500)
    worker, done, errors = run(lambda: actions.press_key("a", delay=0))
    try:
        await_preparing(owner)
        ticket = owner.status().generation
        with pytest.raises(emergency.InputEmulationError, match="cannot change"):
            actions.press_key("b", delay=0, input_warning_timer=False)
        assert not done.is_set() and ticket == owner.status().generation
        owner.publish_warning_visible(ticket)
        clock.advance(.5)
        assert done.wait(1) and not errors
        other = InputActions(emulator=FakeWrapper(FakeDevice()))
        owner.reserve_ticket(receiver=other, warning=InputWarning(True, 500))
        with pytest.raises(emergency.InputEmulationError, match="cannot change"):
            actions.press_key("c", delay=0, input_warning_ms=5)
        assert ticket == owner.status().generation
        other.close()
    finally:
        actions.close()
        worker.join(1)


def test_active_window_arms_before_first_frame_without_input_and_keeps_generation(admission):
    from screph_input.actuation import LiveGuiActuator
    owner, clock = admission
    device = FakeDevice()
    actuator = LiveGuiActuator({"allow_live_actuation": True})
    actuator._api = InputActions(emulator=FakeWrapper(device))
    worker, done, errors = run(lambda: actuator.prepare_admission(deadline=time.monotonic() + 5))
    try:
        await_preparing(owner)
        generation = owner.status().generation
        owner.publish_warning_visible(generation)
        clock.advance(3.999)
        assert not done.wait(.04) and not device.events
        clock.advance(.001)
        assert done.wait(1) and not errors and owner.status().armed and not device.events
        actuator.press_key("a", delay=0)
        assert device.events == [(4, ord("a")), (5, ord("a"))]
        assert owner.status().generation == generation
        owner.latch("test stop")
        with pytest.raises(emergency.InputEmergencyStopped):
            actuator.press_key("a", delay=0)
        assert len(device.events) == 2
    finally:
        actuator.close()
        worker.join(1)


def test_opening_deadline_cannot_skip_warning_or_send_input(admission):
    from screph_input.input_devices.errors import InputCancelled
    owner, clock = admission
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    try:
        with pytest.raises(InputCancelled):
            actions.prepare_admission(deadline=time.monotonic() - 1)
        assert not device.events and not owner.status().armed
    finally:
        actions.close()


def test_first_effect_waits_four_seconds_after_actual_show_receipt_and_repeated_commands_do_not(admission):
    owner, clock = admission
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    worker, done, errors = run(lambda: actions.press_key("a", delay=0))
    await_preparing(owner)
    # Preparation time is not counted as visible warning time.
    clock.advance(20)
    assert not done.wait(.04) and device.events == []
    generation = owner.status().generation
    owner.publish_warning_visible(generation)
    shown = clock.value
    assert owner.status().remaining_ms == 4000 and not owner.status().armed
    clock.advance(3.999)
    assert not done.wait(.04) and device.events == []
    assert owner.status().phase == "warning" and owner.status().remaining_ms >= 1
    clock.value = shown + 4.0
    assert done.wait(1)
    worker.join(1)
    assert not errors and device.events == [(4, ord("a")), (5, ord("a"))]
    assert owner.status().armed and owner.status().phase == "armed"
    requests = list(owner._platform.requests)
    actions.press_key("b", delay=0)
    assert owner._platform.requests == requests


@pytest.mark.parametrize("pause_reason", ["manual", "user_takeover"])
def test_first_action_with_preexisting_pause_completes_warning_then_quiet_gate(admission, monkeypatch, pause_reason):
    from screph_input.input_devices import desktop
    from screph_input.input_devices.pause import InputPauseController
    owner, clock = admission
    owner.pause = InputPauseController(clock=clock)
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    # A first action has no background monitor or previously admitted target.
    # Both gates must progress on their existing owners without either one
    # needing the other gate to finish first.
    monkeypatch.setattr(actions, "_start_control_monitor", lambda: None)
    monkeypatch.setattr(desktop, "foreground_identity", lambda: (101, 202, 303))
    observations, resumed = [], []
    def activity():
        observations.append(clock())
        return 1, False
    monkeypatch.setattr(desktop, "input_activity", activity)
    def wait(seconds, **_kwargs):
        if owner.pause.requested.is_set():
            assert device.events == []
        clock.advance(seconds)
        if pause_reason == "manual" and not resumed and clock() - observations[0] >= 10:
            owner.toggle_pause()  # Explicit operator resume, then five quiet seconds.
            resumed.append(clock())
    monkeypatch.setattr(owner, "wait", wait)
    if pause_reason == "manual":
        owner.pause.toggle_manual()
    else:
        owner.pause.request(pause_reason)
    worker, done, errors = run(lambda: actions.press_key("a", delay=0))
    try:
        await_preparing(owner)
        assert not actions._active and not actions._prepared
        assert owner.pause.requested.is_set()
        owner.publish_warning_visible(owner.status().generation)
        clock.advance(3.999)
        assert not done.wait(.04) and device.events == [] and not observations
        clock.advance(.001)
        assert done.wait(1)
        assert not errors
        assert observations and clock() - (resumed[0] if resumed else observations[0]) >= 5
        assert device.events == [(4, ord("a")), (5, ord("a"))]
        assert owner.status().armed and not owner.pause.requested.is_set()
    finally:
        actions.close()
        worker.join(1)


def test_transport_cannot_bypass_warning_even_with_an_owned_ticket(admission):
    from tests.test_input_hid_reopen_ack import Clock, CachedFeatureDevice, transport
    owner, clock = admission
    ticket = owner.reserve_ticket()
    owner.ensure_ready()
    native = CachedFeatureDevice(Clock())
    link = transport(native)
    with owner.command_scope(ticket):
        with pytest.raises(emergency.InputEmergencyStopped, match="visibility"):
            link.send_command(4, key=ord("a"))
    assert native.writes == []


def test_three_escape_presses_cancel_admission_without_device_preparation(admission):
    owner, clock = admission
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    worker, done, errors = run(lambda: actions.press_key("a", delay=0))
    await_preparing(owner)
    owner.publish_warning_visible(owner.status().generation)
    detector = emergency.EscapePressDetector(owner.latch, now=clock)
    for _ in range(3):
        detector.feed("escape", True)
        detector.feed("escape", False)
        clock.advance(.1)
    assert done.wait(.25)
    worker.join(1)
    assert isinstance(errors[0], emergency.InputEmergencyStopped)
    assert device.events == [] and not actions._prepared


def test_continue_and_last_client_close_each_require_new_visible_warning(admission):
    owner, clock = admission
    actions = InputActions(emulator=FakeWrapper(FakeDevice()))
    ticket = owner.reserve_ticket(receiver=actions)
    owner.ensure_ready()
    owner.publish_warning_visible(ticket.generation)
    clock.advance(4)
    assert owner.status().armed
    owner.latch()
    released(owner)
    decision(owner)
    assert owner.status().phase == "preparing" and not owner.status().armed
    with pytest.raises(emergency.InputEmergencyStopped):
        owner.check(ticket)
    resumed = owner.reserve_ticket(receiver=actions)
    owner.publish_warning_visible(resumed.generation)
    clock.advance(2)
    assert not owner.status().armed
    clock.advance(2)
    assert owner.status().armed
    actions.close()
    assert owner.status().phase == "idle" and owner.status().active_clients == 0
    next_actions = InputActions(emulator=FakeWrapper(FakeDevice()))
    next_ticket = owner.reserve_ticket(receiver=next_actions)
    assert next_ticket.generation != resumed.generation
    assert owner.status().phase == "preparing" and owner.status().remaining_ms == 4000
    owner.publish_warning_visible(resumed.generation)  # Late old HWND notification.
    assert owner.status().phase == "preparing"


def test_client_close_cancels_countdown_without_replay(admission):
    owner, clock = admission
    device = FakeDevice()
    actions = InputActions(emulator=FakeWrapper(device))
    worker, done, errors = run(lambda: actions.press_key("a", delay=0))
    await_preparing(owner)
    owner.publish_warning_visible(owner.status().generation)
    actions.close()
    assert done.wait(.25)
    worker.join(1)
    assert errors and device.events == [] and owner.status().phase == "idle"


def test_cursor_read_and_typing_factor_do_not_start_presentation_or_admission(admission):
    owner, _clock = admission
    class Observed(FakeDevice):
        def get_cursor_position(self):
            return 123, 456
    actions = InputActions(emulator=FakeWrapper(Observed()))
    assert actions.get_cursor_position() == (123, 456)
    actions.set_global_typing_speed_factor(1.5)
    assert owner.status().platform_status == "not_started"
    assert owner.status().phase == "idle" and owner.status().active_clients == 0


def test_warning_notification_failure_latches_without_a_later_dispatch(admission, monkeypatch):
    owner, clock = admission
    receiver = FakeDevice()
    ticket = owner.reserve_ticket(receiver=receiver)
    owner.ensure_ready()
    owner.publish_warning_visible(ticket.generation)
    clock.advance(4)
    owner.stop_receiving(receiver)
    def failed(_generation):
        raise RuntimeError("native warning queue is unavailable")
    monkeypatch.setattr(owner._platform, "request_warning", failed)
    with pytest.raises(emergency.InputEmergencyStopped, match="could not be scheduled"):
        owner.reserve_ticket(receiver=receiver)
    assert owner.status().state == "latched" and not owner.status().ready
