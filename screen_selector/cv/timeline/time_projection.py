"""Pure, bounded projections shared by the ruler, cursor and track lanes.

One model for every clock: a frame occupies a cell of the axis,
``[edge(frame), edge(frame + 1))``, and the visible range is the run of cells
from ``edge(start)`` to ``edge(end + 1)``. A known source clock sizes the cell
by the frame's presentation time; an unknown clock and a filtered view give
every shown frame an equal cell. Three questions are answered here:

* where a frame is — the centre of its cell (``frame_ratio_for_time_map``);
* where a boundary between frames is — the cell edge (``edge=True``);
* which frame, or which boundary, lies under a position
  (``frame_for_time_ratio``, ``boundary_for_time_ratio``).
"""

from bisect import bisect_left
import math

# Guards the cell under a position computed from that cell's own edge.
_EPSILON = 1e-9


def _timestamp(time_map, frame):
    count = time_map.frame_count
    if not 0 <= frame <= count or count <= 0:
        return None
    if frame < count:
        return time_map.frame_timing(frame).timeline_timestamp_ns
    timing = time_map.frame_timing(count - 1)
    if timing.timeline_timestamp_ns is None or timing.duration_ns is None:
        return None
    return timing.timeline_timestamp_ns + timing.duration_ns


def _time_bounds(time_map, start, end):
    if time_map is None:
        return None
    first, last = _timestamp(time_map, start), _timestamp(time_map, end + 1)
    if last is None:
        last = _timestamp(time_map, end)
    if first is None or last is None or last <= first:
        return None
    return first, last


def frame_ratio_for_time_map(time_map, start, end, frame, *, edge=False, bounded=True,
                             projection=None):
    """Position of a frame (cell centre) or of the boundary before it (``edge``)."""
    if projection is not None and projection.is_filtered:
        first, last = projection.position_range(start, end)
        if last < first:
            return 0.0
        count = last - first + 1
        if edge:
            ratio = (bisect_left(projection.frames, frame) - first) / count
        else:
            ratio = (projection.position_of_frame(frame) - first + 0.5) / count
        return max(0.0, min(1.0, ratio)) if bounded else ratio
    bounds = _time_bounds(time_map, start, end)
    left = _timestamp(time_map, frame) if bounds is not None else None
    if left is not None:
        right = None if edge else _timestamp(time_map, frame + 1)
        value = left if right is None else (left + right) / 2
        ratio = (value - bounds[0]) / (bounds[1] - bounds[0])
    else:
        ratio = (frame - start + (0.0 if edge else 0.5)) / max(1, end - start + 1)
    return max(0.0, min(1.0, ratio)) if bounded else ratio


def uses_source_clock(time_map, start, end, projection=None) -> bool:
    """Whether cells are sized by presentation time; otherwise they are even."""
    if projection is not None and projection.is_filtered:
        return False
    return _time_bounds(time_map, start, end) is not None


def _ordinal_cell(ratio, count, bounded):
    index = math.floor(ratio * count + _EPSILON)
    return max(0, min(count - 1, index)) if bounded else index


def _first_edge_after(time_map, low, high, target):
    """Smallest frame in ``[low, high]`` whose own edge lies after ``target``.

    Returns ``high + 1`` when every edge is at or before the target and
    ``None`` when a timestamp inside the range is unknown.
    """
    high += 1
    while low < high:
        middle = (low + high) // 2
        timestamp = _timestamp(time_map, middle)
        if timestamp is None:
            return None
        if timestamp <= target:
            low = middle + 1
        else:
            high = middle
    return low


def frame_for_time_ratio(time_map, start, end, ratio, *, bounded=True, projection=None):
    """Frame whose cell holds the position, in O(log frames); no decode or source I/O."""
    if bounded:
        ratio = max(0.0, min(1.0, ratio))
    if projection is not None and projection.is_filtered:
        first, last = projection.position_range(start, end)
        if last < first:
            return -1
        return projection.frame_at_position(first + _ordinal_cell(ratio, last - first + 1, True))
    count = max(1, end - start + 1)
    bounds = _time_bounds(time_map, start, end)
    if bounds is None:
        return start + _ordinal_cell(ratio, count, bounded)
    # A position computed from the edge of a cell belongs to that cell.
    # Only float error is absorbed: a few units in the last place of the clock.
    target = bounds[0] + ratio * (bounds[1] - bounds[0])
    target += 4 * math.ulp(max(abs(bounds[0]), abs(bounds[1]), 1.0))
    low, high = (start, end) if bounded else (0, time_map.frame_count - 1)
    after = _first_edge_after(time_map, low, high, target)
    if after is None:
        return start + _ordinal_cell(ratio, count, bounded)
    return max(low, after - 1)


def boundary_for_time_ratio(time_map, start, end, ratio, *, projection=None):
    """Nearest boundary between shown frames, as a count of cells to its left.

    ``0`` is the boundary before the first shown frame of the visible range
    and ``N`` the one after the last; a filtered view counts shown frames.
    """
    ratio = max(0.0, min(1.0, ratio))
    if projection is not None and projection.is_filtered:
        first, last = projection.position_range(start, end)
        count = max(0, last - first + 1)
        return max(0, min(count, round(ratio * count)))
    count = max(1, end - start + 1)
    bounds = _time_bounds(time_map, start, end)
    if bounds is None:
        return max(0, min(count, round(ratio * count)))
    target = bounds[0] + ratio * (bounds[1] - bounds[0])
    after = _first_edge_after(time_map, start, end, target)
    if after is None:
        return max(0, min(count, round(ratio * count)))
    # ``after`` is the first edge beyond the target and the edge before it is
    # the other candidate; the end of the range is the last boundary.
    before = max(start, after - 1)
    left = _timestamp(time_map, before)
    right = bounds[1] if after > end else _timestamp(time_map, after)
    if left is None or right is None:
        return max(0, min(count, round(ratio * count)))
    nearest = before if target - left <= right - target else after
    return max(0, min(count, nearest - start))
