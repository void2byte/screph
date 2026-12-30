"""Opt-in WinAPI timings for isolated button, wheel and keyboard operations.

Run with pytest -q -s tests/bench_input_controls.py. Only the hidden test HWND
receives messages. Verify key sequences, not system shortcuts or text rendering.
"""
import json
import os
from pathlib import Path
import random
import sys
from time import monotonic, perf_counter_ns as stamp
from types import SimpleNamespace

import pytest

from screph_input.input_devices import protocol, track_preparation, windows_keyboard_layout
from tests import bench_input_window as bench
from tests.input_safety_test_support import isolated_input_safety


class WindowControls(bench.WindowPointer):
    def _send_command(self, flag, x=0, y=0, key=0):
        import win32con as wc
        if flag == protocol.FLAG_SCROLL:
            message = wc.WM_MOUSEWHEEL
            value = (y * wc.WHEEL_DELTA & 0xffff) << 16
            px, py = self.receiver.position
            data = px | (py << 16)
        elif flag in (protocol.FLAG_KEYPRESS, protocol.FLAG_KEYRELEASE):
            released = flag == protocol.FLAG_KEYRELEASE
            message = wc.WM_KEYUP if released else wc.WM_KEYDOWN
            if ord('a') <= key <= ord('z') or ord('0') <= key <= ord('9'):
                value = ord(chr(key).upper())
            else:
                value = {128: wc.VK_CONTROL, 129: wc.VK_SHIFT, 176: wc.VK_RETURN}[key]
            data = self.native.key_lparam(self.target, value, released=released)
        else:
            return super()._send_command(flag, x, y, key)
        if flag != protocol.FLAG_KEYRELEASE:
            self._check_cancelled()
        self.native.check_target(self.target)
        assert self.native.send(self.target, message, value, data, 500) == 1


def _bind_text_layout(monkeypatch, target, checks):
    """Direct the foreground query to our HWND. Keep native HKL and Caps Lock reads."""
    api = windows_keyboard_layout._user32()
    hkl = api.GetKeyboardLayout(target.thread_id)
    layout = {0x04090409: 'en_US', 0x04190419: 'ru_RU'}[hkl]
    bound_api = SimpleNamespace(GetForegroundWindow=lambda: target.hwnd,
                                GetWindowThreadProcessId=api.GetWindowThreadProcessId,
                                GetKeyboardLayout=api.GetKeyboardLayout, GetKeyState=api.GetKeyState)
    monkeypatch.setattr(windows_keyboard_layout, '_user32', lambda: bound_api)
    for name in ('_read_foreground', '_require_caps_lock_off'):
        read = getattr(windows_keyboard_layout, name)

        def timed_read(read=read, name=name):
            start = stamp()
            result = read()
            checks[name].append((stamp() - start) / 1e6)
            return result

        monkeypatch.setattr(windows_keyboard_layout, name, timed_read)
    load = bench.load_input_emulation_settings

    def settings(*, allow_missing):
        return dict(load(allow_missing=allow_missing), keyboard_layout=layout)

    monkeypatch.setattr(bench, 'load_input_emulation_settings', settings)
    return layout


def _cases(owner, point, layout):
    import win32con as wc
    area = (*point, 1, 1)
    left = [(wc.WM_LBUTTONDOWN, point), (wc.WM_LBUTTONUP, point)]
    right = [(wc.WM_RBUTTONDOWN, point), (wc.WM_RBUTTONUP, point)]
    down, up = wc.WM_KEYDOWN, wc.WM_KEYUP
    ctrl, shift, key_k = wc.VK_CONTROL, wc.VK_SHIFT, ord('K')
    text, physical = {'en_US': ('test1', 'TEST1'), 'ru_RU': ('тест1', 'NTCN1')}[layout]
    typed = [(msg, ord(key)) for key in physical for msg in (down, up)]
    return {
        'stationary': (lambda: owner.click_in_area(area, move=False), left),
        'right': (lambda: owner.click_in_area(area, move=False, button='right'), right),
        'double': (lambda: owner.click_in_area(area, move=False, clicks=2), left * 2),
        'ctrl_click': (lambda: owner.click_in_area(area, move=False, modifiers=('CTRL',)),
                       [(down, ctrl), *left, (up, ctrl)]),
        'scroll': (lambda: owner.scroll(3), [(wc.WM_MOUSEWHEEL, -wc.WHEEL_DELTA)] * 3),
        'key': (lambda: owner.press_key('enter'), [(down, wc.VK_RETURN), (up, wc.VK_RETURN)]),
        'hotkey': (lambda: owner.press_hotkey('CTRL', 'K'),
                   [(down, ctrl), (down, key_k), (up, key_k), (up, ctrl)]),
        'chord': (lambda: owner.press_hotkey(['CTRL', 'SHIFT'], 'K'),
                  [(down, ctrl), (down, shift), (down, key_k), (up, key_k), (up, shift), (up, ctrl)]),
        'text': (lambda: owner.type_text(text, profile='exact'), typed),
    }


def _measure(owner, device, action, invoke, expected, index, layout):
    events = device.receiver.events
    events.clear()
    owner.waits_ms = []
    start = device.get_cursor_position()
    before = stamp()
    invoke()
    returned = stamp()
    assert [(msg, value) for _, msg, value in events] == expected
    assert device.get_cursor_position() == start and not device.held
    assert not device._pressed_keys and not device._pressed_mouse_buttons
    assert not device.load_ms
    return dict(action=action, index=index, layout=layout, typing_factor=device.get_typing_speed_factor(),
                settings_ms=(device.settings_at - before) / 1e6, elapsed_ms=(returned - before) / 1e6,
                events_ms=[(t - before) / 1e6 for t, _, _ in events], messages=expected,
                waits_ms=owner.waits_ms)


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires a Win32 message loop')
def test_window_controls(isolated_input_safety, tmp_path, monkeypatch):
    count = int(os.environ.get('SCREPH_BENCH_COUNT', '100'))
    assert count > 0
    out = Path(os.environ.get('SCREPH_BENCH_OUTPUT', tmp_path / 'controls.jsonl'))
    _, _, width, height = next(m['rect'] for m in bench.desktop.list_monitors() if m['is_primary'])
    receiver = bench.Receiver(width, height, (width // 2, height // 2))
    with out.open('x', encoding='utf-8') as stream, bench.hidden_target(receiver) as (native, target):
        checks = {'_read_foreground': [], '_require_caps_lock_off': []}
        layout = _bind_text_layout(monkeypatch, target, checks)
        device = WindowControls(receiver, native, target)
        owner = bench.TimedActions(emulator=device, track_preparation=track_preparation.start_track_preparation())
        state = random.getstate()
        try:
            owner.prepare_admission(deadline=monotonic() + 30)
            cases = _cases(owner, receiver.position, layout)
            timings = {name: [] for name in cases}
            # Keep the first device initialization out of the steady-state distributions.
            _measure(owner, device, 'key', *cases['key'], 0, layout)
            for i in range(1, count + 1):
                random.seed(20261227 + i)
                for action, (invoke, expected) in cases.items():
                    for values in checks.values():
                        values.clear()
                    row = _measure(owner, device, action, invoke, expected, i, layout)
                    if action == 'text':
                        assert all(len(values) == 1 + len(expected) // 2 for values in checks.values())
                        row.update(layout_checks_ms=checks['_read_foreground'],
                                   caps_checks_ms=checks['_require_caps_lock_off'])
                    timings[action].append((row['events_ms'][0], row['elapsed_ms']))
                    print(json.dumps(row), file=stream, flush=True)
                if i % 10 == 0 or i == count:
                    print(f'Controls {i}/{count}, layout {layout}', flush=True)
            for name, pairs in timings.items():
                first, total = zip(*pairs)
                print(f'{name} p50/p95 ms, first {bench._summary(first)}, return {bench._summary(total)}')
        finally:
            random.setstate(state)
            owner.close()
