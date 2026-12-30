"""Reachable timed mouse paths on staggered physical monitor layouts."""
import pytest

from screph_input.input_devices import motion
from screph_input.input_devices.errors import InputEmulationError


RECTS = [(-1920, 538, 0, 1618), (0, 0, 1920, 1080)]


def points(commands, start):
    x, y = start
    result = [start]
    for dx, dy, delay in commands:
        assert max(abs(dx), abs(dy)) <= motion.HID_REPORT_MAX_MOVE_STEP and delay >= 2 - 1e-9
        steps = max(abs(dx), abs(dy))
        result.extend((x + round(dx * i / steps), y + round(dy * i / steps))
                      for i in range(1, steps + 1))
        x, y = x + dx, y + dy
    return result


@pytest.mark.parametrize('reverse', [False, True])
def test_staggered_corner_crosses_shared_edge_without_sampled_gap(monkeypatch, reverse):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': r} for r in RECTS])
    absolute = [(781, 682), (0, 1079), (-1, 1082), (-1346, 1587)]
    if reverse:
        absolute.reverse()
    start = absolute[0]
    relative = [(x - start[0], y - start[1]) for x, y in absolute]
    plan = motion._commands_on_screen(relative, (0, 1000, 1010, 2000), start)
    observed = points(plan.commands, start)
    assert observed[-1] == absolute[-1]
    assert all(any(motion._contains(rect, point) for rect in RECTS) for point in observed)
    assert plan.transitions and all(t.source[1] == t.destination[1] == 808 for t in plan.transitions)


def test_runtime_selected_long_recording_keeps_all_timed_samples_on_monitors(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': r} for r in RECTS])
    start, delta = (781, 682), (-2127, 905)
    track = max(motion._load_tracks(), key=lambda item: item.direct_distance)
    relative = motion._transform_track_points(track, delta)
    relative[-1] = delta
    plan = motion._commands_on_screen(relative, track.times, start, time_factor=1 / 2.6)
    observed = points(plan.commands, start)
    assert observed[-1] == (-1346, 1587)
    assert all(any(motion._contains(rect, point) for rect in RECTS) for point in observed)


def test_same_monitor_preserves_curve_and_timing(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': RECTS[1]}])
    relative, times = [(0, 0), (30, -10), (60, 0)], (0, 100, 200)
    plan = motion._commands_on_screen(relative, times, (100, 100), time_factor=.8)
    assert list(plan.commands) == motion._commands_from_points(relative, times, time_factor=.8)
    assert not plan.transitions


def test_acceleration_survives_monitor_projection_for_twelve_recordings(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': (0, 0, 4000, 4000)}])
    tracks = sorted(motion._load_tracks(), key=lambda track: track.direct_distance)
    tracks = [track for track in tracks if track.direct_distance >= 370]
    chosen = [tracks[index * (len(tracks) - 1) // 11] for index in range(12)]
    assert len({id(track) for track in chosen}) == 12
    for track in chosen:
        relative = motion._transform_track_points(track, (370, 0))
        relative[-1] = (370, 0)
        ordinary = motion._commands_on_screen(relative, track.times, (1800, 1800))
        fast = motion._commands_on_screen(relative, track.times, (1800, 1800), time_factor=.1923076923076923)
        expected = motion._commands_from_points(relative, track.times, time_factor=.1923076923076923)
        assert list(fast.commands) == expected
        assert sum(row[2] for row in fast.commands) < sum(row[2] for row in ordinary.commands)
        assert sum(row[0] for row in fast.commands) == 370
        assert sum(row[1] for row in fast.commands) == 0
        assert not fast.transitions


def test_disconnected_monitors_reject_during_planning(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [
        {'rect': (-20, 0, -1, 20)}, {'rect': (0, 0, 20, 20)}])
    with pytest.raises(InputEmulationError, match='disconnected monitors'):
        motion._commands_on_screen([(0, 0), (30, 0)], (0, 100), (-15, 10))


def test_seam_expansion_cannot_exceed_sample_bound_in_later_ordinary_segments(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [{'rect': r} for r in RECTS])
    monkeypatch.setattr(motion, 'MAX_PACED_SAMPLES', 4)
    with pytest.raises(InputEmulationError, match='too many paced samples'):
        motion._commands_on_screen([(0, 0), (-3, 3), (-3, 9), (-3, 12)],
                                   (0, 6, 18, 24), (1, 1078))


@pytest.mark.parametrize('rects', [[RECTS[1]], RECTS])
def test_target_lost_between_validation_and_planning_cannot_be_clipped(rects):
    with pytest.raises(InputEmulationError, match='destination outside physical monitor'):
        motion._constrain_commands([(3, 0, 5)], (1918, 100), rects=rects)


def test_no_monitor_inventory_does_not_invent_desktop_bounds(monkeypatch):
    monkeypatch.setattr(motion.desktop, 'list_monitors', lambda: [])
    with pytest.raises(InputEmulationError, match='No physical input monitors'):
        motion._commands_on_screen([(0, 0), (1, 1)], (0, 10), (0, 0))
