"""Opt-in Windows latency measurement. No device, desktop cursor, hooks or foreground changes.

Run explicitly with pytest -s tests/bench_input_window.py. The only receiver is
an invisible HWND created here on a separate thread. Keep the real action
clock, track database, planner, feedback loop and waits of the input library.
Set SCREPH_BENCH_ACTIONS=startup to measure the first movement of each new
live owner, or on_demand for the same test with background preparation off.
Run tests/bench_input_controls.py for stationary mouse and keyboard actions.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import random
from statistics import median
import sys
import threading
from time import monotonic, perf_counter_ns as stamp
from uuid import uuid4

import pytest

from screph_input.input_devices import desktop, protocol
from screph_input.input_devices.actions import InputActions
from screph_input.input_devices.relative_input import RelativeInputEmulator
from screph_input.settings import load_input_emulation_settings
from tests.input_safety_test_support import isolated_input_safety


class Receiver:
    """Update the test pointer only when the window actually handles a message."""

    def __init__(self, width, height, start):
        self.width, self.height = width, height
        self.position = start
        self.events = []
        self.ready = threading.Event()

    def run(self):
        import win32api
        import win32con as wc
        import win32gui as gui

        def receive(hwnd, message, flags, point):
            if message in (wc.WM_MOUSEMOVE, wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP,
                           wc.WM_RBUTTONDOWN, wc.WM_RBUTTONUP):
                now = stamp()
                self.position = point & 0xffff, (point >> 16) & 0xffff
                self.events.append((now, message, self.position))
                return 1
            if message in (wc.WM_KEYDOWN, wc.WM_KEYUP):
                now = stamp()
                if (point & 0xffff) != 1 or ((point >> 30) & 3) != (3 if message == wc.WM_KEYUP else 0):
                    return 0
                self.events.append((now, message, flags))
                return 1
            if message == wc.WM_MOUSEWHEEL:
                delta = (flags >> 16) & 0xffff
                self.events.append((stamp(), message, delta - 65536 if delta >= 32768 else delta))
                return 1
            if message == wc.WM_DESTROY:
                gui.PostQuitMessage(0)
                return 0
            return gui.DefWindowProc(hwnd, message, flags, point)

        cls = gui.WNDCLASS()
        cls.hInstance = win32api.GetModuleHandle(None)
        cls.lpszClassName = 'ScrephMotionTest' + uuid4().hex
        cls.lpfnWndProc = receive
        gui.RegisterClass(cls)
        try:
            self.hwnd = gui.CreateWindowEx(wc.WS_EX_NOACTIVATE | wc.WS_EX_TOOLWINDOW,
                cls.lpszClassName, '', wc.WS_POPUP, 0, 0, self.width, self.height, 0, 0, cls.hInstance, None)
            self.ready.set()
            gui.PumpMessages()
        finally:
            gui.UnregisterClass(cls.lpszClassName, cls.hInstance)


@contextmanager
def hidden_target(receiver):
    import win32con as wc
    import win32gui as gui
    from ide_interaction.window_commander.core.native_windows import NativeWindows

    native = NativeWindows()
    thread = threading.Thread(target=receiver.run, daemon=True)
    thread.start()
    assert receiver.ready.wait(5)
    try:
        target = native.bind(receiver.hwnd)
        try:
            assert target.pid == os.getpid() and not gui.IsWindowVisible(receiver.hwnd)
            assert native.client_size(target) == (receiver.width, receiver.height)
            yield native, target
        finally:
            native.unbind(target)
    finally:
        if thread.is_alive():
            gui.PostMessage(receiver.hwnd, wc.WM_CLOSE, 0, 0)
        thread.join(3)
        assert not thread.is_alive()


class WindowPointer(RelativeInputEmulator):
    def __init__(self, receiver, native, target):
        super().__init__()
        self.receiver, self.native, self.target = receiver, native, target
        self.paths = []
        self.held = False

    @contextmanager
    def action(self, cancel_event):
        settings = load_input_emulation_settings(allow_missing=False)
        self.configure(settings, cancel_event=cancel_event)
        self.settings_at = stamp()
        self.load_ms = 0
        yield self, settings

    def initialize(self):
        self._check_cancelled()
        self._apply_runtime_settings(self._settings())
        if self._tracks is None:
            started = stamp()
            self._load_mouse_tracks()
            self.load_ms = (stamp() - started) / 1e6
        return True

    def cleanup(self):
        assert not self.held and not self._pressed_keys and not self._pressed_mouse_buttons

    def _prepare_windows_movement(self):
        # The pointer exists only in the window. Never write OS pointer settings.
        self.refresh_windows_mouse_tuning()

    def get_cursor_position(self):
        return self.receiver.position

    def _send_command(self, flag, x=0, y=0, key=0):
        import win32con as wc
        px, py = self.receiver.position
        if flag == protocol.FLAG_MOVE:
            message = wc.WM_MOUSEMOVE
            px, py = px + x, py + y
        elif flag in (protocol.FLAG_MOUSEPRESS, protocol.FLAG_MOUSERELEASE):
            down, up, mask = {
                protocol.MOUSE_LEFT: (wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP, wc.MK_LBUTTON),
                protocol.MOUSE_RIGHT: (wc.WM_RBUTTONDOWN, wc.WM_RBUTTONUP, wc.MK_RBUTTON),
            }[key]
            self.held = mask if flag == protocol.FLAG_MOUSEPRESS else 0
            message = down if self.held else up
        else:
            raise AssertionError('Unexpected input outside the window benchmark')
        if flag != protocol.FLAG_MOUSERELEASE:
            self._check_cancelled()
        assert 0 <= px < self.receiver.width and 0 <= py < self.receiver.height
        self.native.check_target(self.target)
        if flag == protocol.FLAG_MOVE and 'sent' not in self.paths[-1]:
            self.paths[-1]['sent'] = stamp()
        answer = self.native.send(self.target, message, int(self.held), px | (py << 16), 500)
        assert answer == 1 and self.receiver.position == (px, py)

    def _run_pointer_path(self, commands, start, target):
        path = {'replay': stamp()}
        self.paths.append(path)
        index = len(self.receiver.events)
        result = super()._run_pointer_path(commands, start, target)
        path.update(done=stamp(), first=self.receiver.events[index][0], last=self.receiver.events[-1][0],
                    messages=len(self.receiver.events) - index,
                    nominal_ms=self.last_movement_diagnostic['nominal_s'] * 1000)
        return result

    def _finish_movement(self, *args, **kwargs):
        self.paths[-1]['settling'] = stamp()
        result = super()._finish_movement(*args, **kwargs)
        self.paths[-1]['stable'] = stamp()
        return result


class TimedActions(InputActions):
    """Keep the programmed pauses separate from scheduling and authority checks."""

    def _wait(self, seconds):
        start = stamp()
        super()._wait(seconds)
        self.waits_ms.append((seconds * 1000, (stamp() - start) / 1e6))


def measure(owner, pointer, action, target, anchor, index, distance):
    import win32con as wc
    pointer.receiver.events.clear()
    pointer.paths.clear()
    owner.waits_ms = []
    start = pointer.get_cursor_position()
    random.seed(20261227 + index)
    area = (*target, 1, 1)
    before = stamp()
    if action in ('move', 'cold'):
        owner.move_to(*target)
    elif action == 'click':
        owner.click_in_area(area)
    elif action == 'drag':
        owner.drag_from_to(area, (*anchor, 1, 1), duration=.8)
    else:
        raise ValueError(action)
    returned = stamp()
    end = pointer.get_cursor_position()
    expected = anchor if action == 'drag' else target
    error = max(abs(a - b) for a, b in zip(end, expected))
    buttons = [event for event in pointer.receiver.events if event[1] != wc.WM_MOUSEMOVE]
    expected_buttons = [wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP] if action in ('click', 'drag') else []
    assert [m for _, m, _ in buttons] == expected_buttons
    if buttons:
        assert max(abs(a - b) for a, b in zip(buttons[0][2], target)) <= protocol.MOVE_PRECISION_PX
        assert buttons[1][2] == end
        assert all(45 <= owner.waits_ms[i][0] <= 55 for i in (0, -1))
    assert len(pointer.paths) == (2 if action == 'drag' else 1)
    paths = [{k: (v if k in ('messages', 'nominal_ms') else (v - before) / 1e6) for k, v in p.items()}
             for p in pointer.paths]
    for p in paths:
        assert 0 <= p['replay'] <= p['sent'] <= p['first'] <= p['last'] <= p['settling'] <= p['stable'] <= p['done']
    assert error <= protocol.MOVE_PRECISION_PX and not pointer.held
    return dict(action=action, index=index, distance_px=distance, start=start, target=target, end=end,
                error_px=error, factor=pointer._mouse_speed_factor, settings_ms=(pointer.settings_at - before) / 1e6,
                load_ms=pointer.load_ms, elapsed_ms=(returned - before) / 1e6, paths_ms=paths,
                buttons_ms=[(t - before) / 1e6 for t, _, _ in buttons], waits_ms=owner.waits_ms)


def _summary(values):
    """Median and nearest-rank 95th percentile, in milliseconds."""
    p95 = sorted(values)[(95 * len(values) - 1) // 100]
    return f'{median(values):.2f}/{p95:.2f}'


def _measure_first_moves(stream, receiver, native, target, anchor, count, *, preload):
    """A new live owner for each sample. The only transport is the test window."""
    from screph_input.actuation import create_gui_actuator

    startup, first = [], []
    for i in range(1, count + 1):
        pointer = WindowPointer(receiver, native, target)
        before = stamp()
        live = create_gui_actuator(dict(actuation_mode='live', allow_live_actuation=True))
        created = stamp()
        try:
            owner = live._input_api()
            owner.input_emulator = pointer
            owner._preflight = None
            live.prepare_admission(deadline=monotonic() + 30)
            armed = stamp()
            assert not receiver.events and pointer._tracks is None
            point = anchor if i % 2 else (anchor[0] + 100, anchor[1])
            row = measure(owner, pointer, 'move', point, anchor, i, 100)
            row.update(created_ms=(created - before) / 1e6, ready_ms=(armed - before) / 1e6)
            assert pointer._prepared_database is not None
            if preload:
                assert row['load_ms'] == 0
            startup.append(row['ready_ms'])
            first.append(row['paths_ms'][0]['first'])
            print(json.dumps(row), file=stream, flush=True)
            receiver.events.clear()
        finally:
            live.close()
    print(f'{count} new sessions, p50/p95 ms, ready {_summary(startup)}, first {_summary(first)}')


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires a Win32 message loop')
def test_window_timings(isolated_input_safety, tmp_path, monkeypatch):
    count = int(os.environ.get('SCREPH_BENCH_COUNT', '100'))
    actions = os.environ.get('SCREPH_BENCH_ACTIONS', 'move,click,drag').split(',')
    startups = actions in (['startup'], ['on_demand'])
    assert count > 0 and (count % 2 == 0 or startups)
    out = Path(os.environ.get('SCREPH_BENCH_OUTPUT', tmp_path / 'timing.jsonl'))
    left, top, width, height = next(m['rect'] for m in desktop.list_monitors() if m['is_primary'])
    assert (left, top) == (0, 0) and width >= 1200
    anchor = width // 2 - 500, height // 2
    receiver = Receiver(width, height, (anchor[0] + 100, anchor[1]))
    with out.open('x', encoding='utf-8') as stream, hidden_target(receiver) as (native, target):
        if startups:
            from screph_input.input_devices import track_preparation
            preload = actions == ['startup']
            if not preload:
                monkeypatch.setattr(track_preparation, 'start_track_preparation', lambda: None)
            state = random.getstate()
            try:
                _measure_first_moves(stream, receiver, native, target, anchor, count, preload=preload)
            finally:
                random.setstate(state)
            return
        pointer = WindowPointer(receiver, native, target)
        state = random.getstate()
        owner = TimedActions(emulator=pointer)
        try:
            cold = measure(owner, pointer, 'cold', anchor, anchor, 0, 100)
            print(json.dumps(cold), file=stream, flush=True)
            print(f'Cold call {cold["elapsed_ms"]:.1f} ms, output {out}', flush=True)
            for action in actions:
                for distance in ((100, 500, 1000) if action == 'move' else (100,)):
                    far = (anchor[0] + distance, anchor[1])
                    first, elapsed = [], []
                    for i in range(1, count + 1):
                        point = far if i % 2 or action == 'drag' else anchor
                        row = measure(owner, pointer, action, point, anchor, i, distance)
                        first.append(row['paths_ms'][0]['first'])
                        elapsed.append(row['elapsed_ms'])
                        print(json.dumps(row), file=stream, flush=True)
                        if i % 25 == 0 or i == count:
                            print(f'{action} {distance}px {i}/{count}', flush=True)
                    print(f'p50/p95 in ms, first {_summary(first)}, return {_summary(elapsed)}', flush=True)
        finally:
            random.setstate(state)
            owner.close()
