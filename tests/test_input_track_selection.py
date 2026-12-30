"""Offline selection of recorded mouse paths, including small personal sets."""

import random

import pytest

from screph_input.input_devices import motion, track_cache
from screph_input.mouse_tracks import MouseTrack


def _recording(*points):
    return MouseTrack(points, tuple(8 * i for i in range(len(points))))


def _select(database, distance=100):
    return database.select(distance, motion._motion_profile()).source


def test_ordinary_movements_sample_distinct_curves_even_at_identical_distances(monkeypatch):
    curves = tuple(_recording((0, 0), (50, y), (100, 0)) for y in range(-15, 16, 2))
    nearby = (_recording((0, 0), (80, 0)), _recording((0, 0), (120, 0)))
    outside = (_recording((0, 0), (79, 0)), _recording((0, 0), (121, 0)))
    database = motion._prepare_track_database(curves + nearby + outside, 1)
    monkeypatch.setattr(motion, 'random', random.Random(20261227))
    with motion.straightened_motion(0, duration_factor=.5):
        assert {_select(database) for _ in range(300)} == set(curves + nearby)


def test_ordinary_movements_keep_small_corrections_and_avoid_detours(monkeypatch):
    correction = _recording((0, 0), (65, 17), (63, 16), (100, 0))
    behind_start = _recording((0, 0), (-2, 0), (100, 0))
    sideways = _recording((0, 0), (50, 35), (100, 0))
    retreat = _recording((0, 0), (70, 5), (68, 4), (66, 3), (100, 0))
    overshoot = _recording((0, 0), (111, 3), (100, 0))
    tracks = (behind_start, sideways, retreat, overshoot, correction)
    database = motion._prepare_track_database(tracks, 1)
    monkeypatch.setattr(motion, 'random', random.Random(42))
    assert {_select(database) for _ in range(30)} == {correction}
    with motion.straightened_motion(0, min_curvature=.30, max_curvature=.4):
        assert _select(database) is sideways
    with motion.straightened_motion(0, distance_jitter=0):
        assert _select(database) is behind_start


@pytest.mark.parametrize(('distance', 'index'), [(5, 0), (50, 0), (80, 1), (250, 1)])
def test_sparse_personal_set_uses_nearest_recording_even_if_all_have_detours(distance, index):
    tracks = (_recording((0, 0), (10, 15), (30, 0)), _recording((0, 0), (-8, 0), (110, 0)))
    database = motion._prepare_track_database(tracks, 1)
    assert _select(database, distance) is tracks[index]


def test_isolated_straight_sample_does_not_displace_a_matching_personal_recording():
    short = _recording((0, 0), (1, 0))
    long = _recording((0, 0), (500, 205), (1000, 0))
    database = motion._prepare_track_database((short, long), .1)
    assert _select(database, 1000) is long


def test_ordinary_selection_skips_recorded_idle_time_without_editing_the_clock():
    delayed = MouseTrack(((0, 0), (1, 0), (1, 1), (2, 1), (100, 0)), (0, 8, 24, 240, 570))
    moving = MouseTrack(((0, 0), (1, 0), (2, 0), (100, 0)), (0, 8, 8, 338))
    database = motion._prepare_track_database((delayed, moving), 1)
    assert database.curvature_index.ordinary == (database.tracks[1],)
    assert _select(database) is moving
    with motion.straightened_motion(0, distance_jitter=0):
        assert _select(database) is delayed
    assert sum(dt for _, _, dt in database.tracks[0].reference_commands) == pytest.approx(570)


def test_binary_cache_preserves_selection_without_recomputing_geometry(monkeypatch, tmp_path):
    monkeypatch.setattr(track_cache, '_directory', lambda: tmp_path)
    monkeypatch.setattr(motion, '_prepared_cache_key', lambda *_: 'selection')
    tracks = (_recording((0, 0), (55, 30), (100, 0)), _recording((0, 0), (56, 6), (99, 0)))
    prepared = motion._prepare_track_database(tracks, 1)
    monkeypatch.setattr(motion, '_track_geometry', lambda *_: pytest.fail('geometry recomputed'))
    restored = motion._prepare_track_database(tracks, 1)
    assert restored.tracks == prepared.tracks
    assert _select(restored) is tracks[1]
