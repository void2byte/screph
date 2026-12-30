"""Caller-scoped straightening of a recorded track (submenu rows of an application)."""
import math

import pytest

from screph_input.input_devices import motion
from screph_input.mouse_tracks import MouseTrack


def _track():
    points = [(0, 0), (20, 15), (50, 22), (80, 12), (100, 0)]
    return MouseTrack(points=points, times=[i * 0.01 for i in range(len(points))]) \
        if 'times' in MouseTrack.__dataclass_fields__ else MouseTrack(points)


def _sideways(points):
    return max(abs(y) for _, y in points)


def test_straightness_shrinks_only_the_sideways_swing_and_keeps_the_end():
    try:
        track = _track()
    except TypeError:
        pytest.skip('MouseTrack constructor differs')
    plain = motion._transform_track_points(track, (200, 0))
    with motion.straightened_motion(0.9):
        assert motion.motion_straightness() == 0.9
        straight = motion._transform_track_points(track, (200, 0))
    assert motion.motion_straightness() == 0.0
    assert straight[-1] == plain[-1] == (200, 0)
    assert _sideways(straight) <= math.ceil(_sideways(plain) * 0.1) + 1 < _sideways(plain)
    assert [x for x, _ in straight] == [x for x, _ in plain]


def test_straightness_is_bounded():
    with pytest.raises(ValueError):
        with motion.straightened_motion(1.0):
            pass



def _recording(points):
    return MouseTrack(tuple(points), tuple(6 * i for i in range(len(points))))


def test_curvature_is_rotation_invariant_and_a_loop_cannot_be_straightened():
    forward = _recording(((5, 5), (25, 13), (55, 11), (105, 5)))
    rotated = _recording(tuple((-y, x) for x, y in forward.points))
    loop = _recording(((0, 0), (50, 5), (45, -5), (75, -4), (100, 0)))
    assert motion._track_geometry(forward.points) == motion._track_geometry(rotated.points) == (.08, True, True)
    assert motion._track_geometry(loop.points) == (.05, False, False)
    database = motion._prepare_track_database((loop, forward), 1.0)

    with motion.straightened_motion(.9, min_curvature=.04, max_curvature=.1, distance_jitter=0):
        prepared = database.select(100, motion._motion_profile())
        commands = motion._project_prepared_track(prepared, (200, 0))
    assert prepared.source is forward
    assert sum(dx for dx, _, _ in commands) == 200 and all(dx >= 0 for dx, _, _ in commands)
    assert sum(dy for _, dy, _ in commands) == 0


def test_indexed_band_uses_configurable_randomization_and_caches_distance_order(monkeypatch):
    tracks = tuple(_recording(((0, 0), (size // 2, size // 20), (size, 0)))
                   for size in (20, 40, 60, 80))
    database = motion._prepare_track_database(tracks, 1)
    choose = database.curvature_index.distance_band
    before = choose.cache_info()
    bounds = []
    monkeypatch.setattr(motion.random, 'uniform', lambda low, high: bounds.append((low, high)) or 0)
    monkeypatch.setattr(motion.random, 'randrange', lambda first, end: end - 1)
    with motion.straightened_motion(.85, max_curvature=.1, distance_jitter=.02, candidate_count=3):
        for _ in range(120):
            assert database.select(40, motion._motion_profile()).source is tracks[2]
    after = choose.cache_info()
    assert after.misses == before.misses + 1 and after.hits == before.hits + 119
    assert set(bounds) == {(-.02, .02)}


def test_missing_curvature_band_never_uses_an_ineligible_recording():
    track = _recording(((0, 0), (40, 18), (80, 0)))
    database = motion._prepare_track_database((track,), 1)
    with motion.straightened_motion(.8, max_curvature=.08):
        with pytest.raises(motion.InputEmulationError, match='requested curvature range'):
            database.select(80, motion._motion_profile())
    assert database.select(80, motion._motion_profile()).source is track


@pytest.mark.parametrize('parameters', [
    {'min_curvature': .2, 'max_curvature': .1},
    {'max_curvature': float('nan')},
    {'distance_jitter': 1},
    {'candidate_count': True},
])
def test_invalid_profile_does_not_change_the_current_motion_context(parameters):
    with motion.straightened_motion(.4):
        with pytest.raises(ValueError):
            with motion.straightened_motion(.85, **parameters):
                pass
        assert motion.motion_straightness() == .4
    assert motion.motion_straightness() == 0


def test_prepared_cache_restores_the_curvature_and_direction_without_reanalysis(monkeypatch):
    stored = {}
    monkeypatch.setattr(motion, '_prepared_cache_key', lambda *_: 'test-geometry')
    monkeypatch.setattr(motion.track_cache, 'write_entry', lambda kind, key, value: stored.update({(kind, key): value}))
    monkeypatch.setattr(motion.track_cache, 'read_entry', lambda kind, key: stored.get((kind, key)))
    track = _recording(((0, 0), (20, 5), (100, 0)))
    source = (track,)
    prepared = motion._prepare_track_database(source, 1)
    monkeypatch.setattr(motion, '_track_geometry', lambda *_: pytest.fail('track geometry was reanalyzed'))
    restored = motion._prepare_track_database(source, 1)
    assert restored.tracks == prepared.tracks
    with motion.straightened_motion(.85, min_curvature=.04, max_curvature=.06):
        assert restored.select(100, motion._motion_profile()).source is track
