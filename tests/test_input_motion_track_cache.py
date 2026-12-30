import math
from bisect import bisect_left
from itertools import pairwise
from random import Random

import pytest

from screph_input.mouse_tracks import MouseTrack, save_mouse_tracks
from screph_input.input_devices import motion, relative_input
from screph_input.input_devices.errors import InputEmulationError
from tests.input_safety_test_support import isolated_input_safety, input_dispatch_ticket
from tests.test_input_recorded_waypoint_following import DELTA, START, Plant


def _track(size):
    return MouseTrack(tuple((x, 0) for x in range(size + 1)),
                      tuple(6 * x for x in range(size + 1)))


def test_all_tracks_are_prepared_once_per_source_and_factor(monkeypatch, tmp_path):
    tracks = [_track(60), _track(15), _track(30)]
    path = save_mouse_tracks(tmp_path / 'source.xml', tracks)
    original = path.read_bytes()
    compiled, loaded = [], []
    prepare = motion._prepare_track
    load = relative_input._load_tracks

    def compile_track(track, factor):
        compiled.append((track.direct_distance, factor))
        return prepare(track, factor)

    def load_tracks(path):
        loaded.append(path)
        return load(path)

    monkeypatch.setattr(motion, '_prepare_track', compile_track)
    monkeypatch.setattr(relative_input, '_load_tracks', load_tracks)
    monkeypatch.setattr(motion.random, 'uniform', lambda *_: 0)
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': (0, 0, 300, 300)}])
    emulator = relative_input.RelativeInputEmulator()
    monkeypatch.setattr(emulator, 'refresh_windows_mouse_tuning', lambda **_: None)
    config = {'mouse_tracks_file': str(path), 'mouse_move_duration': 0.5}
    emulator._apply_runtime_settings(config)
    database = emulator._prepared_database
    assert compiled == [(15, .5), (30, .5), (60, .5)]

    for distance in (8, 25, 75, 10):
        plan = emulator._commands_for_delta((distance, 0), (100, 100))
        assert sum(dx for dx, _, _ in plan.commands) == distance
    emulator._apply_runtime_settings({**config, 'typing_speed': 1.5})
    emulator._load_mouse_tracks()
    assert len(compiled) == 3 and loaded == [path]
    assert emulator._prepared_database is database

    emulator.set_mouse_speed_factor(.125)
    emulator.set_mouse_speed_factor(.125)
    assert compiled[3:] == [(15, .125), (30, .125), (60, .125)]
    assert emulator._prepared_database.source is database.source
    assert loaded == [path] and path.read_bytes() == original
    assert database.factor == .5

    save_mouse_tracks(path, [_track(45), _track(12)])
    emulator._apply_runtime_settings({**config, 'typing_speed': 1.5})
    assert compiled[6:] == [(12, .125), (45, .125)] and loaded == [path, path]
    path.write_text('invalid XML', encoding='utf-8')
    with pytest.raises(InputEmulationError):
        emulator._apply_runtime_settings(config)
    assert emulator._prepared_database is None


def test_motion_duration_scales_only_selected_move_and_drag_without_rebuilding(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': (0, 0, 300, 300)}])
    emulator = relative_input.RelativeInputEmulator()
    monkeypatch.setattr(emulator, 'refresh_windows_mouse_tuning', lambda **_: None)
    emulator._tracks = (_track(60),)
    emulator.set_mouse_speed_factor(.5)
    database = emulator._prepared_database
    monkeypatch.setattr(relative_input, '_prepare_track_database', lambda *_: pytest.fail('rebuilt track database'))

    def duration(drag=None):
        plan = emulator._commands_for_delta((60, 0), (100, 100), duration_seconds=drag)
        reports = plan.commands if drag is None else plan
        assert sum(dx for dx, _, _ in reports) == 60
        floor = 3 if drag is not None else 2
        assert all(delay >= floor and max(abs(x), abs(y)) <= motion.HID_REPORT_MAX_MOVE_STEP for x, y, delay in reports)
        return sum(row[2] for row in reports)

    assert (duration(), duration(.72)) == (180, 360)
    with motion.straightened_motion(0, duration_factor=.5):
        assert motion.current_motion()['duration_factor'] == .5
        assert (duration(), duration(.72)) == (90, 180)
        with pytest.raises(RuntimeError), motion.straightened_motion(0, duration_factor=2):
            assert duration() == 360
            raise RuntimeError
        assert duration() == 90
    assert motion.current_motion() is None
    assert (duration(), duration(.72)) == (180, 360)
    assert emulator._prepared_database is database and emulator._mouse_speed_factor == .5


@pytest.mark.parametrize('delta', [(32, 0), (120, -75), (16, 12)])
def test_projection_uses_cached_clock_and_checks_physical_steps(monkeypatch, delta):
    factor = 1 / 10.4
    # Include a sharp bend that becomes wider after projection.
    track = MouseTrack(((0, 0), (8, 0), (8, 8), (16, 8), (32, 0)), (0, 12, 24, 36, 60))
    prepared = motion._prepare_track(track, factor)
    monkeypatch.setattr(motion, 'paced_samples', lambda *_a, **_kw: pytest.fail('re-sampled source time'))
    reports = motion._project_prepared_track(prepared, delta)
    visited = [(0, 0)]
    for dx, dy, delay in reports:
        assert max(abs(dx), abs(dy)) <= motion.HID_REPORT_MAX_MOVE_STEP
        assert delay >= 2
        x, y = visited[-1]
        visited.append((x + dx, y + dy))
    assert visited[-1] == delta
    for x, y in motion._transform_track_points(track, delta):
        assert any(math.dist((x, y), point) <= 5 for point in visited)


def test_qualified_projection_replays_precomputed_acceleration_without_regrouping(monkeypatch):
    track = _track(60)
    normal = motion._prepare_track(track, 1.0)
    fast = motion._prepare_track(track, .2)
    monkeypatch.setattr(motion, '_accelerated_groups',
                        lambda *_: pytest.fail('qualified cached reports were regrouped'))
    ordinary = motion._project_prepared_track(normal, (60, 0))
    accelerated = motion._project_prepared_track(fast, (60, 0))
    assert sum(delay for _, _, delay in accelerated) == pytest.approx(
        sum(delay for _, _, delay in ordinary) * .2)
    assert len(accelerated) < len(ordinary)


@pytest.mark.parametrize('factor', [1 / 5.2, 1 / 10.4])
def test_cached_projection_keeps_fast_report_count_on_lab_geometry(factor):
    points = [(960, 540), (192, 108), (1728, 108), (1728, 972), (192, 972),
              (960, 540), (960, 108), (1728, 540), (960, 972), (192, 540),
              (640, 360), (1280, 720), (192, 108)]
    database = motion._prepare_track_database(tuple(motion._load_tracks()), factor)
    for index, (start, end) in enumerate(pairwise(points)):
        delta = end[0] - start[0], end[1] - start[1]
        distance = math.hypot(*delta) * (1 + Random(20261104 + index).uniform(-.05, .05))
        selection = min(bisect_left(database.distances, distance), len(database.tracks) - 1)
        track = database.tracks[selection]
        projected = motion._transform_track_points(track.source, delta)
        projected[-1] = delta
        expected = motion._commands_from_points(projected, track.source.times, time_factor=factor,
                                               recorded_clock=track.source.recorded_clock)
        actual = motion._project_prepared_track(track, delta)
        assert len(actual) == len(expected)
        assert [(dx, dy) for dx, dy, _ in actual] == [(dx, dy) for dx, dy, _ in expected]
        assert [delay for _, _, delay in actual] == pytest.approx([delay for _, _, delay in expected])


@pytest.mark.parametrize('gain', [1.25, 2.0])
def test_cached_fast_curve_with_delayed_fractional_cursor_feedback(monkeypatch, gain):
    plant = Plant(monkeypatch, gain=gain, delivery_delay=.014, fractional=True)
    track = min(motion._load_tracks(), key=lambda item: abs(item.direct_distance - 400))
    plant._tracks = (track,)
    plant.set_mouse_speed_factor(1 / 10.4)
    monkeypatch.setattr(motion.desktop, 'list_monitors', plant.list_monitors)
    monkeypatch.setattr(plant, 'initialize', lambda: True)
    monkeypatch.setattr(plant, '_prepare_windows_movement', lambda: None)
    monkeypatch.setattr(plant, 'refresh_windows_mouse_tuning', lambda **_: None)
    target = tuple(a + b for a, b in zip(START, DELTA))
    assert plant.move_to(*target)
    assert max(abs(a - b) for a, b in zip(plant.get_cursor_position(), target)) <= 1
    assert not plant.pending
    assert all(max(abs(dx), abs(dy)) <= 5 for _, dx, dy in plant.reports)
    assert all(after[0] - before[0] >= .003 - 1e-9
               for before, after in zip(plant.reports, plant.reports[1:]))
