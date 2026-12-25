"""Late pointer guards run through fake backends only; no native input/UI."""
import json

import pytest

from screph_input import actuation
from screph_input import input_controller
from screph_input.input_devices import protocol
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import input_owner, fast_typing


def invoke(api, operation, guard):
    if operation == 'move':
        return api.move_to_area((10, 20, 1, 1), pause_after=0, before_dispatch=guard)
    if operation == 'scroll':
        return api.scroll(2, x=10, y=20, pause_after=0, before_dispatch=guard)
    return api.drag_from_to((10, 20, 1, 1), (40, 60, 1, 1), duration=0,
                            pause_before=0, pause_after=0, before_dispatch=guard)


def effects(device, flag):
    return [event for event in device.events if isinstance(event, tuple) and event[0] == flag]


def test_public_cursor_read_inside_click_guard_reuses_owned_device(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    live = actuation.LiveGuiActuator({'allow_live_actuation': True})
    live._api = owner
    checks = []
    original_action = owner.input_emulator.action
    resolutions = []

    def resolve(cancel):
        resolutions.append(cancel)
        return original_action(cancel)

    monkeypatch.setattr(owner.input_emulator, 'action', resolve)
    live.click_area((10, 20, 1, 1), pause_before=0, pause_after=0,
                    before_dispatch=lambda: checks.append(live.get_cursor_position()))
    assert checks == [(0, 0), (10, 20)]
    assert len(resolutions) == 1 and device.events.count('open') == 1
    assert len(effects(device, protocol.FLAG_MOUSEPRESS)) == 1
    assert len(effects(device, protocol.FLAG_MOUSERELEASE)) == 1
    assert owner._owned_device is None


def test_cancel_during_guard_cursor_read_blocks_mouse_down(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)

    def read_and_cancel():
        owner._cancel.set()
        return device.cursor

    monkeypatch.setattr(device, 'get_cursor_position', read_and_cancel)
    with pytest.raises(InputCancelled):
        owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0,
                            before_dispatch=owner.get_cursor_position)
    assert not effects(device, protocol.FLAG_MOUSEPRESS)
    assert not any(isinstance(event, tuple) and event[0] == 'move' for event in device.events)
    assert owner._owned_device is None


def test_guard_cursor_observation_does_not_admit_nested_movement(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)

    def guard():
        assert owner.get_cursor_position() == (0, 0)
        owner.move_to(30, 40)

    with pytest.raises(InputEmulationError, match='cannot be nested'):
        owner.click_in_area((10, 20, 1, 1), pause_before=0, pause_after=0,
                            before_dispatch=guard)
    assert not effects(device, protocol.FLAG_MOUSEPRESS)
    assert not any(isinstance(event, tuple) and event[0] == 'move' for event in device.events)


@pytest.mark.parametrize('operation', ['move', 'scroll', 'drag'])
def test_bad_callback_is_rejected_before_preparation_or_live_api_creation(input_owner, monkeypatch, operation):
    owner, device, _ = input_owner
    live = actuation.LiveGuiActuator({'allow_live_actuation': True})
    monkeypatch.setattr(live, '_input_api', lambda: pytest.fail('Invalid callback resolved a backend'))
    for api in (owner, live, actuation.RecordingGuiActuator(), actuation.DisabledGuiActuator()):
        with pytest.raises(TypeError, match='before_dispatch'):
            invoke(api, operation, False)
    assert device.events == []


@pytest.mark.parametrize('operation', ['move', 'scroll', 'drag'])
def test_guard_after_preparation_can_veto_all_movement_wheel_and_down(input_owner, monkeypatch, operation):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)

    def guard():
        assert device.opened and device.events == ['open']
        raise RuntimeError('target stale after preparation')

    with pytest.raises(RuntimeError, match='target stale'):
        invoke(owner, operation, guard)
    assert device.events == ['open', 'close']


@pytest.mark.parametrize('operation', ['scroll', 'drag'])
@pytest.mark.parametrize('failure', ['callback', 'cursor_drift', 'cancel'])
def test_post_approach_guard_blocks_wheel_or_down(input_owner, monkeypatch, operation, failure):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    checks = []

    def guard():
        checks.append(device.cursor)
        if len(checks) == 2:
            if failure == 'callback':
                raise RuntimeError('late target expired')
            if failure == 'cancel':
                owner._cancel.set()
            else:
                device.cursor = (80, 90)

    expected = RuntimeError if failure == 'callback' else InputCancelled if failure == 'cancel' else InputEmulationError
    with pytest.raises(expected):
        invoke(owner, operation, guard)
    assert checks == [(0, 0), (10, 20)]
    assert not effects(device, protocol.FLAG_SCROLL)
    assert not effects(device, protocol.FLAG_MOUSEPRESS)
    assert [e for e in device.events if isinstance(e, tuple) and e[0] == 'move'] == [('move', 10, 20)]


def test_each_wheel_has_fresh_guard_and_cursor_check_without_reposition(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    checks = []

    def guard():
        checks.append(len(effects(device, protocol.FLAG_SCROLL)))
        if len(checks) == 3:
            device.cursor = (80, 90)

    with pytest.raises(InputEmulationError, match='before scroll'):
        invoke(owner, 'scroll', guard)
    assert checks == [0, 0, 1]
    assert len(effects(device, protocol.FLAG_SCROLL)) == 1


def test_scroll_without_target_guards_each_wheel_without_moving(input_owner, monkeypatch):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    checks = []
    owner.scroll(2, pause_after=0, before_dispatch=lambda: checks.append(device.cursor))
    assert len(checks) == len(effects(device, protocol.FLAG_SCROLL)) == 2
    assert not any(isinstance(e, tuple) and e[0] == 'move' for e in device.events)


@pytest.mark.parametrize('failure', ['movement', 'cancel'])
def test_drag_releases_button_on_failure_without_cv_inside_held_path(input_owner, monkeypatch, failure):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    checks = []

    def guard():
        assert not device._pressed_mouse_buttons
        checks.append(device.cursor)

    def replay_or_fail(_path):
        assert device._pressed_mouse_buttons
        if failure == 'movement':
            raise RuntimeError('drag movement failed')
        owner._cancel.set()
        owner._check()

    monkeypatch.setattr(device, 'replay_drag_path', replay_or_fail)
    with pytest.raises(RuntimeError if failure == 'movement' else InputCancelled):
        invoke(owner, 'drag', guard)
    assert len(checks) == 2
    assert len(effects(device, protocol.FLAG_MOUSEPRESS)) == 1
    assert len(effects(device, protocol.FLAG_MOUSERELEASE)) == 1
    assert not device._pressed_mouse_buttons


@pytest.mark.parametrize('operation', ['move', 'scroll', 'drag'])
def test_common_controller_and_live_actuator_forward_guard_to_owned_actions(input_owner, monkeypatch, operation):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    live = actuation.LiveGuiActuator({'allow_live_actuation': True})
    live._api = owner
    checks = []
    with actuation.gui_actuator_scope(live):
        result = invoke(input_controller, operation, lambda: checks.append(device.cursor))
    assert len(checks) == {'move': 1, 'scroll': 3, 'drag': 2}[operation]
    if operation == 'move':
        assert result == (10, 20)
    if operation == 'drag':
        assert result == ((10, 20), (40, 60))
        assert not device._pressed_mouse_buttons


@pytest.mark.parametrize('operation', ['move', 'scroll', 'drag'])
def test_recording_runs_guard_once_and_excludes_callable_from_payload(operation):
    recording = actuation.RecordingGuiActuator()
    checks = []
    with actuation.gui_actuator_scope(recording):
        invoke(input_controller, operation, lambda: checks.append('guard'))
    assert checks == ['guard']
    assert len(recording.records) == 1
    assert 'before_dispatch' not in recording.records[0].payload
    json.dumps(recording.records[0].payload)

    def reject():
        raise RuntimeError('recording target stale')

    with pytest.raises(RuntimeError, match='target stale'):
        invoke(recording, operation, reject)
    assert len(recording.records) == 1
