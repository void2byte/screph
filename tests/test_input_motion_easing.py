"""Timing envelopes of accelerated recorded paths, before any device I/O."""

from itertools import accumulate
import math

import pytest

from screph_input.input_devices import motion, protocol
from screph_input.mouse_tracks import MouseTrack


def _progress(commands, fraction):
    remaining = fraction * sum(dt for _, _, dt in commands)
    position = 0.0
    for dx, _, dt in commands:
        if remaining <= dt:
            return position + dx * remaining / dt
        position += dx
        remaining -= dt
    return position


def _check_path(commands, delta, max_step=5):
    assert tuple(sum(c[i] for c in commands) for i in (0, 1)) == delta
    for dx, dy, dt in commands:
        assert 2 <= dt <= 8
        assert max(abs(dx), abs(dy)) <= max_step


@pytest.mark.parametrize("limit", [protocol.HID_REPORT_MAX_MOVE_STEP, protocol.DIRECT_MOVE_MAX_STEP])
@pytest.mark.parametrize("leading,trailing", [(20, 20), (10, 30), (30, 10)])
def test_saturated_run_keeps_the_recordings_own_lead_and_braking(leading, trailing, limit):
    steps = [1] * leading + [3] * 100 + [1] * trailing
    points = [(x, 0) for x in accumulate(steps, initial=0)]
    times = tuple(i * 7 for i in range(len(points)))
    commands = motion._commands_from_points(points, times, time_factor=1 / 10.4, max_step=limit)
    _check_path(commands, (340, 0), limit)
    # Even though the requested 94 ms cannot fit, keep the same phase at
    # both changes of speed, to within one report in each direction.
    assert sum(c[2] for c in commands) < 300
    assert _progress(commands, leading / len(steps)) == pytest.approx(leading, abs=5)
    assert _progress(commands, 1 - trailing / len(steps)) == pytest.approx(340 - trailing, abs=5)


@pytest.mark.parametrize("limit", [protocol.HID_REPORT_MAX_MOVE_STEP, protocol.DIRECT_MOVE_MAX_STEP])
def test_rotation_keeps_the_clock_within_one_percent_on_a_dense_straight_path(limit):
    points = tuple((3 * i, 0) for i in range(201))
    times = tuple(i * 6 for i in range(201))
    track = MouseTrack(points, times)
    prepared = motion._prepare_track(track, 1 / 10.4)
    durations = []
    for delta in [(600, 0), (480, 360), (-360, 480), (0, -600)]:
        commands = motion._project_prepared_track(prepared, delta, max_step=limit)
        _check_path(commands, delta, limit)
        durations.append(sum(c[2] for c in commands))
    assert max(durations) <= 1.01 * min(durations)


def test_direct_step_opens_only_on_long_runs_and_closes_at_the_target():
    points = tuple((3 * i, 0) for i in range(201))
    times = tuple(i * 6 for i in range(201))
    track = motion._prepare_track(MouseTrack(points, times), 1 / 10.4)
    hid = motion._project_prepared_track(track, (600, 0))
    direct = motion._project_prepared_track(track, (600, 0), max_step=protocol.DIRECT_MOVE_MAX_STEP)
    _check_path(hid, (600, 0))
    _check_path(direct, (600, 0), 9)
    for path, limit in ((hid, 5), (direct, 9)):
        assert path[0][0] <= 3 and path[-1][0] <= 3
        assert max(dx for dx, _, _ in path) == limit
        assert min(dt for _, _, dt in path) < 3
    assert sum(c[2] for c in direct) < sum(c[2] for c in hid) < 300
    assert list(direct) == motion._commands_from_points(points, times, time_factor=1 / 10.4, max_step=9)
    short = motion._project_prepared_track(track, (100, 0), max_step=9)
    _check_path(short, (100, 0))


def test_direct_cap_cannot_change_a_held_path_or_cut_a_turn():
    points = [(0, 0), (200, 0), (200, 200)]
    times = (0, 400, 800)
    direct = motion._commands_from_points(points, times, time_factor=.1, max_step=9)
    assert all(not x or not y for x, y, _ in direct)
    assert max(x for x, y, dt in direct) > 5
    for factor in (.1, .7, 1, 1.5):
        held = motion._commands_from_points(points, times, time_factor=factor, explicit_drag=True)
        assert held == motion._commands_from_points(points, times, time_factor=factor, explicit_drag=True, max_step=9)
        assert all(dt >= 3 - 1e-9 and max(abs(x), abs(y)) <= 5 for x, y, dt in held)


@pytest.mark.parametrize("limit", [protocol.HID_REPORT_MAX_MOVE_STEP, protocol.DIRECT_MOVE_MAX_STEP])
def test_saturated_nonuniform_track_still_responds_to_the_requested_speed(limit):
    steps = [1] * 50 + [3] * 150 + [1] * 100
    points = [(x, 0) for x in accumulate(steps, initial=0)]
    times = tuple(i * 6 for i in range(len(points)))
    durations = []
    for speed in (5.2, 10.4, 20.8):
        commands = motion._commands_from_points(points, times, time_factor=1 / speed, max_step=limit)
        _check_path(commands, (600, 0), limit)
        durations.append(sum(dt for _, _, dt in commands))
    assert durations[0] > durations[1] > durations[2]


@pytest.mark.parametrize("factor", [.2, .8, .99])
def test_acceleration_cannot_slow_down_a_diagonal_already_at_the_sampling_limit(factor):
    points = [(3 * i, 3 * i) for i in range(11)]
    times = tuple(3 * i for i in range(len(points)))
    commands = motion._commands_from_points(points, times, time_factor=factor)
    _check_path(commands, (30, 30))
    assert sum(c[2] for c in commands) <= times[-1] + 1e-9


def test_uncached_and_prepared_clock_agree_for_dense_and_stationary_segments():
    points = ((0, 0), (3, 0), (6, 0), (6, 0), (6, 3), (6, 6), (6, 9))
    times = (0, 6, 12, 300, 306, 312, 318)
    track = MouseTrack(points, times)
    for factor in (.1, .4, .75, 1):
        prepared = motion._prepare_track(track, factor)
        commands = motion._commands_from_points(list(points), times, time_factor=factor)
        _check_path(commands, (6, 9))
        assert list(prepared.reference_commands) == commands
        assert math.fsum(dt for dx, dy, dt in commands if not dx and not dy) >= 288 * factor - 14


def test_original_clock_changes_only_long_free_motion_and_preserves_budget():
    points = tuple((3 * i, 0) for i in range(201))
    times = tuple(i * 6 for i in range(201))
    anchors = ((40, 260), (160, 440), (200, 820))
    plain = motion._prepare_track(MouseTrack(points, times), 1 / 10.4)
    measured = motion._prepare_track(MouseTrack(points, times, recorded_clock=anchors), 1 / 10.4)
    for limit in [5, 9]:
        def commands(track, length):
            return motion._project_prepared_track(track, (length, 0), max_step=limit)
        assert commands(plain, 100) == commands(measured, 100)
        normal, actual = commands(plain, 600), commands(measured, 600)
        _check_path(actual, (600, 0), limit)
        assert sum(t for x, y, t in actual) == pytest.approx(sum(t for x, y, t in normal))
        assert _progress(actual, .9) > _progress(normal, .9)
        options = dict(time_factor=1 / 10.4, explicit_drag=True, max_step=limit)
        assert motion._commands_from_points(points, times, **options) == motion._commands_from_points(
            points, times, recorded_clock=anchors, **options)


def test_sampled_library_preserves_the_measured_clock():
    tracks = motion._load_tracks()
    assert len(tracks) == 452
    assert sum(t.recorded_clock[-1][1] for t in tracks) == 473945
    for t in tracks:
        indices = [0, *(i for i, _ in t.recorded_clock)]
        raw = [t.points[i] for i in indices]
        times = [0, *(stamp for _, stamp in t.recorded_clock)]
        assert tuple(p for p, _ in motion.paced_samples(raw, times)) == t.points
