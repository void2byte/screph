"""Pause/replan qualification with fake time and devices; zero live input."""
import pytest

from screph_input.input_devices import desktop, emergency, protocol
from screph_input.input_devices.pause import InputMotionInterrupted, InputPauseController, PauseChordDetector
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from tests.input_safety_test_support import SafetyClock, isolated_input_safety
from tests.test_automation_input_actions import input_owner


def test_quiet_window_restarts_on_any_activity_even_tick_wrap_and_held_button():
    clock = SafetyClock()
    pause = InputPauseController(clock=clock)
    pause.request('cursor_interference')
    pause.observe(0xffffffff)
    clock.advance(4.9)
    pause.observe(0xffffffff)
    assert pause.requested.is_set()
    pause.observe(2)  # OS ticks need not be ordered; do not subtract them.
    clock.advance(5)
    pause.observe(2, mouse_held=True)
    clock.advance(4.9)
    pause.observe(2)
    assert pause.requested.is_set()
    clock.advance(.11)
    pause.observe(2)
    assert not pause.requested.is_set()


def test_manual_pause_needs_second_chord_then_full_quiet_interval():
    clock = SafetyClock()
    pause = InputPauseController(clock=clock)
    pause.toggle_manual()
    pause.observe(1)
    clock.advance(100)
    pause.observe(1)
    assert pause.status()['phase'] == 'manual_pause'
    pause.toggle_manual()
    pause.observe(1)
    clock.advance(4.99)
    pause.observe(1)
    assert pause.requested.is_set()
    clock.advance(.02)
    pause.observe(1)
    assert not pause.requested.is_set()


def test_foreign_target_cannot_finish_quiet_interval():
    clock = SafetyClock()
    pause = InputPauseController(clock=clock)
    pause.set_resume_target(None, policy='manual_return')
    pause.request('cursor_interference')
    pause.observe(1, target_ready=False)
    clock.advance(10)
    pause.observe(1, target_ready=False)
    assert pause.status()['phase'] == 'waiting_target'
    clock.advance(4)
    pause.observe(1, target_ready=True)
    assert pause.requested.is_set()


def test_four_key_chord_requires_one_device_and_ignores_repeat():
    calls = []
    detector = PauseChordDetector(lambda: calls.append('pause'))
    for key in ('control_left', 'alt_right', 's'):
        detector.feed(key, True, device=1)
    detector.feed('t', True, device=2)
    assert not calls
    detector.feed('t', True, device=1)
    for _ in range(50):
        detector.feed('t', True, device=1)
    detector.feed('alt_right', False, device=1)
    detector.feed('alt_right', True, device=1)
    assert calls == ['pause']
    for key in ('s', 't'):
        detector.feed(key, False, device=1)
    for key in ('t', 's'):
        detector.feed(key, True, device=1)
    assert calls == ['pause', 'pause']
    detector.remove_device(1)
    detector.feed('t', True, device=1)
    assert len(calls) == 2


@pytest.fixture
def paused_owner(input_owner, monkeypatch):
    owner, device, _ = input_owner
    clock = SafetyClock()
    owner._safety.pause = InputPauseController(clock=clock)
    monkeypatch.setattr(desktop, 'input_activity', lambda: (1, False))
    monkeypatch.setattr(owner._safety, 'wait', lambda seconds, **_kw: clock.advance(seconds))
    return owner, device, clock


@pytest.mark.parametrize('drift', [(12, 0), (0, -12), (120, 130)])
def test_corridor_drift_pauses_then_replans_motion_and_clicks_once(paused_owner, monkeypatch, drift):
    owner, device, clock = paused_owner
    original = device.move_to
    starts, guards = [], []
    start = clock()
    def move(x, y):
        starts.append((clock(), device.cursor))
        if len(starts) == 1:
            device.cursor = (10 + drift[0], 20 + drift[1])
            device._require_recorded_corridor(device.cursor, (10, 20))
        original(x, y)
    monkeypatch.setattr(device, 'move_to', move)
    result = owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0,
                                before_dispatch=lambda: guards.append(clock()))
    assert result == (10, 20)
    assert len(starts) == 2 and starts[1][0] - start >= 5
    assert starts[1][1] == (10 + drift[0], 20 + drift[1])
    assert len(guards) == 3  # Initial, revalidated move, late button guard.
    assert sum(isinstance(e, tuple) and e[0] == protocol.FLAG_MOUSEPRESS for e in device.events) == 1
    assert not owner._cancel.is_set()


def test_resume_guard_veto_never_replans_or_clicks(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    calls = []
    def move(x, y):
        calls.append((x, y))
        device._require_recorded_corridor((130, 150), (10, 20))
    def guard():
        if calls:
            raise RuntimeError('target became stale during pause')
    monkeypatch.setattr(device, 'move_to', move)
    with pytest.raises(RuntimeError, match='target became stale'):
        owner.click_in_area((10, 20, 1, 1), before_dispatch=guard)
    assert calls == [(10, 20)]
    assert not any(isinstance(e, tuple) and e[0] == protocol.FLAG_MOUSEPRESS for e in device.events)


def test_cancel_during_pause_never_resumes(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    owner._safety.pause.request('cursor_interference')
    def wait(seconds, **_kw):
        clock.advance(seconds)
        owner._cancel.set()
    monkeypatch.setattr(owner._safety, 'wait', wait)
    with pytest.raises(InputCancelled):
        owner.move_to(10, 20)
    assert not any(isinstance(e, tuple) and e[0] == 'move' for e in device.events)


def test_emergency_overrides_temporary_pause_and_revokes_ticket(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    owner._safety.pause.request('cursor_interference')
    monkeypatch.setattr(owner._safety, 'wait', lambda *_a, **_kw: owner._safety.latch())
    with pytest.raises(emergency.InputEmergencyStopped):
        owner.move_to(10, 20)
    assert not owner._safety.pause.requested.is_set()
    assert owner._safety.status().state == 'latched'


@pytest.mark.parametrize('current', [(20, 20), (0, 20), (10, 30), (10, 10)])
def test_corridor_boundary_does_not_request_pause(paused_owner, current):
    owner, device, _ = paused_owner
    device._require_recorded_corridor(current, (10, 20))
    assert not owner._safety.pause.requested.is_set()


@pytest.mark.parametrize('current', [(-1033, 525), (-1024, 537)])
def test_outside_corridor_requests_common_pause_including_real_receipt(paused_owner, current):
    owner, device, _ = paused_owner
    with pytest.raises(InputMotionInterrupted, match='diverged.*paused'):
        device._require_recorded_corridor(current, (-1035, 537))
    assert owner._safety.pause.requested.is_set()
    assert owner._safety.pause.status()['reason'] == 'cursor_interference'


@pytest.mark.parametrize('cause', ['manual', 'corridor'])
def test_interrupted_drag_releases_button_and_never_replays(paused_owner, monkeypatch, cause):
    owner, device, clock = paused_owner
    def replay(_path):
        if cause == 'corridor':
            device._require_recorded_corridor((-1033, 525), (-1035, 537))
        else:
            owner._safety.pause.toggle_manual()
            device._check_motion_pause()
    monkeypatch.setattr(device, 'replay_drag_path', replay)
    with pytest.raises(InputMotionInterrupted):
        owner.drag_from_to((10, 20, 1, 1), (40, 60, 1, 1), pause_before=0)
    flags = [e[0] for e in device.events if isinstance(e, tuple)]
    assert flags.count(protocol.FLAG_MOUSEPRESS) == 1
    assert flags.count(protocol.FLAG_MOUSERELEASE) == 1
    assert not device._pressed_mouse_buttons
    assert not owner._cancel.is_set()
    assert owner._safety.pause.requested.is_set()


def test_unpaused_checkpoint_does_not_poll_windows(input_owner, monkeypatch):
    owner, device, _ = input_owner
    monkeypatch.setattr(desktop, 'input_activity', lambda: pytest.fail('Active path must not poll input'))
    for _ in range(1000):
        owner._pause_checkpoint()


def test_pause_status_preserves_emergency_admission_ticket(paused_owner):
    owner, device, clock = paused_owner
    ticket = owner._safety.capture_ticket(receiver=owner)
    owner._safety.toggle_pause()
    status = owner._safety.status()
    assert status.state == 'ready' and status.phase == 'manual_pause' and not status.armed
    owner._safety.check(ticket)
    assert status.reason == 'operator_hotkey'


def test_return_to_original_window_starts_fresh_five_seconds():
    clock = SafetyClock()
    pause = InputPauseController(clock=clock)
    pause.set_resume_target(None, policy='manual_return')
    pause.request('cursor_interference')
    pause.observe(1, target_ready=False)
    clock.advance(10)
    pause.observe(1, target_ready=True)
    clock.advance(4.99)
    pause.observe(1, target_ready=True)
    assert pause.requested.is_set()
    clock.advance(.02)
    pause.observe(1, target_ready=True)
    assert not pause.requested.is_set()


def test_pause_inside_late_guard_revalidates_without_duplicating_click(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    calls = []
    start = clock()
    def guard():
        calls.append(clock())
        if len(calls) == 3:  # Before the second click, after the first completed.
            owner._safety.toggle_pause()
    resumed = []
    def wait(seconds, **_kw):
        clock.advance(seconds)
        if len(calls) == 3 and not resumed:
            owner._safety.toggle_pause()
            resumed.append(clock())
    monkeypatch.setattr(owner._safety, 'wait', wait)
    owner.click_in_area((10, 20, 1, 1), clicks=2, before_dispatch=guard,
                       pause_before=0, pause_after=0)
    assert len(calls) == 4 and calls[-1] - resumed[0] >= 5
    assert clock() - start >= 5
    assert sum(isinstance(e, tuple) and e[0] == protocol.FLAG_MOUSEPRESS for e in device.events) == 2


def test_manual_pause_during_move_replans_only_after_operator_resume(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    original = device.move_to
    calls, resumed = [], []
    def move(x, y):
        calls.append(clock())
        if len(calls) == 1:
            owner._safety.toggle_pause()
            device._check_motion_pause()
        return original(x, y)
    def wait(seconds, **_kw):
        clock.advance(seconds)
        if calls and not resumed:
            owner._safety.toggle_pause()
            resumed.append(clock())
    monkeypatch.setattr(device, 'move_to', move)
    monkeypatch.setattr(owner._safety, 'wait', wait)
    owner.move_to(10, 20)
    assert len(calls) == 2 and calls[1] - resumed[0] >= 5
    assert device.cursor == (10, 20)


def test_failed_idle_observation_cannot_resume_or_dispatch(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    owner._safety.pause.request('cursor_interference')
    def unavailable():
        raise InputEmulationError('idle observation unavailable')
    monkeypatch.setattr(desktop, 'input_activity', unavailable)
    with pytest.raises(InputEmulationError, match='idle observation unavailable'):
        owner.move_to(10, 20)
    assert not any(isinstance(e, tuple) and e[0] == 'move' for e in device.events)


def test_idle_pointer_jitter_does_not_accumulate_but_displacement_does():
    pause = InputPauseController(clock=SafetyClock())
    pause.enable_cursor_takeover()
    pause.observe_cursor((-100, 50))
    for _ in range(100):
        for point in ((-98, 52), (-101, 49), (-100, 50)):
            pause.observe_cursor(point)
    assert not pause.requested.is_set()
    for x in (-99, -98, -97):
        pause.observe_cursor((x, 50))
    assert pause.requested.is_set()
    assert pause.status()['reason'] == 'user_takeover'
    assert pause.takeover_count == 1
    pause.observe_cursor((200, 300))
    assert pause.takeover_count == 1


def test_pointer_takeover_is_explicit_opt_in():
    pause = InputPauseController(clock=SafetyClock())
    pause.observe_cursor((0, 0))
    pause.observe_cursor((100, 100))
    assert not pause.requested.is_set()
    with pytest.raises(TypeError):
        pause.enable_cursor_takeover('yes')


def test_owned_motion_and_delayed_os_delivery_settle_before_idle_anchor():
    clock = SafetyClock()
    pause = InputPauseController(clock=clock)
    pause.enable_cursor_takeover()
    pause.observe_cursor((0, 0))
    with pause.cursor_motion():
        with pause.cursor_motion():
            pause.observe_cursor((100, 100))
        pause.observe_cursor((110, 100))
    pause.observe_cursor((110, 100))
    clock.advance(.1)
    pause.observe_cursor((120, 100))  # ACK has preceded late OS delivery.
    clock.advance(.03)
    pause.observe_cursor((120, 100))  # Not yet observed stable for 40 ms.
    assert not pause.requested.is_set()
    clock.advance(.02)
    pause.observe_cursor((120, 100))  # New idle anchor after delivery.
    pause.observe_cursor((122, 100))
    assert not pause.requested.is_set()
    pause.observe_cursor((123, 100))
    assert pause.requested.is_set()


def test_idle_cursor_changes_restart_quiet_even_without_os_activity_tick():
    clock = SafetyClock()
    pause = InputPauseController(clock=clock)
    pause.enable_cursor_takeover()
    pause.observe_cursor((0, 0))
    pause.observe_cursor((3, 0))
    pause.observe(1)
    clock.advance(4.9)
    pause.observe_cursor((6, 0))
    pause.observe(1)
    clock.advance(.2)
    pause.observe(1)
    assert pause.requested.is_set()
    clock.advance(4.81)
    pause.observe(1)
    assert not pause.requested.is_set()


@pytest.fixture
def takeover_owner(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    monkeypatch.setattr(desktop, 'cursor_position', lambda: device.cursor)
    monkeypatch.setattr(owner, '_start_control_monitor', lambda: None)
    owner._safety.enable_cursor_takeover()
    owner._sample_takeover()
    return owner, device, clock


def test_takeover_before_next_key_waits_without_poisoning_session(takeover_owner):
    owner, device, clock = takeover_owner
    start = clock()
    device.cursor = (3, 0)
    owner.press_key('a', delay=0)
    assert clock() - start >= 5
    assert owner._safety.pause.takeover_count == 1
    assert not owner._cancel.is_set()
    owner.press_key('b', delay=0)
    assert [e[1]['key'] for e in device.events
            if isinstance(e, tuple) and e[0] == protocol.FLAG_KEYPRESS] == [97, 98]


def test_takeover_in_late_guard_never_clicks_stale_position(takeover_owner):
    owner, device, clock = takeover_owner
    def guard():
        device.cursor = (4, 0)
    with pytest.raises(InputMotionInterrupted, match='reassess target'):
        owner.click_in_area((0, 0, 1, 1), move=False, before_dispatch=guard,
                            pause_before=0, pause_after=0)
    assert clock() >= 105
    assert not owner._cancel.is_set()
    assert not device._pressed_mouse_buttons
    assert not any(isinstance(e, tuple) and e[0] == protocol.FLAG_MOUSEPRESS for e in device.events)


@pytest.mark.parametrize('fault', ['none', 'new_target', 'after_first_press'])
def test_moving_click_repositions_only_before_first_press(takeover_owner, fault):
    owner, device, clock = takeover_owner
    guards = []
    point = (10, 20)
    start = clock()

    def guard():
        guards.append(device.cursor)
        trigger = 3 if fault == 'after_first_press' else 2
        if len(guards) == trigger:
            # Let owned movement settle, then deliver a real idle takeover sample.
            owner._sample_takeover()
            clock.advance(.2)
            owner._sample_takeover()
            device.cursor = (20, 30)
            owner._sample_takeover()
        if fault == 'new_target' and len(guards) == 5:
            raise ValueError('target changed during revalidation')

    def click():
        return owner.click_in_area((*point, 1, 1), pause_before=0, pause_after=0,
                                   clicks=2 if fault == 'after_first_press' else 1,
                                   before_dispatch=guard)

    if fault == 'none':
        assert click() == point
        assert guards == [(0, 0), point, (20, 30), (20, 30), point]
    elif fault == 'new_target':
        with pytest.raises(ValueError, match='target changed'):
            click()
        assert len(guards) == 5
    else:
        with pytest.raises(InputMotionInterrupted, match='reassess target'):
            click()
        assert len(guards) == 4 and device.cursor == (20, 30)

    assert clock() - start >= 5 and owner._safety.pause.takeover_count == 1
    flags = [e[0] for e in device.events if isinstance(e, tuple)]
    expected = 0 if fault == 'new_target' else 1
    assert flags.count(protocol.FLAG_MOUSEPRESS) == flags.count(protocol.FLAG_MOUSERELEASE) == expected


def test_idle_monitor_detects_user_while_script_waits(input_owner, monkeypatch):
    import threading
    owner, device, _ = input_owner
    sampled = threading.Event()
    def cursor():
        sampled.set()
        return device.cursor
    monkeypatch.setattr(desktop, 'cursor_position', cursor)
    monkeypatch.setattr(desktop, 'input_activity', lambda: (1, False))
    owner._safety.enable_cursor_takeover()
    owner.press_key('a', delay=0)
    assert sampled.wait(1)
    device.cursor = (4, 0)
    assert owner._safety.pause.requested.wait(1)
    assert owner._safety.status().reason == 'user_takeover'
    assert not owner._cancel.is_set()
    assert not device._pressed_keys


def test_stop_remains_latched_despite_takeover_samples(takeover_owner):
    owner, device, clock = takeover_owner
    owner._safety.latch('operator_stop')
    device.cursor = (10, 0)
    for _ in range(10):
        clock.advance(10)
        owner._sample_takeover()
    assert owner._safety.status().state == 'latched'
    assert not owner._safety.pause.requested.is_set()


def test_public_takeover_configuration_opens_no_device(input_owner, monkeypatch):
    from screph_input.actuation import LiveGuiActuator
    owner, device, _ = input_owner
    monkeypatch.setattr(desktop, 'cursor_position', lambda: device.cursor)
    actuator = LiveGuiActuator()
    actuator._api = owner
    actuator.enable_cursor_takeover()
    assert owner._safety.pause.cursor_takeover_enabled
    assert device.events == []
    actuator.enable_cursor_takeover(False)
    assert not owner._safety.pause.cursor_takeover_enabled
    assert device.events == []


def test_nonlive_takeover_configuration_neither_observes_nor_records(monkeypatch):
    from screph_input.actuation import DisabledGuiActuator, RecordingGuiActuator
    monkeypatch.setattr(desktop, 'cursor_position', lambda: pytest.fail('No desktop read in nonlive mode'))
    record = RecordingGuiActuator()
    for actuator in (DisabledGuiActuator(), record):
        actuator.enable_cursor_takeover()
        actuator.enable_cursor_takeover(False)
        with pytest.raises(TypeError):
            actuator.enable_cursor_takeover(1)
    assert not record.records


def test_shared_pause_target_is_not_replaced_while_user_controls_other_window():
    pause = InputPauseController(clock=SafetyClock())
    pause.set_resume_target((1, 2, 3))
    pause.request('user_takeover')
    pause.set_resume_target((4, 5, 6))
    assert pause.resume_target == (1, 2, 3)


def test_takeover_already_pending_before_stationary_click_does_not_poison(takeover_owner):
    owner, device, clock = takeover_owner
    device.cursor = (4, 0)
    owner._sample_takeover()
    with pytest.raises(InputMotionInterrupted, match='reassess target'):
        owner.click_in_area((0, 0, 1, 1), move=False, pause_before=0, pause_after=0)
    assert not owner._cancel.is_set()
    assert device.events == ['open']  # Preparation is not a dispatched effect.


def test_takeover_during_held_key_finishes_release_without_replay(takeover_owner):
    owner, device, clock = takeover_owner
    def on_send(flag, _values):
        if flag == protocol.FLAG_KEYPRESS:
            device.cursor = (4, 0)
            owner._sample_takeover()
    device.on_send = on_send
    owner.press_key('a', delay=0)
    assert owner._safety.pause.requested.is_set()
    assert not device._pressed_keys
    assert not owner._cancel.is_set()
    device.on_send = None
    owner.press_key('b', delay=0)
    flags = [e[0] for e in device.events if isinstance(e, tuple)]
    assert flags.count(protocol.FLAG_KEYPRESS) == 2
    assert flags.count(protocol.FLAG_KEYRELEASE) == 2


def test_takeover_before_first_action_during_script_wait_resumes_safely(paused_owner, monkeypatch):
    owner, device, clock = paused_owner
    monkeypatch.setattr(desktop, 'cursor_position', lambda: device.cursor)
    owner.enable_cursor_takeover()
    assert owner._safety.pause.resume_target == (101, 202, 303)
    device.cursor = (4, 0)
    assert owner._safety.pause.requested.wait(1)
    assert device.events == []
    assert owner._safety.status().reason == 'user_takeover'
    start = clock()
    owner.press_key('a', delay=0)
    assert clock() - start >= 5
    assert not owner._cancel.is_set()
    assert not owner._safety.pause.requested.is_set()


def test_repeated_opt_in_keeps_idle_anchor():
    pause = InputPauseController(clock=SafetyClock())
    pause.enable_cursor_takeover()
    pause.observe_cursor((0, 0))
    pause.enable_cursor_takeover()
    pause.observe_cursor((4, 0))
    assert pause.requested.is_set()


def test_focus_loss_without_pointer_motion_uses_shared_quiet_gate(takeover_owner, monkeypatch):
    owner, device, clock = takeover_owner
    target = (101, 202, 303)
    foreground = [target]
    activity = [1]
    monkeypatch.setattr(desktop, 'foreground_identity', lambda: foreground[0])
    monkeypatch.setattr(desktop, 'input_activity', lambda: (activity[0], False))
    pause = owner._safety.pause
    pause.enable_cursor_takeover(pause_on_focus_loss=True)
    pause.set_resume_target(target, policy='manual_return')
    owner._safety.changed.clear()
    foreground[0] = (404, 505, 606)
    owner._sample_takeover()
    assert pause.status()['reason'] == 'focus_lost'
    assert pause.takeover_count == 0 and owner._safety.changed.is_set()
    owner._observe_pause()
    clock.advance(30)
    owner._sample_takeover()
    owner._observe_pause()
    assert pause.requested.is_set() and pause.status()['phase'] == 'waiting_target'
    foreground[0] = target
    owner._observe_pause()
    clock.advance(4)
    activity[0] = 2
    owner._observe_pause()
    clock.advance(4.99)
    owner._observe_pause()
    assert pause.requested.is_set()
    clock.advance(.01)
    owner._observe_pause()
    assert not pause.requested.is_set()
    assert device.events == [] and not owner._cancel.is_set()


def test_activation_click_can_change_foreground_without_requesting_focus_pause(takeover_owner,monkeypatch):
    owner,device,clock=takeover_owner
    foreground=[(101,202,303)]
    monkeypatch.setattr(desktop,'foreground_identity',lambda:foreground[0])
    owner.enable_cursor_takeover()
    release=device.mouse_up
    def activate(button):
        release(button)
        foreground[0]=(404,505,606)
    monkeypatch.setattr(device,'mouse_up',activate)
    owner.click_in_area((0,0,1,1),move=False,pause_before=0,pause_after=.1)
    assert not owner._safety.pause.requested.is_set()
    assert not owner._cancel.is_set()


def test_public_wait_for_resume_waits_without_opening_or_sending(takeover_owner):
    from screph_input.actuation import LiveGuiActuator
    owner, device, clock = takeover_owner
    owner._safety.pause.set_resume_target((101, 202, 303))
    device.cursor = (4, 0)
    start = clock()
    actuator = LiveGuiActuator()
    actuator._api = owner
    actuator.wait_for_resume()
    assert clock() - start >= 5
    assert not owner._safety.pause.requested.is_set()
    assert not owner._cancel.is_set() and device.events == []


@pytest.mark.parametrize('source', ['cancel', 'emergency'])
def test_public_wait_for_resume_preserves_stop(paused_owner, monkeypatch, source):
    from automation_runtime import GuiAutomationCancelled
    from screph_input.actuation import LiveGuiActuator
    owner, device, clock = paused_owner
    owner._safety.pause.request('focus_lost')
    def stop(*_args, **_kwargs):
        if source == 'cancel':
            owner._cancel.set()
        else:
            owner._safety.latch('operator_stop')
    monkeypatch.setattr(owner._safety, 'wait', stop)
    actuator = LiveGuiActuator()
    actuator._api = owner
    expected = GuiAutomationCancelled if source == 'cancel' else emergency.InputEmergencyStopped
    with pytest.raises(expected):
        actuator.wait_for_resume()
    assert device.events == []


def test_nonlive_wait_for_resume_does_not_observe_or_record(monkeypatch):
    from screph_input.actuation import (
        DisabledGuiActuator, RecordingGuiActuator, GuiActuationDisabled,
    )
    monkeypatch.setattr(desktop, 'cursor_position', lambda: pytest.fail('No native observation'))
    record = RecordingGuiActuator()
    record.wait_for_resume()
    assert not record.records
    with pytest.raises(GuiActuationDisabled, match='wait_for_resume'):
        DisabledGuiActuator().wait_for_resume()
