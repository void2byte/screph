import pytest
from screph_input import actuation
from screph_input.input_devices import protocol
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import input_owner, fast_typing


def presses(device):
    return [e for e in device.events if isinstance(e,tuple) and e[0]==protocol.FLAG_MOUSEPRESS]


def test_stationary_click_runs_one_late_guard_without_movement(input_owner,monkeypatch):
    owner,device,_=input_owner;fast_typing(monkeypatch,owner,device)
    device.cursor=(10,20);checks=[]
    live=actuation.LiveGuiActuator();live._api=owner
    live.click_area((10,20,1,1),move=False,pause_before=0,pause_after=0,
                    before_dispatch=lambda:checks.append(device.cursor))
    assert checks==[(10,20)] and len(presses(device))==1
    assert not any(isinstance(e,tuple) and e[0]=='move' for e in device.events)


@pytest.mark.parametrize('failure',['initial_drift','late_drift','cancel','veto'])
def test_stationary_click_never_chases_drift_or_bypasses_guard(input_owner,monkeypatch,failure):
    owner,device,_=input_owner;fast_typing(monkeypatch,owner,device)
    device.cursor=(30,40) if failure=='initial_drift' else (10,20)
    def guard():
        if failure=='late_drift':device.cursor=(30,40)
        if failure=='cancel':owner._cancel.set()
        if failure=='veto':raise RuntimeError('stale')
    with pytest.raises((InputEmulationError,InputCancelled,RuntimeError)):
        owner.click_in_area((10,20,1,1),move=False,before_dispatch=guard)
    assert not presses(device)
    assert not any(isinstance(e,tuple) and e[0]=='move' for e in device.events)


@pytest.mark.parametrize('area,move',[((10,20,3,4),False),((10,20,1,1),0)])
def test_stationary_target_contract_checked_before_device(input_owner,area,move):
    owner,device,_=input_owner
    with pytest.raises(ValueError):owner.click_in_area(area,move=move)
    assert not device.events


def test_recording_keeps_stationary_semantics_without_claiming_delivery():
    recorder=actuation.RecordingGuiActuator()
    recorder.click_area((10,20,1,1),move=False,button='left',clicks=1,interval=0,pause_before=0,pause_after=0)
    assert recorder.records[0].payload['move'] is False
