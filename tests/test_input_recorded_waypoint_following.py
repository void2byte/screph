"""Physical plant simulations; no native input, device IO or DPI scale guesses."""
import math
import threading
import hashlib
import json

import pytest

from screph_input.input_devices import motion, relative_input, emergency
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from screph_input.input_devices.protocol import DIRECT_MOVE_MAX_STEP, FLAG_MOVE
from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket


START, DELTA = (-962, 688), (-594, -338)


class Plant(relative_input.RelativeInputEmulator):
    def __init__(self, monkeypatch, *, gain=1.0, delivery_delay=0.0, stuck=False,
                 fractional=False):
        super().__init__()
        self.now, self.gain, self.delivery_delay = 0.0, gain, delivery_delay
        self.position = list(map(float, START))
        self.pending, self.reports, self.observed = [], [], []
        self.fractional, self.residue = fractional, [-.75, -.75]
        self.quantized_reports = 0
        self.stuck, self.after_send, self.after_delivery = stuck, None, None
        monkeypatch.setattr(relative_input.time, 'perf_counter', lambda: self.now)
        monkeypatch.setattr(self, 'list_monitors', lambda: [{'id': 'test-display', 'rect': (-1920, 0, 0, 1080)}])

    def get_cursor_position(self):
        while self.pending and self.now >= self.pending[0][0]:
            _, dx, dy, gain = self.pending.pop(0)
            before = tuple(round(v) for v in self.position)
            self.previous_position = before
            for axis, delta in enumerate((dx, dy)):
                axis_gain = gain[axis] if isinstance(gain, tuple) else gain
                if self.fractional:
                    scaled = delta * axis_gain + self.residue[axis]
                    applied = math.trunc(scaled)
                    self.residue[axis] = scaled - applied
                    self.position[axis] += applied
                else:
                    self.position[axis] += delta * axis_gain
            if tuple(round(v) for v in self.position) == before:
                self.quantized_reports += 1
            if self.after_delivery:
                self.after_delivery()
        result = tuple(round(v) for v in self.position)
        self.observed.append(result)
        return result

    def _send_command(self, flag, *, x, y):
        self._check_cancelled()
        assert flag == FLAG_MOVE and not self.pending
        self.reports.append((self.now, x, y))
        if not self.stuck:
            gain = self.gain(self.position) if callable(self.gain) else self.gain
            self.pending.append((self.now + self.delivery_delay, x, y, gain))
        if self.after_send:
            self.after_send()
        self.now += .0075  # Measured feature ACK order of magnitude.

    def _wait(self, seconds):
        self._check_cancelled()
        self.now += seconds
        self._check_cancelled()


@pytest.mark.parametrize("start,step", [
    ((-100, 30), (5, -5)),
    ((-100, 1049), (5, 5)),
    ((-31, 400), (5, 4)),
    ((-1890, 400), (-5, 4)),
])
def test_full_reports_reach_the_screen_edge_without_triggering_interference(
        isolated_input_safety, monkeypatch, start, step):
    plant = Plant(monkeypatch)
    plant.position[:] = start
    rect = plant.list_monitors()[0]["rect"]
    plan = motion._constrain_commands([(*step, 4)] * 6, start, rects=(rect,))
    plant._send_movement_commands(plan, start)
    expected = tuple(value + 6 * delta for value, delta in zip(start, step))
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), expected)) <= 1
    assert all(3 <= dt <= 8 for _, _, dt in plan.commands)
    assert all(motion._contains(rect, pos) for pos in plant.observed)


def recorded_plan():
    track = next(t for t in sorted(motion._load_tracks(), key=lambda t: t.direct_distance)
                 if t.direct_distance >= math.hypot(*DELTA))
    points = motion._transform_track_points(track, DELTA)
    points[-1] = DELTA
    return motion._commands_from_points(points, track.times)


def waypoints(commands):
    x, y = START
    points = [(x, y)]
    for dx, dy, _delay in commands:
        x, y = x + dx, y + dy
        points.append((x, y))
    return points


def test_delivered_move_is_observed_after_scheduler_delay_without_resending(monkeypatch):
    plant = Plant(monkeypatch, gain=1.25)
    plant.now = relative_input.MOVE_SETTLE_TIMEOUT_SECONDS + .01
    plant.pending.append((0, 4, 4, 1.25))
    result = plant._observe_movement(START, 0, 10, (4, 4), (START[0]+4, START[1]+4))
    assert result == (START[0]+5, START[1]+5)
    assert plant.reports == []


def native04_plan():
    # The plan of a recorded live run, rebuilt from the bundled recording.
    track = motion._load_tracks()[21]
    points = motion._transform_track_points(track, DELTA)
    points[-1] = DELTA
    # Preserve the historical 6ms recording fixture even when the live
    # planner supports a faster dispatch floor.
    from screph_input.track_sampling import paced_samples
    samples = paced_samples(points, track.times, max_step=3, min_interval_ms=6)
    commands = [(b[0]-a[0], b[1]-a[1], after-before)
                for (a, before), (b, after) in zip(samples, samples[1:])]
    assert hashlib.sha256(json.dumps(commands, separators=(',', ':')).encode()).hexdigest() == 'f52c9801558d08fd9daf3ee4caef74aa757c7dbbc57e1ee5eac5a0308b4763bd'
    return commands


@pytest.mark.parametrize('gain', [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize('delayed', [False, True])
def test_actual_recorded_curve_reaches_physical_target_with_gain_and_delayed_feedback(monkeypatch, gain, delayed):
    commands = recorded_plan()
    plant = Plant(monkeypatch, gain=gain, delivery_delay=.014 if delayed else 0)
    target = tuple(a + b for a, b in zip(START, DELTA))
    monkeypatch.setattr(plant, 'initialize', lambda: True)
    monkeypatch.setattr(plant, '_validate_global_target', lambda _target: None)
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, '_commands_for_delta', lambda *_args: commands)
    assert plant.move_to(*target)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), target)) <= 1
    assert max(max(abs(x), abs(y)) for _t, x, y in plant.reports) <= 5
    assert all(b[0] - a[0] >= .003 - 1e-9 for a, b in zip(plant.reports, plant.reports[1:]))
    path = waypoints(commands)
    deviation = max(min(max(abs(p[0] - q[0]), abs(p[1] - q[1])) for q in path) for p in plant.observed)
    assert deviation <= 5  # Qualified gain2 peak; stricter than the 10px abort corridor.
    assert plant.now <= max(1, 3 * sum(c[2] for c in commands) / 1000 + .25) + .24


@pytest.mark.parametrize('track_index', [274, 188, 89, 451])
@pytest.mark.parametrize('gain', [1., 1.25, 2., (1., 2.)])
@pytest.mark.parametrize('corner_band', [1, 6, 64])
def test_actual_corner_start_crossing_is_verified_before_recorded_curve_resumes(monkeypatch, track_index, gain, corner_band):
    rects = [(-1922, -542, -2, 538), (-1920, 538, 0, 1618), (0, 0, 1920, 1080)]
    plant = Plant(monkeypatch, gain=gain)
    plant.position = [0, 1079]
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': rect} for rect in rects])
    monkeypatch.setattr(plant, 'list_monitors', lambda: [{'id': str(i), 'rect': rect} for i, rect in enumerate(rects)])
    monkeypatch.setattr(plant, 'initialize', lambda: True)
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, 'refresh_windows_mouse_tuning', lambda **_kw: None)
    plant._tracks = [motion._load_tracks()[track_index]]
    crossed = []

    def clip_corner():
        x, y = plant.position
        # Live05 also stopped three pixels above the corner. Exercise several
        # barrier sizes; none is asserted to be the actual Windows setting.
        if plant.previous_position[0] >= 0 and x < 0 and round(y) >= 1080 - corner_band:
            x, y = 0, min(y, 1079)
        plant.position[:] = min(
            [(min(max(x, left), right - 1), min(max(y, top), bottom - 1))
             for left, top, right, bottom in rects],
            key=lambda point: (point[0] - x)**2 + (point[1] - y)**2)
        if plant.previous_position[0] >= 0 and plant.position[0] < 0:
            crossed.append((plant.previous_position, tuple(plant.position), plant.reports[-1][1:]))

    plant.after_delivery = clip_corner
    assert plant.move_to(-1346, 1587)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), (-1346, 1587))) <= 1
    assert crossed and all(report[1] == 0 for _before, _after, report in crossed)
    assert max(max(abs(x), abs(y)) for _t, x, y in plant.reports) <= 5
    assert all(b[0] - a[0] >= .003 - 1e-9 for a, b in zip(plant.reports, plant.reports[1:]))


def test_gain_changes_at_monitor_boundary_without_relearning_or_reanchoring(monkeypatch):
    plant = Plant(monkeypatch, gain=lambda position: 1.0 if position[0] > -1150 else 1.25,
                  delivery_delay=.012)
    plant._send_movement_commands(recorded_plan(), START)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), (-1556, 350))) <= 1


@pytest.mark.parametrize('start,target', [((781, 682), (-1346, 1587)),
                                        ((0, 1079), (-1346, 1587)),
                                        ((-1346, 1587), (781, 682))])
@pytest.mark.parametrize('gain', [1., 2.])
def test_staggered_desktop_clipping_plant_reaches_target_without_repeating_reports(monkeypatch, start, target, gain):
    rects = [(-1920, 538, 0, 1618), (0, 0, 1920, 1080)]
    plant = Plant(monkeypatch, gain=gain)
    plant.position = list(start)
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': rect} for rect in rects])
    monkeypatch.setattr(plant, 'list_monitors', lambda: [{'id': str(i), 'rect': rect} for i, rect in enumerate(rects)])
    monkeypatch.setattr(plant, 'initialize', lambda: True)
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, '_validate_global_target', lambda _point: None)
    monkeypatch.setattr(plant, 'refresh_windows_mouse_tuning', lambda **_kw: None)
    plant._tracks = [max(motion._load_tracks(), key=lambda item: item.direct_distance)]

    def clip():
        x, y = plant.position
        plant.position[:] = min(
            [(min(max(x, left), right - 1), min(max(y, top), bottom - 1))
             for left, top, right, bottom in rects],
            key=lambda point: (point[0] - x)**2 + (point[1] - y)**2)

    plant.after_delivery = clip
    assert plant.move_to(*target)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), target)) <= 1


@pytest.mark.parametrize('failure', ['layout_before', 'layout_after', 'cancel', 'stuck'])
def test_transition_checkpoint_rejects_changed_layout_and_preserves_failstop(monkeypatch, failure):
    left, primary = (-1920, 538, 0, 1618), (0, 0, 1920, 1080)
    plant = Plant(monkeypatch, stuck=failure == 'stuck')
    plant.position = [2, 1076]
    layout = [left, primary]
    monkeypatch.setattr(plant, 'list_monitors', lambda: [{'id': str(i), 'rect': r} for i, r in enumerate(layout)])
    plan = motion.ScreenMotionPlan(
        ((0, 0, 6), (-3, 0, 6), (-2, 0, 6), (0, 0, 6)),
        (motion.MonitorTransition(1, 3, (2, 1076), (-3, 1076), primary, left),),
        tuple(layout))
    if failure == 'layout_before':
        layout.pop()
    elif failure == 'layout_after':
        plant.after_send = layout.pop
    elif failure == 'cancel':
        plant._cancel_event = threading.Event()
        plant.after_send = plant._cancel_event.set
    expected = InputCancelled if failure == 'cancel' else InputEmulationError
    match = 'cancelled' if failure == 'cancel' else 'did not respond' if failure == 'stuck' else 'layout changed'
    with pytest.raises(expected, match=match):
        plant._send_movement_commands(plan, (2, 1076))
    assert len(plant.reports) == (0 if failure == 'layout_before' else 1)
    assert all(y == 0 for _time, _x, y in plant.reports)


def test_same_monitor_plan_preserves_actual_dispatch_and_timing(monkeypatch):
    commands = tuple(recorded_plan())
    observed = []
    for planned in (False, True):
        plant = Plant(monkeypatch, gain=1.25, delivery_delay=.014, fractional=True)
        reports = (motion.ScreenMotionPlan(commands, (), ((-1920, 0, 0, 1080),))
                   if planned else commands)
        plant._send_movement_commands(reports, START)
        observed.append((plant.reports, plant.get_cursor_position(), plant.now))
    assert observed[0] == observed[1]


@pytest.mark.parametrize('delay', [0., .014])
def test_real_native04_recording_survives_fractional_reversal_quantization(monkeypatch, delay):
    plant = Plant(monkeypatch, gain=1.25, fractional=True, delivery_delay=delay)
    commands = native04_plan()
    monkeypatch.setattr(plant, 'initialize', lambda: True)
    monkeypatch.setattr(plant, '_validate_global_target', lambda _target: None)
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, '_commands_for_delta', lambda *_args: commands)
    assert plant.move_to(-1556, 350)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), (-1556, 350))) <= 1
    assert not plant.pending
    assert plant.now < max(1., 3 * sum(c[2] for c in commands) / 1000 + .25) + .24


def test_one_count_reversal_can_be_invisible_in_fractional_pointer_state(monkeypatch):
    plant = Plant(monkeypatch, gain=1.25, fractional=True)
    plant._send_command(FLAG_MOVE, x=0, y=1)
    assert plant.get_cursor_position() == START
    assert plant.quantized_reports == 1


def test_points_inside_one_pixel_tolerance_retain_time_without_unobservable_reports(monkeypatch):
    plant = Plant(monkeypatch, gain=1.25, fractional=True)
    plant._send_movement_commands([(0, 1, 8), (-1, 0, 8), (0, 0, 8)], START)
    assert plant.reports == []
    assert plant.now >= .024
    assert plant._wait_for_cursor((START[0] - 1, START[1] + 1), timeout=.12)


def test_small_recorded_steps_accumulate_until_a_visible_report_is_needed(monkeypatch):
    plant = Plant(monkeypatch, gain=1.25, fractional=True)
    plant._send_movement_commands([(0, 1, 8), (0, 1, 8)] + [(0, 0, 8)] * 8, START)
    assert [(x, y) for _t, x, y in plant.reports] == [(0, 2)]
    assert not plant.pending
    assert plant._wait_for_cursor((START[0], START[1] + 2), timeout=.12)


def test_stuck_pointer_on_fine_recorded_curve_aborts_after_first_needed_report(monkeypatch):
    plant = Plant(monkeypatch, stuck=True)
    with pytest.raises(InputEmulationError, match='did not respond'):
        plant._send_movement_commands([(1, 0, 8)] * 50, START)
    assert [(x, y) for _t, x, y in plant.reports] == [(2, 0)]
    assert plant.now <= .136 + 1e-9


def test_recorded_stationary_waypoints_keep_time_without_zero_move_reports(monkeypatch):
    plant = Plant(monkeypatch)
    plant._send_movement_commands([(0, 0, 8), (2, 0, 8), (0, 0, 8), (0, 0, 8)], START)
    assert [(x, y) for _t, x, y in plant.reports] == [(2, 0)]
    assert plant.now >= .032


def test_ack_without_cursor_response_aborts_after_one_report_without_resending(monkeypatch):
    plant = Plant(monkeypatch, stuck=True)
    with pytest.raises(InputEmulationError, match='did not respond') as failure:
        plant._send_movement_commands([(2, 0, 6)] * 50, START)
    assert len(plant.reports) == 1
    assert plant.now == pytest.approx(.126)
    assert 'before=(-962, 688), step=(2, 0), waypoint=(-960, 688), current=(-962, 688)' in str(failure.value)
    assert "('test-display', (-1920, 0, 0, 1080))" in str(failure.value)


def test_endpoint_correction_waits_for_cursor_delivery_before_another_report(monkeypatch):
    plant = Plant(monkeypatch, delivery_delay=.035)
    target = START[0] + 3, START[1]
    assert plant._finish_movement(target)
    assert len(plant.reports) == 2
    assert not plant.pending
    assert plant._cursor_is_close(plant.get_cursor_position(), target)


def test_endpoint_correction_never_repeats_an_unobserved_report(monkeypatch):
    plant = Plant(monkeypatch, stuck=True)
    with pytest.raises(InputEmulationError, match='did not respond'):
        plant._finish_movement((START[0] + 3, START[1]))
    assert len(plant.reports) == 1


def test_repeated_near_timeout_feedback_cannot_stretch_whole_track_indefinitely(monkeypatch):
    plant = Plant(monkeypatch, delivery_delay=.115)
    with pytest.raises(InputEmulationError, match='replay deadline'):
        plant._send_movement_commands([(1, 0, 6)] * 50, START)
    assert plant.now <= 1.15 + 1e-9  # max(1s, 3 * 300ms + 250ms).
    assert 1 < len(plant.reports) < 50


@pytest.mark.parametrize('when', ['planning', 'during_path'])
def test_external_drift_outside_corridor_aborts_without_chasing_cursor(monkeypatch, when):
    plant = Plant(monkeypatch)
    if when == 'planning':
        plant.position[0] += 100
    else:
        plant.after_delivery = lambda: plant.position.__setitem__(0, plant.position[0] + 100)
    with pytest.raises(InputEmulationError, match='diverged from recorded trajectory'):
        plant._send_movement_commands([(2, 0, 6)] * 20, START)
    assert len(plant.reports) == (0 if when == 'planning' else 1)


def test_final_ack_drift_is_checked_before_leaving_recorded_path(monkeypatch):
    plant = Plant(monkeypatch)
    plant.after_delivery = lambda: plant.position.__setitem__(0, plant.position[0] + 100)
    with pytest.raises(InputEmulationError, match='diverged from recorded trajectory'):
        plant._send_movement_commands([(2, 0, 6)], START)
    assert len(plant.reports) == 1


@pytest.mark.parametrize("gain", [1., 1.25, 2.])
def test_direct_reports_narrow_on_observed_scaling_without_retrying_a_move(monkeypatch, gain):
    plant = Plant(monkeypatch, gain=gain, fractional=gain > 1, delivery_delay=.012)
    plant.free_move_max_step = DIRECT_MOVE_MAX_STEP
    track = next(t for t in motion._load_tracks() if t.direct_distance >= math.hypot(*DELTA))
    plant._tracks = (track,)
    plant.set_mouse_speed_factor(1 / 10.4)
    monkeypatch.setattr(motion.desktop, 'list_monitors', plant.list_monitors)
    monkeypatch.setattr(plant, 'refresh_windows_mouse_tuning', lambda **_: None)
    plan = plant._commands_for_delta(DELTA, START)
    assert max(max(abs(x), abs(y)) for x, y, _ in plan.commands) > 5
    plant._send_movement_commands(plan, START)
    assert not plant.pending
    assert bool(plant.last_movement_diagnostic.get('narrowed_reports')) is (gain > 1)
    target = tuple(a + b for a, b in zip(START, DELTA))
    assert plant._finish_movement(target)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), target)) <= 1
    assert all(t2 - t1 >= .012 - 1e-9 for (t1, *_), (t2, *_) in zip(plant.reports, plant.reports[1:]))


def test_larger_direct_steps_do_not_expand_the_interference_corridor(monkeypatch, isolated_input_safety):
    plant = Plant(monkeypatch)
    plant.free_move_max_step = DIRECT_MOVE_MAX_STEP
    plant.after_delivery = lambda: plant.position.__setitem__(0, plant.position[0] + 11)
    with pytest.raises(InputEmulationError, match='diverged from recorded trajectory'):
        plant._send_movement_commands([(3, 0, 2), (9, 0, 2)], START)
    assert len(plant.reports) == 1 and isolated_input_safety.pause.requested.is_set()


@pytest.mark.parametrize('when', ['after_path', 'before_correction'])
def test_final_settling_and_corrections_cannot_chase_external_drift(monkeypatch, when):
    plant = Plant(monkeypatch)
    monkeypatch.setattr(plant, 'initialize', lambda: True)
    monkeypatch.setattr(plant, '_validate_global_target', lambda _target: None)
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, '_commands_for_delta', lambda *_args: [(2, 0, 6)])
    if when == 'after_path':
        replay = plant._send_movement_commands
        def drift(commands, start):
            replay(commands, start)
            plant.position[0] += 100
        monkeypatch.setattr(plant, '_send_movement_commands', drift)
    else:
        def drift(*_args, **_kw):
            plant.position[0] += 100
            return False
        monkeypatch.setattr(plant, '_wait_for_cursor', drift)
    with pytest.raises(InputEmulationError, match='diverged from recorded trajectory'):
        plant.move_to(START[0] + 2, START[1])
    assert len(plant.reports) == 1


@pytest.mark.parametrize('kind', ['cancel', 'panic'])
def test_cancellation_during_ack_never_dispatches_another_waypoint(monkeypatch, isolated_input_safety, kind):
    plant = Plant(monkeypatch)
    plant._cancel_event = threading.Event()
    plant.after_send = (plant._cancel_event.set if kind == 'cancel' else
                        lambda: isolated_input_safety.latch('test panic'))
    expected = InputCancelled if kind == 'cancel' else emergency.InputEmergencyStopped
    with pytest.raises(expected):
        plant._send_movement_commands([(2, 0, 6)] * 20, START)
    assert len(plant.reports) == 1


def drag_plant(monkeypatch, **kwargs):
    from screph_input.mouse_tracks import MouseTrack

    plant = Plant(monkeypatch, **kwargs)
    plant._tracks = [MouseTrack(((0, 0), (60, 18), (120, -12), (180, 0)),
                                (0, 1000, 2000, 3000))]
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, 'refresh_windows_mouse_tuning', lambda **_kw: None)
    monkeypatch.setattr(plant, 'list_monitors', lambda: [
        {'id': r'\\.\DISPLAY1', 'rect': (-1920, -8, 0, 1072)},
    ])
    return plant


@pytest.mark.parametrize('gain', [1., 1.25, 2.])
@pytest.mark.parametrize('delay', [0., .014])
def test_single_drag_curve_reuses_observed_waypoints_and_final_settle(monkeypatch, gain, delay):
    from dataclasses import FrozenInstanceError

    plant = drag_plant(monkeypatch, gain=gain, delivery_delay=delay)
    target = (START[0] + 180, START[1])
    path = plant.prepare_drag_path(*target, .7)
    assert path.start == START and path.end == target and not plant.reports
    assert isinstance(path.screen_plan.commands, tuple)
    with pytest.raises(FrozenInstanceError):
        path.end = START
    assert plant.replay_drag_path(path)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), target)) <= 1
    assert not plant.pending
    assert plant.now < 2.6  # Includes ACK time, final settling and any bounded residual.
    assert all(b[0] - a[0] >= .003 - 1e-9 for a, b in zip(plant.reports, plant.reports[1:]))


def test_drag_curve_validates_negative_monitor_gap_between_report_endpoints(monkeypatch):
    plant = drag_plant(monkeypatch)
    monkeypatch.setattr(plant, 'list_monitors', lambda: [
        {'id': r'\\.\DISPLAY1', 'rect': (-1920, -8, -900, 1072)},
        {'id': r'\\.\DISPLAY2', 'rect': (-899, -8, 0, 1072)},
    ])
    with pytest.raises(InputEmulationError, match='virtual-desktop gap'):
        plant.prepare_drag_path(START[0] + 180, START[1], .7)
    assert not plant.reports


def test_single_display_skips_seam_and_crossing_work_for_move_and_drag(monkeypatch):
    plant = drag_plant(monkeypatch)
    monitors = plant.list_monitors()
    calls = []

    def inventory():
        calls.append(None)
        return monitors

    def unexpected(*args, **kwargs):
        pytest.fail('A single display has no shared edges or crossings')

    monkeypatch.setattr(plant, 'list_monitors', inventory)
    monkeypatch.setattr(relative_input, '_shared_monitor', unexpected)
    for name in ('_shared_monitor', '_away_from_seams', '_screen_segment', '_deep_crossings'):
        monkeypatch.setattr(motion, name, unexpected)
    path = plant.prepare_drag_path(START[0] + 900, START[1], .7)
    assert len(calls) == 1
    plan = motion._constrain_commands(path.screen_plan.commands, START, rects=(monitors[0]['rect'],))
    assert plan == path.screen_plan
    assert not plant.reports


def test_cross_display_drag_uses_one_layout_and_rechecks_before_replay(monkeypatch):
    plant = drag_plant(monkeypatch)
    monitors = [{'id': 'left', 'rect': (-1920, 0, -900, 1080)},
                {'id': 'right', 'rect': (-900, 0, 0, 1080)}]
    calls = []

    def inventory():
        calls.append(None)
        return monitors

    monkeypatch.setattr(plant, 'list_monitors', inventory)
    path = plant.prepare_drag_path(START[0] + 180, START[1], .7)
    assert len(calls) == 1
    assert not path.screen_plan.transitions
    monitors.pop()
    with pytest.raises(InputEmulationError, match='layout changed'):
        plant.replay_drag_path(path)
    assert not plant.reports


def test_drag_cannot_use_another_monitor_when_one_is_selected(monkeypatch):
    plant = drag_plant(monkeypatch)
    plant._active_monitor_id = 'left'
    monkeypatch.setattr(plant, 'list_monitors', lambda: [
        {'id': 'left', 'rect': (-1920, 0, -900, 1080)},
        {'id': 'right', 'rect': (-900, 0, 0, 1080)}])
    with pytest.raises(InputEmulationError, match='outside the selected monitor'):
        plant.prepare_drag_path(START[0] + 180, START[1], .7)
    assert not plant.reports


def test_drag_keeps_the_selected_rectangle_on_overlapping_displays(monkeypatch):
    plant = drag_plant(monkeypatch)
    plant._active_monitor_id = 'selected'
    selected = (-1200, 0, 0, 695)
    monkeypatch.setattr(plant, 'list_monitors', lambda: [
        {'id': 'other', 'rect': (-1920, 0, 0, 1080)},
        {'id': 'selected', 'rect': selected}])
    path = plant.prepare_drag_path(START[0] + 180, START[1], .7)
    assert path.screen_plan.confined_monitor == selected
    assert all(motion._contains(selected, p) for p in waypoints(path.screen_plan.commands))


def test_drag_curve_follows_the_outer_edge_of_a_negative_coordinate_monitor(monkeypatch):
    plant = drag_plant(monkeypatch)
    monkeypatch.setattr(plant, 'list_monitors', lambda: [
        {'id': r'\\.\DISPLAY1', 'rect': (-1920, -8, 0, 695)},
    ])
    target = START[0] + 180, START[1]
    path = plant.prepare_drag_path(*target, .7)
    y = START[1]
    saved_y = []
    for _, dy, _ in path.screen_plan.commands:
        y += dy
        saved_y.append(y)
    assert max(saved_y) == 694
    assert y == target[1]
    assert path.screen_plan.confined_monitor == (-1920, -8, 0, 695)
    assert not plant.reports


@pytest.mark.parametrize('neighbor', [False, True])
def test_drag_near_the_top_edge_uses_the_same_projection_as_cursor_motion(monkeypatch, neighbor):
    from screph_input.mouse_tracks import MouseTrack

    plant = drag_plant(monkeypatch)
    start, target = (807, 8), (673, 550)
    plant.position[:] = start
    primary = (0, 0, 1920, 1080)
    monitors = [{'id': 'primary', 'rect': primary}]
    if neighbor:
        monitors.append({'id': 'upper', 'rect': (0, -1080, 1920, 0)})
    monkeypatch.setattr(plant, 'list_monitors', lambda: monitors)
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: monitors)
    plant._tracks = [MouseTrack(((0, 0), (-4, -12), (-24, 110), (-134, 542)), (0, 90, 300, 900))]
    delta = target[0] - start[0], target[1] - start[1]
    original = plant._commands_for_delta(delta, start, duration_seconds=.8)
    cursor_plan = motion._constrain_commands(original, start)
    path = plant.prepare_drag_path(*target, .8)

    assert path.start == start and path.end == target
    assert path.screen_plan.commands != tuple(original)
    assert path.screen_plan == cursor_plan
    assert cursor_plan.confined_monitor == primary
    assert not cursor_plan.transitions
    x, y = start
    for dx, dy, _ in path.screen_plan.commands:
        x, y = x + dx, y + dy
        assert 0 <= x < 1920 and 0 <= y < 1080
    assert (x, y) == target
    assert not plant.reports


def test_zero_duration_drag_is_fastest_paced_recording_without_burst(monkeypatch):
    plant = drag_plant(monkeypatch)
    path = plant.prepare_drag_path(START[0] + 180, START[1], 0)
    commands = path.screen_plan.commands
    assert commands and all(row[2] >= 3 - 1e-9 for row in commands)
    assert sum(row[2] for row in commands) == pytest.approx(108)
    assert all(max(abs(row[0]),abs(row[1]))<=5 for row in commands)
    assert sum(row[0] for row in commands) == 180
    assert any(row[1] > 0 for row in commands) and any(row[1] < 0 for row in commands)
    assert not plant.reports


def test_drag_start_drift_after_planning_cannot_reanchor_or_dispatch(monkeypatch):
    plant = drag_plant(monkeypatch)
    path = plant.prepare_drag_path(START[0] + 180, START[1], .7)
    plant.position[0] += 3
    with pytest.raises(InputEmulationError, match='before drag replay'):
        plant.replay_drag_path(path)
    assert not plant.reports


def test_waypoints_keep_off_a_shared_monitor_edge(monkeypatch):
    # The taskbar icon is 24 px above the primary monitor's top edge; the recorded approach
    # wobbled over the seam, the clamped waypoints ran along its last row and one count with Windows
    # gain carried the cursor back over it ("left recorded leg monitor")
    rects = [(0, 0, 1366, 768), (-458, -1080, 1462, 0)]
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': rect} for rect in rects])
    start, end = (826, 415), (600, -24)
    path = [(826, 415), (700, 200), (650, 20), (640, -2), (630, 3), (620, -1), (610, 2), (605, -12), end]
    sampled = [(b[0] - a[0], b[1] - a[1], 8.0) for a, b in zip(path, path[1:])]
    plan = motion._constrain_commands(sampled, start)
    x, y = start
    points = [start]
    for dx, dy, _delay in plan.commands:
        x, y = x + dx, y + dy
        points.append((x, y))
    assert points[-1] == end
    crossings = {t.first_command for t in plan.transitions} | {t.after_command for t in plan.transitions}
    near = [p for i, p in enumerate(points[:-1]) if -3 < p[1] < 3 and not any(abs(i - c) <= 1 for c in crossings)]
    assert not near
    assert len(plan.transitions) == 1             # a few pixels' wobble over the edge is not a crossing
