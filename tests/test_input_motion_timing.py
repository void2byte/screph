"""Motion regressions from the Arduino hardware qualification."""
import threading

import pytest

from screph_input.mouse_tracks import TrackRecorder
from screph_input.track_sampling import paced_samples
from screph_input.input_devices import motion, relative_input, windows_mouse_settings as windows
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from screph_input.input_devices.relative_input import RelativeInputEmulator
from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket


class Clock:
    now = 0.0

    def wait(self, delay):
        self.now += delay


def test_mouse_duration_factor_below_point_one_is_not_silently_clamped():
    emulator = RelativeInputEmulator()
    emulator.set_mouse_speed_factor(1 / 10.4)
    assert emulator._mouse_speed_factor == pytest.approx(1 / 10.4)


def test_speed_doubles_already_paced_dense_motion_without_a_report_burst():
    points=[(i,0) for i in range(101)]
    times=tuple(i*6 for i in range(101))
    normal=motion._commands_from_points(points,times,time_factor=.5)
    faster=motion._commands_from_points(points,times,time_factor=.25)
    assert sum(c[2] for c in faster)==pytest.approx(sum(c[2] for c in normal)/2)
    assert sum(c[0] for c in faster)==100
    assert all(max(abs(x),abs(y))<=5 and delay>=2 for x,y,delay in faster)


def test_accelerated_motion_retains_sharp_corner_and_endpoint():
    points=[(0,0),(3,0),(3,3),(0,3),(0,0)]
    commands=motion._commands_from_points(points,(0,6,12,18,24),time_factor=.1)
    x=y=0;visited=[]
    for dx,dy,delay in commands:
        x+=dx;y+=dy;visited.append((x,y))
        assert delay>=2
    assert visited==points[1:]


def test_duplicate_ticks_and_sparse_positions_never_make_a_burst():
    commands = motion._commands_from_points([(0, 0), (4, 1), (45, 10), (180, 40)], (0, 12, 12, 24))
    assert (sum(c[0] for c in commands), sum(c[1] for c in commands)) == (180, 40)
    assert all(max(abs(x), abs(y)) <= 3 and delay >= 3 for x, y, delay in commands)
    assert sum(c[2] for c in commands) >= 180  # 60 physical steps still require at least 180 ms.


def test_recorded_pause_is_kept_and_backwards_time_is_rejected():
    commands = motion._commands_from_points([(0, 0), (0, 0), (3, 0)], (0, 300, 320))
    assert sum(c[2] for c in commands) == pytest.approx(320)
    assert sum(c[2] for c in commands[:38]) == pytest.approx(300)
    with pytest.raises(InputEmulationError, match='backwards'):
        motion._commands_from_points([(0, 0), (1, 0), (2, 0)], (0, 20, 10))


def test_repaired_bundled_tracks_have_no_time_or_pixel_discontinuities():
    tracks = motion._load_tracks()
    assert tracks
    intervals = set()
    for track in tracks:
        intervals.update(b - a for a, b in zip(track.times, track.times[1:]))
        assert all(max(abs(b[0] - a[0]), abs(b[1] - a[1])) <= 3
                   for a, b in zip(track.points, track.points[1:]))
        # Repairing or replaying an already paced track must not slow it again.
        samples = paced_samples(track.points, track.times)
        assert tuple(point for point, _ in samples) == track.points
        assert tuple(stamp for _, stamp in samples) == track.times
    # A range check alone would miss a second repair that stretches every short interval.
    assert min(intervals) == 3 and max(intervals) <= 8


def test_extreme_track_cannot_expand_into_unbounded_command_allocation():
    with pytest.raises(InputEmulationError, match='too many paced samples'):
        motion._commands_from_points([(0, 0), (2**31 - 1, 0)], (0, 10))


def test_recorder_keeps_one_position_per_tick_without_losing_initial_anchor():
    clock = Clock()
    recorder = TrackRecorder(lambda: clock.now)
    recorder.begin((0, 0))
    recorder.sample((2, 0))
    clock.now = .010
    recorder.sample((5, 0))
    recorder.sample((7, 0))
    clock.now = .020
    track = recorder.finish((10, 0), (8, -2, 4, 4))
    assert track.points == ((0, 0), (7, 0), (10, 0))
    assert track.times == (0, 10, 20)


@pytest.mark.parametrize("delay_ms,floor", [(20, .003), (2, .002)])
def test_dispatch_waits_before_each_step_and_never_catches_up_with_a_burst(monkeypatch, delay_ms, floor):
    clock, sent, position = Clock(), [], [0, 0]
    emulator = RelativeInputEmulator()
    monkeypatch.setattr(relative_input.time, 'perf_counter', lambda: clock.now)
    monkeypatch.setattr(emulator, '_wait', clock.wait)
    monkeypatch.setattr(emulator, 'get_cursor_position', lambda: tuple(position))

    def send(*args, **kwargs):
        sent.append(clock.now)
        position[0] += kwargs['x']
        position[1] += kwargs['y']
        if len(sent) == 2:
            clock.now += .1  # A delayed ACK must not compress later steps.

    monkeypatch.setattr(emulator, '_send_command', send)
    emulator._send_movement_commands([(3, 0, delay_ms)] * 4, (0, 0))
    assert sent[:2] == pytest.approx([delay_ms / 1000, delay_ms / 500])
    assert len(sent) == 4 and sent[-1] - sent[-2] == pytest.approx(floor)
    assert all(b-a >= floor-1e-9 for a, b in zip(sent, sent[1:]))


def test_safety_wait_uses_precise_deadline_without_tick_or_event_quantization(monkeypatch):
    from screph_input.input_devices import emergency
    clock, slices = Clock(), []
    owner = emergency.InputSafetyCoordinator()
    monkeypatch.setattr(emergency.time, 'perf_counter', lambda: clock.now)
    monkeypatch.setattr(emergency.time, 'monotonic', lambda: 0.0)  # Frozen 15.6 ms tick.
    monkeypatch.setattr(owner._wake, 'wait', lambda *_: pytest.fail('Coarse Event.wait must not pace motion'))

    def sleep(seconds):
        slices.append(seconds)
        clock.wait(seconds)

    monkeypatch.setattr(emergency.time, 'sleep', sleep)
    for _ in range(50):
        owner.wait(.006)
    assert clock.now == pytest.approx(.300)
    assert max(slices) <= .005
    assert min(slices) > 0  # No busy spin.


@pytest.mark.parametrize('kind', ['cancel', 'panic'])
def test_precise_wait_checks_revocation_at_next_bounded_slice(monkeypatch, kind):
    from screph_input.input_devices import emergency
    clock, slices, cancelled = Clock(), [], threading.Event()
    owner = emergency.InputSafetyCoordinator()
    monkeypatch.setattr(emergency.time, 'perf_counter', lambda: clock.now)

    def sleep(seconds):
        slices.append(seconds)
        clock.wait(seconds)
        cancelled.set() if kind == 'cancel' else owner.latch('test panic')

    monkeypatch.setattr(emergency.time, 'sleep', sleep)
    expected = InputCancelled if kind == 'cancel' else emergency.InputEmergencyStopped
    with pytest.raises(expected):
        owner.wait(1, cancel_event=cancelled)
    assert slices == [.005] and clock.now == .005


def test_cursor_must_remain_still_in_target_until_delivery_has_settled(monkeypatch):
    clock = Clock()
    emulator = RelativeInputEmulator()
    monkeypatch.setattr(relative_input.time, 'perf_counter', lambda: clock.now)
    monkeypatch.setattr(emulator, '_wait', clock.wait)
    monkeypatch.setattr(emulator, 'get_cursor_position', lambda: (100, 100) if clock.now < .02 else (107, 100))
    assert not emulator._wait_for_cursor((100, 100), timeout=.12, raise_on_timeout=False)
    clock.now = 0
    monkeypatch.setattr(emulator, 'get_cursor_position', lambda: (100, 100))
    assert emulator._wait_for_cursor((100, 100), timeout=.12)
    assert clock.now >= .04


@pytest.mark.parametrize('offset', [0, 1, 2])
def test_already_at_target_does_not_prepare_windows_pointer(monkeypatch, offset):
    emulator, calls, position = RelativeInputEmulator(), [], [100 + offset, 100]
    monkeypatch.setattr(emulator, 'initialize', lambda: calls.append('initialize'))
    monkeypatch.setattr(emulator, '_validate_global_target', lambda target: calls.append(('validate', target)))
    monkeypatch.setattr(emulator, 'get_cursor_position', lambda: tuple(position))

    def prepare():
        calls.append('prepare')
        position[:] = [110, 100]  # Real movement must use the post-preparation position.

    monkeypatch.setattr(emulator, '_prepare_windows_movement', prepare)
    monkeypatch.setattr(emulator, '_commands_for_delta', lambda delta, start: calls.append((delta, start)) or [])
    monkeypatch.setattr(emulator, '_send_movement_commands', lambda *_: calls.append('move'))
    monkeypatch.setattr(emulator, '_finish_movement', lambda _: True)
    assert emulator.move_to(100, 100)
    assert calls[:2] == ['initialize', ('validate', (100, 100))]
    assert calls[2:] == ([] if offset <= 1 else ['prepare', ((-10, 0), (110, 100)), 'move'])


@pytest.mark.parametrize('blocked', ['target', 'cancel'])
def test_already_at_target_keeps_validation_and_cancellation(monkeypatch, blocked):
    emulator, event = RelativeInputEmulator(), threading.Event()
    emulator._cancel_event = event
    monkeypatch.setattr(emulator, 'initialize', lambda: True)

    def validate(_target):
        if blocked == 'target':
            raise InputEmulationError('Unavailable selected monitor')

    def cursor():
        event.set()
        return (100, 100)

    monkeypatch.setattr(emulator, '_validate_global_target', validate)
    monkeypatch.setattr(emulator, 'get_cursor_position', cursor)
    monkeypatch.setattr(emulator, '_prepare_windows_movement', lambda: pytest.fail('Must not prepare pointer'))
    with pytest.raises(InputEmulationError if blocked == 'target' else InputCancelled):
        emulator.move_to(100, 100)


def test_residual_correction_is_paced_and_verified(monkeypatch):
    clock, position, correction = Clock(), [0, 0], []
    emulator = RelativeInputEmulator()
    monkeypatch.setattr(relative_input.time, 'perf_counter', lambda: clock.now)
    monkeypatch.setattr(emulator, '_wait', clock.wait)
    monkeypatch.setattr(emulator, 'initialize', lambda: True)
    monkeypatch.setattr(emulator, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(emulator, '_validate_global_target', lambda _: None)
    monkeypatch.setattr(emulator, 'get_cursor_position', lambda: tuple(position))
    monkeypatch.setattr(emulator, '_commands_for_delta', lambda *_: [])
    monkeypatch.setattr(emulator, '_send_movement_commands', lambda _, _start: position.__setitem__(slice(None), [94, 94]))

    def send(_flag, x, y):
        correction.append((clock.now, x, y))
        position[0] += x
        position[1] += y

    monkeypatch.setattr(emulator, '_send_command', send)
    assert emulator.move_to(100, 100)
    assert max(abs(100 - value) for value in position) <= 1
    assert all(max(abs(x), abs(y)) <= 1 for _, x, y in correction)
    assert all(b[0]-a[0] >= .01-1e-9 for a, b in zip(correction, correction[1:]))
    assert clock.now - correction[-1][0] >= .04


def test_cancelled_motion_sends_no_later_commands(monkeypatch):
    emulator, event, sent = RelativeInputEmulator(), threading.Event(), []
    emulator._cancel_event = event
    monkeypatch.setattr(emulator, 'get_cursor_position', lambda: (0, 0))
    monkeypatch.setattr(emulator, '_send_command', lambda *a, **kw: (sent.append(kw), event.set()))
    with pytest.raises(InputCancelled):
        emulator._send_movement_commands([(2, 0, 6)] * 20, (0, 0))
    assert len(sent) == 1


@pytest.mark.parametrize('initial, final, writes, fails', [(False, False, 0, False), (True, False, 1, False), (True, True, 1, True)])
def test_epp_preparation_reads_back_and_fails_closed(monkeypatch, initial, final, writes, fails):
    from types import SimpleNamespace
    states = iter([SimpleNamespace(acceleration_enabled=initial), SimpleNamespace(acceleration_enabled=final)])
    calls = []
    monkeypatch.setattr(windows, 'read_current_settings', lambda: next(states))
    monkeypatch.setattr(windows, 'set_mouse_thresholds', lambda *args: calls.append(args))
    if fails:
        with pytest.raises(windows.WindowsMouseSettingsError, match='blocked'):
            windows.ensure_pointer_acceleration_disabled()
    else:
        assert not windows.ensure_pointer_acceleration_disabled().acceleration_enabled
    assert calls == [(0, 0, 0)] * writes
