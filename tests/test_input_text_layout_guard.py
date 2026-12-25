"""Physical text keys use a stable, explicitly supported foreground layout."""
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import Device, fast_typing, pressed
from screph_input.input_devices import (
    actions, windows_keyboard_layout as layouts, wrapper,
)
from screph_input.input_devices.errors import InputEmulationError
from screph_input.settings import default_input_emulation_settings


class NativeLayout:
    """Only the four read-only user32 functions used by the production guard."""
    def __init__(self):
        self.hwnd, self.thread_id, self.process_id, self.hkl = 101, 201, 301, 0x04090409
        self.calls = []
        self.after_layout_read = None
        self.caps_lock, self.caps_threads = 0, []

    def GetKeyState(self, key):
        assert key == 0x14  # VK_CAPITAL
        self.caps_threads.append(threading.get_ident())
        return self.caps_lock

    def GetForegroundWindow(self):
        self.calls.append('foreground')
        return self.hwnd

    def GetWindowThreadProcessId(self, hwnd, process_id):
        assert hwnd == self.hwnd
        self.calls.append('thread')
        process_id._obj.value = self.process_id
        return self.thread_id

    def GetKeyboardLayout(self, thread_id):
        assert thread_id == self.thread_id
        self.calls.append('layout')
        value = self.hkl
        if self.after_layout_read is not None:
            self.after_layout_read(self)
        return value


@pytest.fixture
def native_layout(monkeypatch):
    native = NativeLayout()
    monkeypatch.setattr(layouts, 'sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(layouts, '_user32', lambda: native)
    return native


@pytest.fixture
def text_owner(monkeypatch, native_layout):
    settings = default_input_emulation_settings()
    monkeypatch.setattr(wrapper, 'load_input_emulation_settings', lambda **_kw: dict(settings))
    monkeypatch.delenv('AM_CONTROL_FILE', raising=False)
    device = Device()
    owner = actions.InputActions(emulator=wrapper.InputEmulatorWrapper(hid_backend=device))
    fast_typing(monkeypatch, owner, device)
    yield owner, device, settings, native_layout
    owner.close()


@pytest.mark.parametrize('configured,hkl,text,keys', [('en_US', 0x04090409, 'Amarr', 'Amarr'),
    ('ru_RU', 0x04190419, 'аб', 'f,')])
@pytest.mark.parametrize('profile', ['exact', 'humanlike'])
def test_supported_standard_layouts_dispatch_each_key_after_fresh_reads(text_owner, configured, hkl, text, keys, profile):
    owner, device, settings, native = text_owner
    settings.update(keyboard_layout=configured)
    native.hkl = hkl
    callbacks = []
    owner.type_text(text, profile=profile, error_correction=False, random_pauses=False,
                    before_dispatch=lambda: callbacks.append(len(native.calls)))
    assert pressed(device) == [ord(key) for key in keys]
    assert len(callbacks) == len(keys)
    assert native.calls.count('layout') == 2*(len(keys)+1)
    assert not device._pressed_keys


@pytest.mark.parametrize('configured,hkl,text', [('en_US', 0x04190419, 'Amarr'), ('ru_RU', 0x04090409, 'аб')])
def test_layout_mismatch_blocks_before_device_preparation(text_owner, configured, hkl, text):
    owner, device, settings, native = text_owner
    settings.update(keyboard_layout=configured); native.hkl = hkl
    with pytest.raises(InputEmulationError, match='layout mismatch'):
        owner.type_text(text)
    assert not device.events and not owner._cancel.is_set()


@pytest.mark.parametrize('hkl', [0, 0x00000409, 0x00000419, 0xF0020409, 0xF0040419,
                               0x00020409, 0x00020419, 0x100000004090409])
def test_language_id_or_same_language_variant_never_substitutes_for_known_full_hkl(text_owner, hkl):
    owner, device, _settings, native = text_owner; native.hkl = hkl
    with pytest.raises(InputEmulationError, match='keyboard layout'):
        owner.type_text('a')
    assert not device.events


@pytest.mark.parametrize('field,value', [('hwnd', 0), ('thread_id', 0), ('process_id', 0)])
def test_unavailable_foreground_identity_blocks_text(text_owner, field, value):
    owner, device, _settings, native = text_owner; setattr(native, field, value)
    with pytest.raises(InputEmulationError, match='foreground'):
        owner.type_text('a')
    assert not device.events


def test_native_read_error_is_fail_closed(text_owner, monkeypatch):
    owner, device, _settings, _native = text_owner
    def unavailable():
        raise OSError('unavailable')
    monkeypatch.setattr(layouts, '_user32', unavailable)
    with pytest.raises(InputEmulationError, match='Cannot inspect'):
        owner.type_text('a')
    assert not device.events


@pytest.mark.parametrize('field,value', [('hwnd', 102), ('thread_id', 202), ('process_id', 302), ('hkl', 0x04190419)])
def test_change_within_nonatomic_native_snapshot_is_rejected(native_layout, field, value):
    def change(native):
        native.after_layout_read = None
        setattr(native, field, value)
    native_layout.after_layout_read = change
    with pytest.raises(InputEmulationError, match='changed while inspecting'):
        layouts.capture_text_layout('en_US')


@pytest.mark.parametrize('field,value', [('hwnd', 102), ('thread_id', 202), ('process_id', 302), ('hkl', 0x04190419)])
def test_before_dispatch_change_blocks_first_key_after_callback(text_owner, field, value):
    owner, device, _settings, native = text_owner
    with pytest.raises(InputEmulationError):
        owner.type_text('a', before_dispatch=lambda: setattr(native, field, value))
    assert not pressed(device) and not device._pressed_keys
    assert device.events == ['open', 'close']


@pytest.mark.parametrize('field,value', [('hwnd', 102), ('thread_id', 202), ('process_id', 302),
                                       ('hkl', 0x04190419), ('hkl', 0)])
def test_midtext_context_change_stops_next_key_and_preserves_release(text_owner, field, value):
    owner, device, _settings, native = text_owner
    device.on_send = lambda flag, _values: setattr(native, field, value) if flag == 4 else None
    with pytest.raises(InputEmulationError):
        owner.type_text('abc')
    assert pressed(device) == [ord('a')]
    assert not device._pressed_keys and device.events[-1] == 'close'


def test_emergency_generation_revoked_during_layout_read_still_blocks_dispatch(text_owner, isolated_input_safety):
    from screph_input.input_devices.emergency import InputEmergencyStopped
    owner, device, _settings, native = text_owner
    def revoke_after_admission(state):
        if state.calls.count('layout') == 3:
            state.after_layout_read = None
            isolated_input_safety.latch()
    native.after_layout_read = revoke_after_admission
    with pytest.raises(InputEmergencyStopped):
        owner.type_text('a')
    assert not pressed(device) and not device._pressed_keys
    assert not owner._cancel.is_set()


def test_exact_profile_keeps_typo_simulation_disabled(text_owner, monkeypatch):
    owner, device, _settings, _native = text_owner
    monkeypatch.setattr(actions, '_should_make_typo', lambda: pytest.fail('exact profile injected typo'))
    owner.type_text('a', profile='exact', error_correction=True)
    assert pressed(device) == [ord('a')]


@pytest.mark.parametrize('change_at', [1, 2, 3])
def test_humanlike_typo_backspace_and_intended_key_all_have_late_layout_guard(text_owner, monkeypatch, change_at):
    owner, device, _settings, native = text_owner
    monkeypatch.setattr(actions, '_should_make_typo', lambda: True)
    monkeypatch.setattr(actions, '_get_typo_for_char', lambda _key: 'x')
    callbacks = []
    def before():
        callbacks.append(len(callbacks)+1)
        if len(callbacks) == change_at:
            native.hkl = 0x04190419
    with pytest.raises(InputEmulationError):
        owner.type_text('a', profile='humanlike', error_correction=True, before_dispatch=before)
    assert pressed(device) == [ord('x'), 0xB2][:change_at-1]  # HID library Backspace code.
    assert not device._pressed_keys


def test_linux_typing_asks_x11_before_every_key_and_never_probes_windows(text_owner, monkeypatch):
    from screph_input.input_devices import linux_keyboard_layout
    owner, device, settings, _native = text_owner
    settings.update(keyboard_layout='ru_RU')
    monkeypatch.setattr(layouts, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(layouts, '_user32', lambda: pytest.fail('Windows query on Linux'))
    admitted = []
    monkeypatch.setattr(linux_keyboard_layout, 'capture_text_layout', lambda layout: admitted.append(layout) or 'x11')
    owner.type_text('аб', profile='exact')
    assert pressed(device) == [ord('f'), ord(',')]
    assert admitted == ['ru_RU'] * 3  # once for the text, then again before each key
    monkeypatch.setattr(linux_keyboard_layout, 'check_text_layout',
                        Mock(side_effect=InputEmulationError('layout changed')))
    with pytest.raises(InputEmulationError, match='layout changed'):
        owner.type_text('аб', profile='exact')
    assert pressed(device) == [ord('f'), ord(',')]


def test_empty_text_has_no_layout_or_device_effect(text_owner, monkeypatch):
    owner, device, _settings, _native = text_owner
    monkeypatch.setattr(layouts, '_user32', lambda: pytest.fail('Empty text queried OS'))
    owner.type_text('')
    assert not device.events


@pytest.mark.parametrize('configured,hkl,text', [('en_US', 0x04090409, 'Amarr'), ('ru_RU', 0x04190419, 'аб')])
@pytest.mark.parametrize('state', [1, -127])  # switched on; switched on and held down
def test_caps_lock_blocks_text_before_the_device_opens(text_owner, configured, hkl, text, state):
    owner, device, settings, native = text_owner
    settings.update(keyboard_layout=configured)
    native.hkl, native.caps_lock = hkl, state
    with pytest.raises(InputEmulationError, match='Caps Lock is on'):
        owner.type_text(text)
    assert not device.events and not owner._cancel.is_set()
    native.caps_lock = -128  # the key is held down but the lock itself is off
    owner.type_text(text, profile='exact')
    assert len(pressed(device)) == len(text)


def test_caps_lock_switched_on_during_text_stops_the_next_key(text_owner):
    owner, device, _settings, native = text_owner
    device.on_send = lambda flag, _values: setattr(native, 'caps_lock', 1) if flag == 4 else None
    with pytest.raises(InputEmulationError, match='Caps Lock is on'):
        owner.type_text('abc', profile='exact')
    assert pressed(device) == [ord('a')]
    assert not device._pressed_keys and device.events[-1] == 'close'


def test_caps_lock_is_read_in_a_new_thread_and_an_unreadable_state_blocks_text(text_owner, monkeypatch):
    # GetKeyState answers from the key table of the calling thread, and a thread
    # that reads no messages keeps an old table.
    owner, device, _settings, native = text_owner
    owner.type_text('a', profile='exact')
    assert native.caps_threads and threading.get_ident() not in native.caps_threads
    device.events.clear()
    def unavailable(_key):
        raise OSError('unavailable')
    monkeypatch.setattr(native, 'GetKeyState', unavailable, raising=False)
    with pytest.raises(InputEmulationError, match='Caps Lock state'):
        owner.type_text('a')
    assert not device.events
