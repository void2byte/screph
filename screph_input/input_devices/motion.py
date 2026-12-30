"""Relative mouse trajectory planning; no device handles or GUI state."""

from __future__ import annotations

import math
import random
import sys
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import Path
from screph_input.mouse_tracks import MouseTrack, MouseTrackError
from screph_input import track_sampling as _sampling
from screph_input.track_sampling import MAX_PACED_INTERVAL_MS, MAX_PACED_SAMPLES, paced_samples
from screph_input.track_paths import bundled_tracks_path
from .errors import InputEmulationError
from screph_input.input_devices import desktop, protocol as _protocol, track_cache
from .protocol import (
    MOVE_PRECISION_PX,
    MOTION_MAX_STEP,
    MOTION_MIN_INTERVAL_SECONDS,
    FREE_MOVE_MIN_INTERVAL_SECONDS,
    HID_REPORT_MAX_MOVE_STEP,
    DIRECT_MOVE_MAX_STEP,
)

_MINIMUM_MS = MOTION_MIN_INTERVAL_SECONDS * 1000
_FREE_MS = FREE_MOVE_MIN_INTERVAL_SECONDS * 1000
_MAX_GROUP_SAMPLES = 64
_STEPS_PER_CHORD = 24
# Prefer recordings that leave the arrival tolerance within six sampling ticks.
_START_WINDOW_MS = 6 * MAX_PACED_INTERVAL_MS
# A small set is prepared faster than a cache entry is read.
_PREPARED_CACHE_MIN_POINTS = 10_000


@dataclass(frozen=True)
class _PreparedTrack:
    source: MouseTrack
    points: tuple[tuple[int, int], ...]
    timing: tuple[tuple[float, int, float], ...]
    minimum_sample_delay: float
    reference_delta: tuple[int, int]
    reference_commands: tuple[tuple[int, int, float], ...] | None
    curvature: float
    forward: bool
    ordinary: bool


def _track_geometry(points: tuple[tuple[int, int], ...]) -> tuple[float, bool, bool]:
    """Measure curvature, monotone progress and suitability for ordinary movements."""
    start_x, start_y = points[0]
    dx, dy = points[-1][0] - start_x, points[-1][1] - start_y
    length_squared = dx * dx + dy * dy
    if not length_squared:
        return math.inf, False, False
    # Allow corrections of up to 3% of the chord, but only 0.3% behind
    # the start. The dot product below is measured in squared chord units.
    start_limit, retreat_limit = -0.003 * length_squared, 0.03 * length_squared
    farthest = previous = peak = 0
    forward = ordinary = True
    for px, py in points:
        x, y = px - start_x, py - start_y
        along = x * dx + y * dy
        if along < previous:
            forward = False
            if along < start_limit or peak - along > retreat_limit:
                ordinary = False
        if along > peak:
            peak = along
        previous = along
        farthest = max(farthest, abs(x * dy - y * dx))
    curvature = farthest / length_squared
    return curvature, forward, ordinary and curvature <= 0.20


def _distinct_tick_indices(track: MouseTrack):
    indices = [0]
    for index, stamp in enumerate(track.times[1:], 1):
        if stamp != track.times[indices[-1]]:
            indices.append(index)
        elif len(indices) > 1:
            indices[-1] = index
    return indices


def _sample_timing(times, indices, factor):
    timing = []
    time_scale = max(1.0, factor)
    minimum_sample_delay = _MINIMUM_MS * min(1.0, factor)
    for before, after in zip(indices, indices[1:]):
        duration = (times[after] - times[before]) * time_scale
        if duration > MAX_PACED_INTERVAL_MS * MAX_PACED_SAMPLES:
            raise InputEmulationError('Movement requires too many paced samples')
        count = math.ceil(duration / MAX_PACED_INTERVAL_MS)
        adjusted_duration = duration * min(1.0, factor)
        timing.append((adjusted_duration, count, max(minimum_sample_delay, adjusted_duration / count)))
    return timing, minimum_sample_delay


def _prepare_track(track: MouseTrack, factor: float) -> _PreparedTrack:
    """Normalize and scale the whole recorded clock before target projection."""
    indices = _distinct_tick_indices(track)
    timing, minimum_sample_delay = _sample_timing(track.times, indices, factor)
    points = tuple(track.points[index] for index in indices)
    start_x, start_y = points[0]
    reference_points = [(x - start_x, y - start_y) for x, y in points]
    spatial_counts = [
        _spatial_sample_count(before, after)
        for before, after in zip(reference_points, reference_points[1:])
    ]
    if sum(count for _, count, _ in timing) >= MAX_PACED_SAMPLES:
        raise InputEmulationError('Movement requires too many paced samples')
    reference = None
    if 1 + sum(max(spatial, timed) for spatial, (_, timed, _) in zip(spatial_counts, timing)) <= MAX_PACED_SAMPLES:
        reference = tuple(_commands_for_timing(reference_points, timing, minimum_sample_delay,
                                                recorded_clock=track.recorded_clock))
    curvature, forward, ordinary = _track_geometry(track.points)
    if ordinary:
        # A long lead-in is often time spent waiting for the recorded
        # operator to start. Never erase pauses from the recording itself.
        ordinary = False
        for i in indices:
            if track.times[i] - track.times[0] > _START_WINDOW_MS:
                break
            x, y = track.points[i]
            if max(abs(x - start_x), abs(y - start_y)) > MOVE_PRECISION_PX:
                ordinary = True
                break
    return _PreparedTrack(track, points, tuple(timing), minimum_sample_delay,
                          reference_points[-1], reference, curvature, forward, ordinary)


def _order_curvature_band(tracks, keys, minimum: float, maximum: float):
    """Find the curvature interval by index; then order its tracks for distance lookup."""
    start = bisect_left(keys, minimum)
    end = bisect_right(keys, maximum)
    band = tuple(sorted(tracks[start:end], key=lambda track: track.source.direct_distance))
    return band, tuple(track.source.direct_distance for track in band)


class _CurvatureIndex:
    def __init__(self, tracks: tuple[_PreparedTrack, ...]):
        # Input is already ordered by distance. Personal recordings may all
        # have detours, so these preferences must never empty a valid set.
        self.ordinary = tuple(track for track in tracks if track.ordinary) or tracks
        self.ordinary_distances = tuple(track.source.direct_distance for track in self.ordinary)
        self.tracks = tuple(sorted((track for track in tracks if track.forward),
                                   key=lambda track: track.curvature))
        self.curvatures = tuple(track.curvature for track in self.tracks)
        # Replacing the prepared database releases its bands, even when the XML changes.
        self.distance_band = lru_cache(maxsize=16)(partial(_order_curvature_band, self.tracks, self.curvatures))


@dataclass(frozen=True)
class _PreparedTrackDatabase:
    source: tuple[MouseTrack, ...]
    factor: float
    tracks: tuple[_PreparedTrack, ...]
    distances: tuple[float, ...]
    curvature_index: _CurvatureIndex

    def select(self, distance: float, profile: _MotionProfile) -> _PreparedTrack:
        if profile.use_default_selection and self.tracks:
            tracks = self.curvature_index.ordinary
            distances = self.curvature_index.ordinary_distances
            radius = distance * _DEFAULT_DISTANCE_JITTER
            start = bisect_left(distances, distance - radius)
            end = bisect_right(distances, distance + radius)
            if start < end:
                # Sample recordings uniformly, not in proportion to the gap
                # between each recording and its predecessor.
                return tracks[random.randrange(start, end)]
            # With no suitable local sample, favour scale over curvature. A
            # one-pixel straight track cannot stand in for a long curved one.
            tracks, distances = self.tracks, self.distances
            start = bisect_left(distances, distance)
            if start and (start == len(tracks) or distance - distances[start - 1] <= distances[start] - distance):
                start -= 1
            return tracks[start]
        if profile.straightness or profile.min_curvature or profile.max_curvature != math.inf:
            tracks, distances = self.curvature_index.distance_band(profile.min_curvature, profile.max_curvature)
        else:
            tracks, distances = self.tracks, self.distances
        if not tracks:
            raise InputEmulationError('No recorded mouse trajectory has forward progress within the requested curvature range')
        jitter = profile.distance_jitter
        sampled_distance = distance * (1.0 + random.uniform(-jitter, jitter)) if jitter else distance
        index = min(bisect_left(distances, sampled_distance), len(tracks) - 1)
        count = min(profile.candidate_count, len(tracks))
        if count == 1:
            return tracks[index]
        start = min(max(0, index - count // 2), len(tracks) - count)
        return tracks[random.randrange(start, start + count)]


def _prepared_cache_key(source, factor):
    if sum(len(track.points) for track in source) < _PREPARED_CACHE_MIN_POINTS:
        return None
    code = track_cache.sources_digest(sys.modules[__name__], _sampling, _protocol)
    return None if code is None else f'{track_cache.tracks_digest(source)}|{factor!r}|{code}'


def _restore_prepared_tracks(source, stored):
    """Rebuild prepared clocks of exactly this set; None when the entry does not fit."""
    try:
        if len(stored) != len(source) or sorted(row[0] for row in stored) != list(range(len(source))):
            return None
        tracks = []
        for index, timing, minimum, reference, curvature, forward, ordinary in stored:
            track = source[index]
            points = track.points
            if len(timing) != len(points) - 1:
                points = tuple(points[i] for i in _distinct_tick_indices(track))
                if len(timing) != len(points) - 1:
                    return None
            delta = points[-1][0] - points[0][0], points[-1][1] - points[0][1]
            tracks.append(_PreparedTrack(track, points, timing, minimum, delta, reference, curvature, forward, ordinary))
        return tuple(tracks)
    except (TypeError, ValueError, IndexError):
        return None


def _prepare_track_database(source: tuple[MouseTrack, ...], factor: float) -> _PreparedTrackDatabase:
    key = _prepared_cache_key(source, factor)
    tracks = None
    if key is not None:
        stored = track_cache.read_entry('prepared', key)
        if stored is not None:
            tracks = _restore_prepared_tracks(source, stored)
    if tracks is None:
        positions = {id(track): index for index, track in enumerate(source)}
        tracks = []
        sample_count = 0
        for track in sorted(source, key=lambda item: item.direct_distance):
            prepared = _prepare_track(track, factor)
            sample_count += len(prepared.points) + len(prepared.reference_commands or ())
            if sample_count > track_cache.MAX_PREPARED_SAMPLES:
                raise InputEmulationError('Mouse track set requires too many prepared samples')
            tracks.append(prepared)
        if key is not None and len(positions) == len(source):
            track_cache.write_entry('prepared', key, tuple(
                (positions[id(item.source)], item.timing, item.minimum_sample_delay,
                 item.reference_commands, item.curvature, item.forward, item.ordinary) for item in tracks))
    tracks = tuple(tracks)
    return _PreparedTrackDatabase(source, factor, tracks, tuple(track.source.direct_distance for track in tracks),
                                  _CurvatureIndex(tracks))


@dataclass(frozen=True)
class RecordedDragPath:
    """One validated recorded playback, anchored in physical desktop pixels."""

    start: tuple[int, int]
    end: tuple[int, int]
    screen_plan: ScreenMotionPlan


@dataclass(frozen=True)
class MonitorTransition:
    first_command: int
    after_command: int
    source: tuple[int, int]
    destination: tuple[int, int]
    source_rect: tuple[int, int, int, int]
    destination_rect: tuple[int, int, int, int]


@dataclass(frozen=True)
class ScreenMotionPlan:
    commands: tuple[tuple[int, int, float], ...]
    transitions: tuple[MonitorTransition, ...]
    monitor_rects: tuple[tuple[int, int, int, int], ...]
    confined_monitor: tuple[int, int, int, int] | None = None


def _load_tracks(path: Path | None = None) -> list[MouseTrack]:
    try:
        return track_cache.load_tracks(path if path is not None else bundled_tracks_path())
    except MouseTrackError as exc:
        raise InputEmulationError(str(exc)) from exc


MAX_STRAIGHTNESS = 0.95
_DEFAULT_DISTANCE_JITTER = .20


@dataclass(frozen=True)
class _MotionProfile:
    straightness: float = 0.0
    min_curvature: float = 0.0
    max_curvature: float = math.inf
    distance_jitter: float = _DEFAULT_DISTANCE_JITTER
    candidate_count: int = 1
    duration_factor: float = 1.0

    @property
    def use_default_selection(self) -> bool:
        return (not self.straightness and not self.min_curvature and self.max_curvature == math.inf
                and self.distance_jitter == _DEFAULT_DISTANCE_JITTER and self.candidate_count == 1)


_PROFILE: ContextVar[_MotionProfile] = ContextVar('input_motion_profile', default=_MotionProfile())


def valid_duration_factor(value) -> bool:
    """Only finite positive factors representable on the movement clock."""
    return type(value) in (int, float) and 0 < value <= sys.float_info.max


@contextmanager
def straightened_motion(straightness: float, *, min_curvature: float = 0.0, max_curvature: float | None = None,
                        distance_jitter: float | None = None, candidate_count: int = 1, duration_factor: float = 1.0):
    """Choose and shape recorded pointer movements inside the block.

    Curvature is the maximum lateral departure divided by endpoint distance. Selecting a curvature
    band or applying straightening excludes recordings with backward progress. Distance jitter is a
    fraction of the requested distance, and candidate count controls the size of the random sample.
    Ordinary movements sample a pool within 20% of the requested distance. A constrained
    profile defaults to 5% distance jitter around the search key.
    Duration multiplies the device's movement clock for moves and drags only. A factor of 0.5
    requests half the time, subject to physical step and pacing limits. Clicks and holds retain
    their own timing.
    """
    if type(straightness) not in (int, float) or not 0 <= straightness <= MAX_STRAIGHTNESS:
        raise ValueError(f'Motion straightness must be within 0..{MAX_STRAIGHTNESS}')
    if (type(min_curvature) not in (int, float) or not math.isfinite(min_curvature) or min_curvature < 0
            or max_curvature is not None and
            (type(max_curvature) not in (int, float) or not math.isfinite(max_curvature) or max_curvature < min_curvature)):
        raise ValueError('Motion curvature bounds must be finite, nonnegative and ordered')
    if distance_jitter is None:
        constrained = straightness or min_curvature or max_curvature is not None or candidate_count != 1
        distance_jitter = .05 if constrained else _DEFAULT_DISTANCE_JITTER
    if type(distance_jitter) not in (int, float) or not 0 <= distance_jitter < 1:
        raise ValueError('Motion distance jitter must be in [0, 1)')
    if type(candidate_count) is not int or candidate_count < 1:
        raise ValueError('Motion candidate count must be a positive integer')
    if not valid_duration_factor(duration_factor):
        raise ValueError('Motion duration factor must be positive and finite')
    maximum = math.inf if max_curvature is None else float(max_curvature)
    profile = _MotionProfile(float(straightness), float(min_curvature), maximum, float(distance_jitter),
                             candidate_count, float(duration_factor))
    token = _PROFILE.set(profile)
    try:
        yield
    finally:
        _PROFILE.reset(token)


def current_motion() -> dict | None:
    """The active straightened_motion() arguments, or None for the default profile.

    A remote input owner applies the same block with ``straightened_motion(**current_motion())``.
    """
    profile = _PROFILE.get()
    if profile == _MotionProfile():
        return None
    fields = dict(straightness=profile.straightness, min_curvature=profile.min_curvature,
                  max_curvature=None if math.isinf(profile.max_curvature) else profile.max_curvature,
                  distance_jitter=profile.distance_jitter, candidate_count=profile.candidate_count)
    if profile.duration_factor != 1.0:
        fields['duration_factor'] = profile.duration_factor
    return fields


def motion_straightness() -> float:
    return _PROFILE.get().straightness


def _motion_profile() -> _MotionProfile:
    return _PROFILE.get()


def _transform_track_points(
    track: MouseTrack, target_delta: tuple[int, int], *, points=None
) -> list[tuple[int, int]]:
    start = track.points[0]
    end = track.points[-1]
    source_vector = (end[0] - start[0], end[1] - start[1])
    target_x, target_y = target_delta
    source_length = math.hypot(*source_vector)
    target_length = math.hypot(target_x, target_y)
    if source_length == 0:
        raise InputEmulationError("Selected mouse track has zero length")
    if target_length == 0:
        return []

    scale = target_length / source_length
    source_angle = math.atan2(source_vector[1], source_vector[0])
    target_angle = math.atan2(target_y, target_x)
    rotation = target_angle - source_angle
    cos_angle = math.cos(rotation)
    sin_angle = math.sin(rotation)

    keep = 1.0 - motion_straightness()
    unit_x, unit_y = target_x / target_length, target_y / target_length
    transformed: list[tuple[int, int]] = []
    for x, y in track.points if points is None else points:
        translated_x = (x - start[0]) * scale
        translated_y = (y - start[1]) * scale
        rotated_x = translated_x * cos_angle - translated_y * sin_angle
        rotated_y = translated_x * sin_angle + translated_y * cos_angle
        if keep < 1.0:
            along = rotated_x * unit_x + rotated_y * unit_y
            rotated_x = along * unit_x + (rotated_x - along * unit_x) * keep
            rotated_y = along * unit_y + (rotated_y - along * unit_y) * keep
        transformed.append((round(rotated_x), round(rotated_y)))

    return transformed


def _contains(rect, point):
    left, top, right, bottom = rect
    return left <= point[0] < right and top <= point[1] < bottom


def _shared_monitor(start, end, rects):
    return next((rect for rect in rects if _contains(rect, start) and _contains(rect, end)), None)


def _monitor_portal(first, second):
    """Cross the shared edge centrally, outside unqualified OS corner barriers."""
    left, top, right, bottom = first
    other_left, other_top, other_right, other_bottom = second
    if right == other_left or left == other_right:
        low, high = max(top, other_top), min(bottom, other_bottom) - 1
        if low <= high:
            y = (low + high) // 2
            if right == other_left:
                return (max(right - 3, left), y), (min(other_left + 2, other_right - 1), y)
            return (min(left + 2, right - 1), y), (max(other_right - 3, other_left), y)
    if bottom == other_top or top == other_bottom:
        low, high = max(left, other_left), min(right, other_right) - 1
        if low <= high:
            x = (low + high) // 2
            if bottom == other_top:
                return (x, max(bottom - 3, top)), (x, min(other_top + 2, other_bottom - 1))
            return (x, min(top + 2, bottom - 1)), (x, max(other_bottom - 3, other_top))
    return None


# A recorded approach to a point near a shared monitor edge wobbles across it, and a
# one-count edge correction under Windows pointer gain travels about three pixels:
# the replayed leg slipped over the seam (for a taskbar icon 24 px above the edge,
# 404 of 452 tracks put waypoints within 2 px of it). Intermediate waypoints keep
# this distance from shared edges; the final point is never moved.
SEAM_INSET_PX = 2 * HID_REPORT_MAX_MOVE_STEP


def _clamp_to(rect, point):
    left, top, right, bottom = rect
    return min(max(point[0], left), right - 1), min(max(point[1], top), bottom - 1)


def _away_from_seams(point, rect, rects, inset=SEAM_INSET_PX):
    """``point`` on ``rect`` moved at least ``inset`` pixels inside every edge it shares with
    another monitor at that point (outer edges are unchanged)."""
    x, y = point
    left, top, right, bottom = rect
    for other in rects:
        if other == rect:
            continue
        other_left, other_top, other_right, other_bottom = other
        # the band reaches past the shared span's ends: a corner pixel slips over too
        if other_left - inset <= x < other_right + inset:
            if bottom == other_top:
                y = min(y, bottom - 1 - inset)
            if top == other_bottom:
                y = max(y, top + inset)
        if other_top - inset <= y < other_bottom + inset:
            if right == other_left:
                x = min(x, right - 1 - inset)
            if left == other_right:
                x = max(x, left + inset)
    return _clamp_to(rect, (x, y))


def _deep_crossings(route, start, rects):
    """Meet and leave each monitor crossing square to the edge, SEAM_INSET_PX deep: the
    portal points lie 2-3 px from the edge, and a sideways run along them slips over
    the seam."""
    def crosses(a, b):
        return not any(_contains(rect, a) and _contains(rect, b) for rect in rects)

    def deeper(point):
        return _away_from_seams(point, next(rect for rect in rects if _contains(rect, point)), rects)

    result, previous = [], start
    for index, point in enumerate(route):
        following = route[index + 1] if index + 1 < len(route) else None
        if following is not None and crosses(point, following):
            before = deeper(point)
            if before not in (point, previous):
                result.append(before)
        result.append(point)
        if crosses(previous, point):
            after = deeper(point)
            if after not in (point, following):
                result.append(after)
        previous = point
    return result


def _screen_segment(start, end, rects):
    # A rectangle is convex: preserve the measured segment unchanged.
    if any(_contains(rect, start) and _contains(rect, end) for rect in rects):
        return [end]
    parents = {index: None for index, rect in enumerate(rects) if _contains(rect, start)}
    queue = list(parents)
    for index in queue:
        if _contains(rects[index], end):
            route = []
            while parents[index] is not None:
                previous = parents[index]
                route.append(_monitor_portal(rects[previous], rects[index]))
                index = previous
            return [point for portal in reversed(route) for point in portal] + [end]
        for neighbor, rect in enumerate(rects):
            if neighbor not in parents and _monitor_portal(rects[index], rect) is not None:
                parents[neighbor] = index
                queue.append(neighbor)
    raise InputEmulationError(
        f"Input movement cannot cross disconnected monitors: start={start}, target={end}, monitors={rects!r}"
    )


def _commands_on_screen(relative_points, times, current_position, *, time_factor=1.0):
    sampled = _commands_from_points(relative_points, times, time_factor=time_factor)
    return _constrain_commands(sampled, current_position)


def _confined_plan(sampled, start, rect, rects, *, max_step=HID_REPORT_MAX_MOVE_STEP):
    """Clip the recorded curve to one rectangle. Only a multi-display layout has seams."""
    x, y = previous = start
    last = len(sampled) - 1
    has_neighbors = len(rects) > 1
    result = []
    for index, (dx, dy, delay) in enumerate(sampled):
        x += dx
        y += dy
        target = (x, y)
        if not _contains(rect, target):
            if index == last:
                raise InputEmulationError(f'Input destination outside physical monitor: {target}')
            target = _clamp_to(rect, target)
        if has_neighbors and index < last:
            target = _away_from_seams(target, rect, rects)
        dx, dy = target[0] - previous[0], target[1] - previous[1]
        # Replay makes single-count corrections towards a nearby screen
        # edge. Give it enough clock ticks to reach each such waypoint.
        band = 2 * HID_REPORT_MAX_MOVE_STEP
        edge_x = (dx < -1 and target[0] - rect[0] <= band or
                  dx > 1 and rect[2] - 1 - target[0] <= band)
        edge_y = (dy < -1 and target[1] - rect[1] <= band or
                  dy > 1 and rect[3] - 1 - target[1] <= band)
        if edge_x or edge_y:
            count = max(abs(dx) if edge_x else 1, abs(dy) if edge_y else 1,
                        math.ceil(max(abs(dx), abs(dy)) / HID_REPORT_MAX_MOVE_STEP))
            _split_report(result, dx, dy, max(delay, count * _MINIMUM_MS), count)
        elif max(abs(dx), abs(dy)) <= max_step:
            result.append((dx, dy, delay))
        else:
            result.extend(_commands_from_points([previous, target], (0, delay)))
        if len(result) > MAX_PACED_SAMPLES:
            raise InputEmulationError('Movement requires too many paced samples')
        previous = target
    return ScreenMotionPlan(tuple(result), (), rects, rect)


def _constrain_commands(sampled, current_position, *, rects=None, max_step=HID_REPORT_MAX_MOVE_STEP):
    """Keep a local movement on its monitor and route true crossings through shared edges."""
    rects = tuple(item['rect'] for item in desktop.list_monitors()) if rects is None else tuple(rects)
    if not rects:
        raise InputEmulationError('No physical input monitors are available')
    home = next((rect for rect in rects if _contains(rect, current_position)), None)
    if home is None:
        raise InputEmulationError(f'Input cursor starts outside physical monitors: {current_position}')
    if len(rects) == 1:
        return _confined_plan(sampled, current_position, home, rects, max_step=max_step)
    current_x, current_y = current_position
    end = (current_x + sum(dx for dx, _, _ in sampled), current_y + sum(dy for _, dy, _ in sampled))
    confined = _shared_monitor(current_position, end, rects)
    if confined is not None:
        return _confined_plan(sampled, current_position, confined, rects, max_step=max_step)
    if not any(_contains(rect, end) for rect in rects):
        raise InputEmulationError(f'Input destination outside physical monitors: {end}')
    result = []
    transitions = []
    previous = current_position
    last = len(sampled) - 1
    for index, (dx, dy, delay) in enumerate(sampled):
        current_x += dx
        current_y += dy
        abs_x, abs_y = current_x, current_y
        on_home = _clamp_to(home, (abs_x, abs_y))
        if (index < last and _contains(home, previous)
                and max(abs(on_home[0] - abs_x), abs(on_home[1] - abs_y)) <= SEAM_INSET_PX):
            # The usual sample stays on the monitor it started on. Near a shared
            # edge it keeps SEAM_INSET_PX inside, and a wobble of a few pixels
            # over the edge is not a crossing: the leg stays on its monitor.
            target = _away_from_seams(on_home, home, rects)
            route = [target]
        elif _contains(home, (abs_x, abs_y)) and _contains(home, previous):
            target = (abs_x, abs_y)
            route = [target]
        else:
            candidates = [(min(max(abs_x, left), right - 1),
                           min(max(abs_y, top), bottom - 1))
                          for left, top, right, bottom in rects]
            target = min(
                candidates, key=lambda point: ((point[0]-abs_x)**2 + (point[1]-abs_y)**2,
                                              point))
            home = next(rect for rect in rects if _contains(rect, target))
            if index < last:
                target = _away_from_seams(target, home, rects)
            route = _deep_crossings(_screen_segment(previous, target, rects), previous, rects)
        if len(route) == 1 and max(abs(target[i] - previous[i]) for i in (0, 1)) <= HID_REPORT_MAX_MOVE_STEP:
            # Do not re-sample ordinary samples: floating-point clock deltas
            # just above 8 ms must not acquire a second pacing interval.
            result.append((target[0] - previous[0], target[1] - previous[1], delay))
            previous = target
            continue
        # Retain every original sample's time; extra seam segments obey the
        # same pacing floor and may extend it, never compress it into a burst.
        for point in route:
            before = len(result)
            result.extend(_commands_from_points([previous, point], (0, delay / len(route))))
            if not any(_contains(rect, previous) and _contains(rect, point) for rect in rects):
                source_rect = next(rect for rect in rects if _contains(rect, previous))
                destination_rect = next(rect for rect in rects if _contains(rect, point))
                axis = 0 if previous[0] != point[0] else 1
                if any(rect[axis + 2] - rect[axis] < 3 for rect in (source_rect, destination_rect)):
                    raise InputEmulationError('Input monitor transition is narrower than cursor arrival tolerance')
                transitions.append(MonitorTransition(before, len(result), previous, point,
                                                     source_rect, destination_rect))
            previous = point
        if len(result) > MAX_PACED_SAMPLES:
            raise InputEmulationError('Movement requires too many paced samples')
    if len(result) > MAX_PACED_SAMPLES:
        raise InputEmulationError('Movement requires too many paced samples')
    return ScreenMotionPlan(tuple(result), tuple(transitions), rects)


def _commands_from_points(
    relative_points: list[tuple[int, int]],
    times: tuple[int, ...],
    *,
    time_factor: float = 1.0,
    explicit_drag: bool = False,
    max_step: int = HID_REPORT_MAX_MOVE_STEP,
    recorded_clock=(),
) -> list[tuple[int, int, float]]:
    """Sample a recorded path into bounded steps with *pre-dispatch* delays.

    A millisecond clock cannot order equal-time positions. Keep the last
    position in each tick, except the initial anchor. Do not invent their
    missing timing or replay them as an instantaneous burst. Spatially sparse
    edges are interpolated and slowed when necessary to respect pacing.
    """
    if not math.isfinite(time_factor) or time_factor <= 0:
        raise InputEmulationError('Movement time factor must be positive and finite')
    if recorded_clock and not explicit_drag and time_factor < 1:
        timing, minimum = _sample_timing(times, range(len(times)), time_factor)
        return _commands_for_timing(relative_points, timing, minimum, max_step, recorded_clock)
    try:
        samples = paced_samples(relative_points, times, time_factor=max(1.0,time_factor),
                                max_step=MOTION_MAX_STEP,
                                min_interval_ms=MOTION_MIN_INTERVAL_SECONDS * 1000)
    except ValueError as exc:
        raise InputEmulationError(str(exc)) from exc
    if time_factor < 1:
        if explicit_drag:
            return _timed_drag_reports(samples, time_factor)
        points = [point for point, _ in samples]
        delays = [(after - before) * time_factor for (_, before), (_, after) in zip(samples, samples[1:])]
        return _paced_reports(points, delays, max_step)
    return [(b[0] - a[0], b[1] - a[1], after - before)
            for (a, before), (b, after) in zip(samples, samples[1:])]


def _timed_drag_reports(samples, factor):
    """Keep the caller's drag clock, including zero for fastest paced replay.

    Only combine original vertices until a report is due. A held path has
    already been given a duration and must not acquire a free-move ramp.
    """
    points = [point for point, _ in samples]
    start = 0
    reports = []
    for end in range(1, len(points)):
        if (end - start > _MAX_GROUP_SAMPLES
                or not _group_fits(points, start, end, max_step=HID_REPORT_MAX_MOVE_STEP)):
            _append_drag_report(reports, samples, start, end - 1, factor)
            start = end - 1
        if end == len(points) - 1 or (samples[end][1] - samples[start][1]) * factor >= _MINIMUM_MS:
            _append_drag_report(reports, samples, start, end, factor)
            start = end
    return reports


def _append_drag_report(reports, samples, start, end, factor):
    (x, y), before = samples[start]
    (u, v), after = samples[end]
    reports.append((u - x, v - y, max(_MINIMUM_MS, (after - before) * factor)))


def _paced_reports(points, delays, max_step, measured=None):
    if min(delays) < _FREE_MS:
        return _accelerated_groups(points, delays, max_step, measured)
    return [(b[0] - a[0], b[1] - a[1], dt) for a, b, dt in zip(points, points[1:], delays)]


def _group_fits(points, start, end, *, max_step):
    x, y = points[start]
    dx, dy = points[end][0] - x, points[end][1] - y
    if max(abs(dx), abs(dy)) > max_step:
        return False
    length = dx * dx + dy * dy
    for index in range(start + 1, end):
        rel_x, rel_y = points[index][0] - x, points[index][1] - y
        position = 0.0 if not length else max(0.0, min(1.0, (rel_x * dx + rel_y * dy) / length))
        if max(abs(rel_x - position * dx), abs(rel_y - position * dy)) > 1.0:
            return False
    return True


def _step_limit(point, start, end, max_step):
    """Open the step gradually, reserving small steps at both endpoints."""
    x, y = point
    departure = max(abs(x - start[0]), abs(y - start[1]))
    remaining = max(abs(x - end[0]), abs(y - end[1]))
    runway = min(departure, max(0, remaining - MOTION_MAX_STEP))
    return min(max_step, MOTION_MAX_STEP + (runway + 1) // 2)


def _accelerated_groups(points, delays, max_step, measured=None):
    """Spend each report's available travel before stretching the recording's clock.

    A dense source often advances three pixels per sample. Stopping at a source
    vertex then wastes two counts on horizontal runs. Split the crossing edge
    at the report boundary, sharing its time in the same proportion. Keep bends
    outside the one-pixel corridor as explicit waypoints.
    """
    # Short moves need enough reports to describe the recorded changes of
    # speed. Only widen the five-count envelope above 24 steps per chord.
    if max_step > HID_REPORT_MAX_MOVE_STEP:
        max_step = min(max_step, max(HID_REPORT_MAX_MOVE_STEP,
                                     int(math.dist(points[0], points[-1]) / _STEPS_PER_CHORD)))
    group = [points[0]]
    result = []
    elapsed = 0.0
    for (x, y), dt in zip(points[1:], delays):
        if len(group) == 1:
            limit = _step_limit(group[0], points[0], points[-1], max_step)
        x0, y0 = group[0]
        px, py = group[-1]
        if max(abs(x - x0), abs(y - y0)) > limit:
            fraction = 1.0
            for start, prev, end in ((x0, px, x), (y0, py, y)):
                if abs(end - start) > limit:
                    edge = start + (limit if end > start else -limit)
                    fraction = min(fraction, (edge - prev) / (end - prev))
            split = (px + round((x - px) * fraction), py + round((y - py) * fraction))
            group.append(split)
            if not _group_fits(group, 0, len(group) - 1, max_step=limit):
                split, fraction = (px, py), 0.0
            result.append((split[0] - x0, split[1] - y0, elapsed + dt * fraction))
            group = [split]
            limit = _step_limit(split, points[0], points[-1], max_step)
            elapsed = 0.0
            dt *= 1.0 - fraction
        group.append((x, y))
        if len(group) > 2 and not _group_fits(group, 0, len(group) - 1, max_step=limit):
            result.append((px - x0, py - y0, elapsed))
            group = [(px, py), (x, y)]
            limit = _step_limit((px, py), points[0], points[-1], max_step)
            elapsed = 0.0
        elapsed += dt
        if elapsed >= 2 * _FREE_MS or len(group) > _MAX_GROUP_SAMPLES:
            result.append((x - group[0][0], y - group[0][1], elapsed))
            group = [(x, y)]
            elapsed = 0.0
    if len(group) > 1:
        result.append((x - group[0][0], y - group[0][1], elapsed))
    if len(result) > len(delays):
        # Closely spaced corners can require additional split points. The
        # source vertices already fit in one report each in that case.
        result = [(b[0] - a[0], b[1] - a[1], dt) for a, b, dt in zip(points, points[1:], delays)]
    return _fit_report_clock(result, len(delays), max_step, measured)


def _fit_report_clock(reports, source_count, max_step, measured=None):
    """Fit cumulative timestamps to a bounded clock by isotonic regression.

    Subtract each report's minimum from the target timestamps. The remaining
    cumulative slack must be nondecreasing. Pool adjacent violations to
    minimise squared timing error without cutting corners or sending bursts.
    """
    lengths = [math.hypot(dx, dy) for dx, dy, _ in reports]
    distance = sum(lengths)
    minimums = [max(_FREE_MS, d * _FREE_MS / max_step) for d in lengths]
    requested = sum(dt for _, _, dt in reports)
    # Do not let the easing allowance extend the original sampled clock.
    ceiling = max(requested, source_count * _MINIMUM_MS)
    minimum = sum(minimums)
    # Measure lead and lag against uniform travel in pixels. A constant-speed
    # recording only needs room for the small steps at both endpoints.
    offset = low = high = 0.0
    speed = distance / requested
    for length, (_, _, dt) in zip(lengths, reports):
        offset += length - speed * dt
        low, high = min(low, offset), max(high, offset)
    # Reserve time for changes of speed, bounded by the requested clock and
    # the distance. A short, slow recording needs proportionally more room
    # than a long sweep. Six endpoint ticks cover the small opening/closing steps.
    travel = distance * _FREE_MS / max_step
    easing = min(4 * (high - low) * _FREE_MS / max_step, .4 * travel + .5 * requested)
    budget = max(requested, minimum, min(ceiling, travel + easing + 6 * _FREE_MS))
    # Leave room for dispatch and observation inside saturated runs; otherwise
    # accumulated scheduling drift can consume the entire deceleration.
    margin = min(_FREE_MS / 8, (budget - minimum) / (2 * len(reports)))
    minimums = [max(dt, _FREE_MS + margin) for dt in minimums]
    minimum = sum(minimums)
    slack = budget - minimum
    if measured is not None:
        return _bound_recorded_clock(reports, measured, minimums, budget, slack)
    scale = budget / requested
    blocks = []
    offset = 0.0
    for (_, _, dt), floor in zip(reports[:-1], minimums):
        offset += dt * scale - floor
        value, count = offset, 1
        while blocks and blocks[-1][0] > value:
            prev, size = blocks.pop()
            value = (prev * size + value * count) / (count + size)
            count += size
        blocks.append((value, count))
    blocks.append((slack, 1))
    clock = []
    previous = 0.0
    i = 0
    for value, count in blocks:
        value = max(0.0, min(value, slack))
        for _ in range(count):
            dx, dy, _ = reports[i]
            delay = minimums[i] + (value - previous)
            i += 1
            if delay <= MAX_PACED_INTERVAL_MS:
                clock.append((dx, dy, delay))
            else:
                _split_report(clock, dx, dy, delay, math.ceil(delay / MAX_PACED_INTERVAL_MS))
            previous = value
    if len(clock) >= MAX_PACED_SAMPLES:
        raise InputEmulationError('Movement requires too many paced samples')
    return clock


def _bound_recorded_clock(reports, measured, minimums, budget, slack):
    """Map report boundaries back to recording time, preserving the existing travel budget.

    After subtracting mandatory intervals, feasible timestamps are a nondecreasing
    sequence in [0, slack]. Bound from each end so a saturated run can neither
    consume the braking time nor discard the lead-in.
    """
    scale = budget / measured[-1][1]
    elapsed = floor = 0.0
    index = 1
    offsets = []
    for (_, _, dt), minimum in zip(reports[:-1], minimums):
        elapsed += dt
        floor += minimum
        while index < len(measured) - 1 and measured[index][0] < elapsed:
            index += 1
        x0, t0 = measured[index - 1]
        x1, t1 = measured[index]
        stamp = t0 + (t1 - t0) * (elapsed - x0) / (x1 - x0)
        offsets.append(max(0.0, min(slack, stamp * scale - floor)))
    backwards = [slack] * len(reports)
    for i in range(len(offsets) - 1, -1, -1):
        backwards[i] = min(backwards[i + 1], offsets[i])
    offsets.append(slack)
    clock = []
    forward = previous = 0.0
    for (dx, dy, _), minimum, offset, back in zip(reports, minimums, offsets, backwards):
        forward = max(forward, offset)
        # Give the first few milliseconds of available slack to the launch.
        # Both bounds are monotone, so this bias cannot shorten a minimum interval.
        value = max((forward + back) / 2, min(forward, budget * .04))
        delay = minimum + (value - previous)
        previous = value
        if delay > MAX_PACED_INTERVAL_MS:
            _split_report(clock, dx, dy, delay, math.ceil(delay / MAX_PACED_INTERVAL_MS))
        else:
            clock.append((dx, dy, delay))
    if len(clock) >= MAX_PACED_SAMPLES:
        raise InputEmulationError('Movement requires too many paced samples')
    return clock


def _split_report(commands, dx, dy, delay, count):
    if len(commands) + count >= MAX_PACED_SAMPLES:
        raise InputEmulationError('Movement requires too many paced samples')
    x = y = 0
    for step in range(1, count + 1):
        nx, ny = round(dx * step / count), round(dy * step / count)
        commands.append((nx - x, ny - y, delay / count))
        x, y = nx, ny


def _narrow_remaining_reports(commands, first):
    """Keep the unsent polyline when a direct report was scaled by the OS."""
    result = []
    for i in range(first, len(commands)):
        dx, dy, delay = commands[i]
        count = max(1, math.ceil(max(abs(dx), abs(dy)) / HID_REPORT_MAX_MOVE_STEP))
        _split_report(result, dx, dy, max(delay, count * _FREE_MS), count)
    return result


def _project_prepared_track(track: _PreparedTrack, delta: tuple[int, int], *, max_step=HID_REPORT_MAX_MOVE_STEP):
    """Fit the prepared clock to the physical report steps for this target."""
    if (max_step == HID_REPORT_MAX_MOVE_STEP and delta == track.reference_delta and track.reference_commands is not None
            and motion_straightness() == 0.0):
        return track.reference_commands
    points = _transform_track_points(track.source, delta, points=track.points)
    points[-1] = delta
    return _commands_for_timing(points, track.timing, track.minimum_sample_delay, max_step,
                                track.source.recorded_clock)


def _spatial_sample_count(before, after):
    return math.ceil(max(abs(after[0] - before[0]), abs(after[1] - before[1])) / MOTION_MAX_STEP)


def _commands_for_timing(points, timing, minimum_sample_delay, max_step=HID_REPORT_MAX_MOVE_STEP,
                         recorded_clock=()):
    samples = [points[0]]
    delays = []
    # Keep the short-movement clock until the chord can fit a full wide-step ramp.
    measured = None
    if (recorded_clock and minimum_sample_delay < _FREE_MS and
            math.dist(points[0], points[-1]) >= _STEPS_PER_CHORD * DIRECT_MOVE_MAX_STEP):
        measured = [(0.0, 0.0)]
        anchor = start = stamp = 0
        elapsed = 0.0
    for before, after, (duration, time_count, interval) in zip(points, points[1:], timing):
        count = max(time_count, _spatial_sample_count(before, after))
        if len(samples) + count > MAX_PACED_SAMPLES:
            raise InputEmulationError('Movement requires too many paced samples')
        if count != time_count:
            interval = max(minimum_sample_delay, duration / count)
        if measured is not None:
            end, recorded = recorded_clock[anchor]
            i = len(measured)
            elapsed += count * interval
            measured.append((elapsed, stamp + (recorded - stamp) * (i - start) / (end - start)))
            if i == end:
                start, stamp = end, recorded
                anchor += 1
        x, y = before
        dx, dy = after[0] - x, after[1] - y
        for index in range(1, count + 1):
            samples.append((x + round(dx * index / count), y + round(dy * index / count)))
            delays.append(interval)
    return _paced_reports(samples, delays, max_step, measured)


def _clamp_int16(value: int) -> int:
    if not -32768 <= value <= 32767:
        raise InputEmulationError(f"Arduino movement delta is outside int16: {value}")
    return value
