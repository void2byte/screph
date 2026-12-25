
from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket
"""Retain the exact fake HID owner through uncertain release/native cleanup."""
import threading

import pytest

from screph_input import settings
from screph_input.input_devices import hid_transport, hid_protocol, wrapper as wrapper_module
from screph_input.input_devices.errors import InputEmulationError
from screph_input.input_devices.wrapper import InputEmulatorWrapper
from test_input_emulation_hid_runtime import _FakeHidDevice, _FakeHidModule, _test_transport


class Native(_FakeHidDevice):
    def __init__(self):
        super().__init__()
        self.fail_close = True
        self.close_calls = 0
    def close(self):
        self.close_calls += 1
        if self.fail_close:
            raise OSError('synthetic native close pending')
        super().close()


def emulator(monkeypatch, transport):
    owner = hid_protocol.ArduinoHidInputEmulator()
    owner.configure(settings.default_input_emulation_settings(), cancel_event=threading.Event())
    owner.transport = transport
    owner._selector_signature = transport.selector.signature
    monkeypatch.setattr(owner, '_apply_runtime_settings', lambda *args: None)
    monkeypatch.setattr(owner, '_load_mouse_tracks', lambda: None)
    monkeypatch.setattr(owner, 'refresh_windows_mouse_tuning', lambda **kwargs: None)
    return owner


@pytest.mark.parametrize('closes_before_error', [False, True])
def test_native_close_failure_stays_unknown_and_blocks_reuse_and_backend_switch(monkeypatch, closes_before_error):
    native = Native()
    if closes_before_error:
        def uncertain_close():
            native.close_calls += 1
            native.closed = True
            raise OSError('synthetic native close pending')
        monkeypatch.setattr(native, 'close', uncertain_close)
    transport = _test_transport()
    transport._device = native
    owner = emulator(monkeypatch, transport)
    owner._pressed_keys.add(ord('a'))
    wrapper = InputEmulatorWrapper(hid_backend=owner)
    wrapper._active_mode = 'hid'
    for _ in range(2):
        with pytest.raises(InputEmulationError, match='native close pending'):
            wrapper.set_connection_mode('serial')
        assert transport._device is native and owner.transport is transport
        assert owner._pressed_keys == {ord('a')}
        with pytest.raises(InputEmulationError, match='cleanup is still pending'):
            owner.initialize()
        with pytest.raises(hid_transport.HidTransportError, match='cleanup is still pending'):
            transport.open()
    native.fail_close = False
    with pytest.raises(InputEmulationError, match='native close pending'):
        wrapper.set_connection_mode('serial')
    assert native.close_calls == 1 and owner.transport is transport
    assert owner._pressed_keys == {ord('a')}
    # The ACK was confirmed once, but hidapi's failed close supplies no proof
    # that another close would do anything. Keep the original uncertainty.
    assert [report[4] for report in native.writes] == [hid_transport.COMMAND_RELEASE_ALL]


def test_missing_release_ack_retains_native_and_pressed_state_for_idempotent_retry(monkeypatch):
    native = Native()
    native.fail_close = False
    transport = _test_transport()
    transport._device = native
    owner = emulator(monkeypatch, transport)
    owner._pressed_keys.add(ord('a'))
    commands = []
    fail = True
    def exchange(command, **kwargs):
        commands.append(command)
        if fail:
            raise hid_transport.HidTransportError('synthetic release ACK missing')
        return b''
    monkeypatch.setattr(transport, '_exchange', exchange)
    with pytest.raises(hid_transport.HidTransportError, match='release ACK missing'):
        owner.cleanup()
    assert native.close_calls == 0 and owner.transport is transport
    assert owner._pressed_keys == {ord('a')} and transport._device is native
    with pytest.raises(hid_transport.HidTransportError, match='closing'):
        transport.send_command(4, key=ord('b'))
    # Disabling release on a retry cannot erase an already required ACK.
    with pytest.raises(hid_transport.HidTransportError, match='release ACK missing'):
        transport.close(send_release=False)
    fail = False
    owner.cleanup()
    assert native.closed and not owner._pressed_keys and owner.transport is None
    assert commands == [hid_transport.COMMAND_RELEASE_ALL] * 3


@pytest.mark.parametrize('phase', ['open_path', 'set_nonblocking', 'hello'])
def test_partial_open_keeps_native_and_original_error_until_explicit_cleanup(monkeypatch, phase):
    native = Native()
    fake = _FakeHidModule(device=native)
    monkeypatch.setattr(hid_transport, '_load_hid_module', lambda: fake)
    transport = _test_transport()
    original = RuntimeError('synthetic ' + phase + ' failed')
    def fail(*args, **kwargs):
        raise original
    if phase == 'hello':
        monkeypatch.setattr(transport, '_exchange', fail)
    else:
        monkeypatch.setattr(native, phase, fail)
    with pytest.raises(hid_transport.HidTransportError) as error:
        transport.open()
    assert phase in str(error.value) and 'native close pending' in str(error.value)
    assert error.value.__cause__ is original
    assert transport._device is native and transport.is_closing
    with pytest.raises(hid_transport.HidTransportError, match='cleanup is still pending'):
        transport.open()
    native.fail_close = False
    with pytest.raises(hid_transport.HidTransportError, match='native close pending'):
        transport.close(send_release=False)
    assert transport._device is native and native.close_calls == 1


def test_emulator_initialization_keeps_failed_transport_and_cleanup_errors(monkeypatch):
    native = Native()
    fake = _FakeHidModule(device=native)
    monkeypatch.setattr(hid_transport, '_load_hid_module', lambda: fake)
    transport = _test_transport()
    owner = emulator(monkeypatch, transport)
    owner.transport = None
    built = []
    def build(selector, *, ack_timeout_multiplier):
        built.append(ack_timeout_multiplier)
        return transport
    monkeypatch.setattr(hid_protocol, 'HidCommandTransport', build)
    monkeypatch.setattr(native, 'open_path', lambda *args: (_ for _ in ()).throw(RuntimeError('synthetic open failed')))
    with pytest.raises(InputEmulationError) as error:
        owner.initialize()
    assert 'synthetic open failed' in str(error.value) and 'native close pending' in str(error.value)
    assert owner.transport is transport and transport._device is native
    assert built == [settings.default_input_emulation_settings()['ack_timeout_multiplier']]
    with pytest.raises(hid_transport.HidTransportError, match='closing'):
        transport.enter_bootloader()
    native.fail_close = False
    monkeypatch.setattr(transport, '_exchange', lambda *args, **kwargs: b'')
    with pytest.raises(hid_transport.HidTransportError, match='native close pending'):
        owner.cleanup()
    assert owner.transport is transport and native.close_calls == 1


@pytest.mark.parametrize('command_fails', [False, True])
def test_bootloader_retains_original_transport_until_native_cleanup(monkeypatch, command_fails):
    native = Native()
    transport = _test_transport()
    transport._device = native
    owner = emulator(monkeypatch, transport)
    monkeypatch.setattr(owner, 'initialize', lambda: True)
    commands = []
    def exchange(command, **kwargs):
        commands.append(command)
        if command_fails and command == hid_transport.COMMAND_ENTER_BOOTLOADER:
            raise hid_transport.HidTransportError('synthetic boot ACK missing')
        return b''
    monkeypatch.setattr(transport, '_exchange', exchange)
    with pytest.raises(InputEmulationError) as error:
        owner.enter_bootloader()
    assert 'native close pending' in str(error.value)
    if command_fails:
        assert 'boot ACK missing' in str(error.value)
    assert owner.transport is transport and transport._device is native
    with pytest.raises(hid_transport.HidTransportError, match='closing'):
        transport.enter_bootloader()
    native.fail_close = False
    with pytest.raises(hid_transport.HidTransportError, match='native close pending'):
        owner.cleanup()
    assert owner.transport is transport and native.close_calls == 1
    assert commands.count(hid_transport.COMMAND_ENTER_BOOTLOADER) == 1
    assert commands.count(hid_transport.COMMAND_RELEASE_ALL) == int(command_fails)


def test_failed_cached_backend_blocks_settings_selected_admission_even_when_not_active(monkeypatch):
    class Backend:
        def __init__(self, fail=False):
            self.fail = fail
            self.opens = 0
        def cleanup(self):
            if self.fail:
                raise RuntimeError('synthetic cached backend pending')
        def initialize(self):
            self.opens += 1
            return True
    old, selected = Backend(fail=True), Backend()
    owner = InputEmulatorWrapper(hid_backend=old, serial_backend=selected)
    # The failed cached backend need not be the most recently selected one.
    owner._active_mode = 'serial'
    with pytest.raises(InputEmulationError):
        owner.cleanup()
    assert owner._active_mode is None
    settings_snapshot = settings.default_input_emulation_settings()
    settings_snapshot['connection_mode'] = 'serial'
    monkeypatch.setattr(wrapper_module, 'load_input_emulation_settings', lambda **kwargs: dict(settings_snapshot))
    with pytest.raises(InputEmulationError, match='cached backend pending'):
        owner.initialize()
    assert selected.opens == 0 and owner._cleanup_pending_modes == {'hid'}
    old.fail = False
    assert owner.initialize() and selected.opens == 1


def test_failed_active_cleanup_cannot_be_bypassed_by_changed_settings(monkeypatch):
    native = Native()
    transport = _test_transport()
    transport._device = native
    old = emulator(monkeypatch, transport)
    selected = type('Backend', (), {'initialize': lambda self: pytest.fail('new backend opened'),
                                  'cleanup': lambda self: None})()
    owner = InputEmulatorWrapper(hid_backend=old, serial_backend=selected)
    owner._active_mode = 'hid'
    with pytest.raises(InputEmulationError):
        owner.cleanup()
    current = settings.default_input_emulation_settings()
    current['connection_mode'] = 'serial'
    monkeypatch.setattr(wrapper_module, 'load_input_emulation_settings', lambda **kwargs: dict(current))
    with pytest.raises(InputEmulationError, match='native close pending'):
        owner.initialize()
    assert transport._device is native and old.transport is transport and native.close_calls == 1
