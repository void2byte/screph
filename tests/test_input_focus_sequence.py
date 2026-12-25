from types import SimpleNamespace
from unittest.mock import create_autospec

import pytest
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import input_owner

from screph_input.input_devices import focus_sequence as focus
from screph_input.input_devices.pause import InputPauseController
from automation_runtime import InputTargetChanged


def admitted(monkeypatch, callback, *, pressed=None):
    log = []
    now = [100.]
    target = ('target',)
    pause = InputPauseController()
    pause.enable_cursor_takeover(True, pause_on_focus_loss=True)
    pause.set_resume_target(target)
    pause.set_focus_sequence(callback)
    pause.request('focus_lost')
    pause.observe(5, target_ready=False)
    monkeypatch.setattr(focus.time, 'monotonic', lambda: now[0])
    monkeypatch.setattr(focus.desktop, 'foreground_identity', lambda: ('other',))
    monkeypatch.setattr(focus.desktop, 'input_activity', lambda: (5, False))
    monkeypatch.setattr(focus.desktop, 'focus_controls_held', lambda: bool(pressed))
    owner = SimpleNamespace(_safety=SimpleNamespace(pause=pause, wait=lambda *_a, **_kw: None),
                            _cancel=None, _prepared=True, _check=lambda: None,
                            _require_cursor_at=lambda *a: None)
    device = SimpleNamespace(_pressed_keys=(), _pressed_mouse_buttons=(), validate_target=lambda *p: None,
                             move_to=lambda *p: log.append(('move', p)),
                             mouse_down=lambda b: log.append(('down', b)),
                             mouse_up=lambda b: log.append(('up', b)))
    focus.restore_focus_sequence(owner, device)
    assert log == []
    now[0] += 5.1
    return owner, device, log


def test_hover_observe_and_one_stationary_click_on_the_same_device(monkeypatch):
    def callback(move, click, guard):
        guard()
        move((-10, 4), guard)
        move((-60, 75), guard)
        click((-60, 75), guard)
        with pytest.raises(RuntimeError, match='one focus click'):
            click((-60, 75), guard)
    owner, device, log = admitted(monkeypatch, callback)
    focus.restore_focus_sequence(owner, device)
    assert log == [('move', (-10, 4)), ('move', (-60, 75)), ('down', 'left'), ('up', 'left')]
    assert owner._safety.pause.focus_loss_enabled and owner._safety.pause.requested.is_set()


def test_held_operator_key_refuses_motion_and_click(monkeypatch):
    owner, device, log = admitted(monkeypatch, lambda move, click, guard: move((4, 8), guard), pressed=True)
    focus.restore_focus_sequence(owner, device)
    assert log == [] and owner._safety.pause.status()['reason'] == 'user_takeover'


def test_pause_during_unheld_hover_returns_to_the_same_owner(monkeypatch):
    owner, device, log = admitted(monkeypatch, lambda move, click, guard: move((4, 8), guard))
    def interrupt(*point):
        owner._safety.pause.request('cursor_interference')
        raise focus.InputMotionInterrupted('Operator paused during hover')
    device.move_to = interrupt
    focus.restore_focus_sequence(owner, device)
    assert not log and owner._safety.pause.status()['reason'] == 'cursor_interference'
    assert owner._safety.pause.focus_loss_enabled


def test_refused_final_observation_sends_no_down(monkeypatch):
    def refuse():
        raise ValueError('card disappeared')
    owner, device, log = admitted(monkeypatch, lambda move, click, guard: click((4, 8), refuse))
    with pytest.raises(ValueError, match='disappeared'):
        focus.restore_focus_sequence(owner, device)
    assert log == []


def test_held_owner_control_leaves_the_device_untouched(monkeypatch):
    owner, device, log = admitted(monkeypatch, lambda *_: pytest.fail('owner has a held key'))
    device._pressed_keys = ('shift',)
    focus.restore_focus_sequence(owner, device)
    assert log == []


def test_shell_focus_scope_still_requires_quiet_and_preserves_manual_pause():
    clock = [0.]
    pause = InputPauseController(clock=lambda: clock[0])
    pause.request('user_takeover')
    with pause.switching_foreground():
        pause.observe(1, target_ready=False)
        clock[0] += 4.
        pause.observe(1, target_ready=False)
        assert pause.requested.is_set()
        clock[0] += 2.
        pause.observe(2, mouse_held=True, target_ready=False)
        assert pause.requested.is_set()
        clock[0] += 5.1
        pause.observe(2, target_ready=False)
        assert not pause.requested.is_set()
        pause.toggle_manual()
        clock[0] += 10.
        pause.observe(2, target_ready=False)
        assert pause.status()['phase'] == 'manual_pause'
    pause.reset()
    pause.request('cursor_interference')
    pause.observe(3, target_ready=False)
    clock[0] += 10.
    pause.observe(3, target_ready=False)
    assert not pause.requested.is_set()
    with pytest.raises(InputTargetChanged):
        pause.require_current_target()
    pause.require_current_target()


def test_target_binding_survives_two_unrelated_foregrounds_and_manual_release():
    pause=InputPauseController()
    expected=(11,12,13)
    callback=lambda *a: None
    pause.set_focus_sequence(callback,target=expected)
    pause.set_resume_target((21,22,23))
    pause.set_resume_target((31,32,33))
    assert pause.resume_target==expected
    pause.toggle_manual()
    pause.observe(1,target_ready=False)
    assert pause.status()['phase']=='manual_pause' and pause.begin_focus_sequence() is None
    pause.toggle_manual()
    pause.observe(2,target_ready=False)
    assert pause.status()['phase']=='restoring_focus'
    assert pause.begin_focus_sequence()[:2]==(callback,expected)
    pause.end_focus_sequence(True,target_ready=True)
    pause.set_focus_sequence(None)
    assert pause.resume_target is None


@pytest.mark.parametrize('backend',['arduino','faker_input'])
def test_public_backend_options_select_the_same_resume_semantics(monkeypatch,backend):
    from automation_runtime import create_gui_actuator
    from screph_input.actuation import common_input_actuation_config
    monkeypatch.delenv('AM_FOCUS_RESUME_POLICY',raising=False)
    config=dict(actuation_mode='live',allow_live_actuation=True,allowed_input_backends=[backend])
    assert common_input_actuation_config(config)['focus_resume_policy']=='auto'
    for policy in ('auto','manual_return'):
        actuator=create_gui_actuator(dict(config,focus_resume_policy=policy))
        assert actuator._input_api()._focus_resume_policy==policy
        actuator.close()
    monkeypatch.setenv('AM_FOCUS_RESUME_POLICY','manual_return')
    assert common_input_actuation_config()['focus_resume_policy']=='manual_return'
    assert common_input_actuation_config(dict(focus_resume_policy='auto'))['focus_resume_policy']=='auto'
    with pytest.raises(ValueError,match='focus_resume_policy'):
        create_gui_actuator(dict(config,focus_resume_policy='mistyped'))


def test_typed_late_veto_preserves_the_prepared_device_for_a_fresh_action(input_owner):
    owner, device, _ = input_owner
    def no_target():
        raise InputTargetChanged('Target became foreground before a thumbnail was needed')
    with pytest.raises(InputTargetChanged):
        owner.move_to_area((10,20,1,1),before_dispatch=no_target)
    assert not owner._cancel.is_set()
    owner._check()
    assert not device._pressed_mouse_buttons


@pytest.mark.parametrize('backend', ['arduino','faker_input'])
def test_bound_owner_reacquires_after_two_foregrounds_on_an_unheld_backend(monkeypatch, isolated_input_safety, backend):
    from automation_runtime import create_gui_actuator
    from screph_input.input_devices.faker_input import FakerInputInputEmulator
    from screph_input.input_devices.hid_protocol import ArduinoHidInputEmulator
    actuator=create_gui_actuator(dict(actuation_mode='live',allow_live_actuation=True,allowed_input_backends=[backend]))
    owner=actuator._input_api()
    model=ArduinoHidInputEmulator if backend=='arduino' else FakerInputInputEmulator
    device=create_autospec(model,instance=True)
    device._pressed_keys=set()
    device._pressed_mouse_buttons=set()
    target=(1,2,3)
    foreground=[(4,5,6)]
    current_time=[0.]
    effects=[]
    pause=owner._safety.pause
    monkeypatch.setattr(focus.time,'monotonic',lambda:current_time[0])
    monkeypatch.setattr(focus.desktop,'input_activity',lambda:(9,False))
    monkeypatch.setattr(focus.desktop,'focus_controls_held',lambda:False)
    monkeypatch.setattr(focus.desktop,'foreground_identity',lambda:foreground[0])
    monkeypatch.setattr(owner,'_sample_takeover',lambda:None)
    def wait(seconds,**_):
        current_time[0]+=seconds
        if current_time[0]>1 and not effects:
            foreground[0]=(7,8,9)
        assert current_time[0]<10
    def callback(move,click,check):
        assert current_time[0]>=5 and foreground[0]==(7,8,9)
        move((50,85),check)
        click((50,85),check)
    monkeypatch.setattr(owner._safety,'wait',wait)
    device.get_cursor_position.return_value=(50,85)
    device.mouse_down.side_effect=lambda button:(effects.append(button), foreground.__setitem__(0,target))
    pause.set_focus_sequence(callback,target=target)
    pause.set_resume_target(foreground[0])
    pause.request('focus_lost')
    owner._owned_device=device
    owner._prepared=True
    try:
        owner._pause_checkpoint()
        assert effects==['left'] and foreground[0]==target and pause.resume_target==target
        device.mouse_up.assert_called_once_with('left')
    finally:
        pause.set_focus_sequence(None)
        owner._owned_device=None
        actuator.close()
