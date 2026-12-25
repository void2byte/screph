"""Explicit process-local input backend selection; no device is opened."""
from types import SimpleNamespace

import pytest

from screph_input import preflight
from screph_input import backend_selection
from screph_input.input_devices import wrapper


@pytest.fixture(autouse=True)
def _reset():
    backend_selection.configure_process_backend(None)
    yield
    backend_selection.configure_process_backend(None)


def test_selection_is_explicit_idempotent_and_keeps_persistent_value():
    assert backend_selection.apply_process_backend({'connection_mode': 'hid'}) == {'connection_mode': 'hid'}
    backend_selection.configure_process_backend(' FAKER_INPUT ')
    once = backend_selection.apply_process_backend({'connection_mode': 'hid'})
    assert once['connection_mode'] == 'faker_input'
    assert once['_process_backend_selection'] == dict(selected='faker_input', persistent='hid')
    assert backend_selection.apply_process_backend(once) == once
    with pytest.raises(ValueError):
        backend_selection.configure_process_backend('sendinput')


def test_preflight_and_wrapper_use_the_process_selection(monkeypatch):
    seen = []
    monkeypatch.setattr(preflight, 'qualify_gui_input_backend', lambda profile: SimpleNamespace(ready=True, issues=()))
    probes = {kind: (lambda mode, profile, settings: seen.append(profile.backend_id)) for kind in preflight._DEVICE_PROBES}
    monkeypatch.setattr(preflight, '_DEVICE_PROBES', probes)
    config = dict(actuation_mode='live', allow_live_actuation=True, allowed_input_backends=['faker_input'])
    assert not preflight.preflight_gui_actuation(config, _settings={'connection_mode': 'hid'}).ready
    backend_selection.configure_process_backend('faker_input')
    report = preflight.preflight_gui_actuation(config, _settings={'connection_mode': 'hid'})
    assert report.ready and report.backend == 'faker_input' and seen == ['faker_input']
    monkeypatch.setattr(wrapper, 'load_input_emulation_settings', lambda allow_missing: {'connection_mode': 'hid'})
    assert wrapper.InputEmulatorWrapper().current_connection_mode() == 'faker_input'
