"""Only settings/fake backend/constructor checks; no device or input actions."""
import threading
from types import SimpleNamespace

import pytest

from screph_input import timeout_profile as profile


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(profile, '_profile', profile.InputTimeoutProfile())


def bases():
    return dict(connection_mode='hid', replay_timeout_multiplier=3,
                ack_timeout_multiplier=3, safety_startup_timeout_s=15,
                mouse_move_duration=17, keyboard_layout='ru_RU', serial_port='unchanged')


def test_machine_scale_does_not_write_or_change_input_cadence():
    raw=bases();original=dict(raw)
    profile.configure_timeout_profile(timeout_scale=3, replay_base=3)
    result=profile.effective_settings(raw)
    assert raw == original
    assert [result[k] for k in ('replay_timeout_multiplier','ack_timeout_multiplier','safety_startup_timeout_s')] == [9,9,45]
    assert all(result[k] == original[k] for k in ('mouse_move_duration','keyboard_layout','serial_port','connection_mode'))
    assert profile.effective_settings(raw) == result
    with pytest.raises(ValueError,match='already'): profile.effective_settings(result)


def test_omitted_profile_keeps_persistent_bases_and_explicit_base_overrides():
    assert profile.effective_settings(bases())['replay_timeout_multiplier'] == 3
    profile.configure_timeout_profile(timeout_scale=3,replay_base=2)
    assert profile.effective_settings(bases())['replay_timeout_multiplier'] == 6


def test_effective_hardcaps_and_base_validation_are_distinct():
    profile.configure_timeout_profile(timeout_scale=6,replay_base=6)
    result=profile.effective_settings(dict(replay_timeout_multiplier=6,
                                          ack_timeout_multiplier=6,safety_startup_timeout_s=120))
    assert (result['replay_timeout_multiplier'],result['ack_timeout_multiplier'],result['safety_startup_timeout_s']) == (36,36,600)
    with pytest.raises(ValueError): profile.configure_timeout_profile(timeout_scale=7)
    with pytest.raises(ValueError): profile.effective_multiplier(36.01)
    with pytest.raises(ValueError): profile.effective_settings(dict(ack_timeout_multiplier=9))


def test_action_pins_one_effective_snapshot_with_existing_backend(monkeypatch):
    from screph_input.input_devices import wrapper
    received=[]
    fake=SimpleNamespace(configure=lambda settings,**kw:received.append(dict(settings)), cleanup=lambda:None)
    owner=wrapper.InputEmulatorWrapper(hid_backend=fake)
    monkeypatch.setattr(wrapper,'load_input_emulation_settings',lambda **kw:bases())
    profile.configure_timeout_profile(timeout_scale=3,replay_base=3)
    with owner.action(threading.Event()) as (device,settings):
        assert device is fake and settings['ack_timeout_multiplier'] == 9
        profile.configure_timeout_profile(timeout_scale=1)
        assert received[0]['replay_timeout_multiplier'] == 9
        assert owner._action_settings['ack_timeout_multiplier'] == 9
    owner.cleanup()


def test_actual_replay_and_hid_constructor_accept_effective_nine():
    from screph_input.input_devices.relative_input import RelativeInputEmulator
    from screph_input.input_devices.hid_transport import HidCommandTransport
    rows=[(1,2,10)]*100
    assert RelativeInputEmulator._movement_budget(rows,9) == 9*RelativeInputEmulator._movement_budget(rows,1)
    transport=HidCommandTransport(SimpleNamespace(),ack_timeout_multiplier=9)
    assert transport.ack_timeout_multiplier == 9 and not transport.is_open
    assert transport._heartbeat_thread is None


def test_safety_startup_uses_same_scale_without_creating_native_window(monkeypatch):
    from screph_input import safety_ui as owner
    from screph_input import settings
    monkeypatch.setattr(settings,'load_input_emulation_settings',lambda **kw:bases())
    monkeypatch.setattr(owner,'WindowsInputSafetyHost',lambda coordinator,**kw:kw)
    profile.configure_timeout_profile(timeout_scale=3)
    assert owner.create_input_safety_host(object()) == {'startup_timeout_s':45}
