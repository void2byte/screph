"""Shape-aware routing of recorded pointer paths in physical desktop pixels."""
from __future__ import annotations

from bisect import bisect_left
from heapq import heappop, heappush
from itertools import accumulate, pairwise
import math

from . import motion
from .mouse_operations import InputArea, _blocked_rows, _open_row
from .protocol import MOVE_PRECISION_PX

# Reserve room for cursor arrival and a joined report even after rounding
# a corner. Prefer two extra pixels for interpolation and a rounded turn.
_REPLAY_MARGIN = MOVE_PRECISION_PX + 1
_CLEARANCE = _REPLAY_MARGIN + 2


def _line_clear(rows, start, end):
    """Check all intersected pixel rows, including the interiors of long segments."""
    x, y = start
    u, v = end
    if y > v:
        x, y, u, v = u, v, x, y
    if y == v:
        return all(max(x, u) < a or min(x, u) > b for a, b in rows.get(y, ()))
    slope = (u - x) / (v - y)
    for row in range(y, v + 1):
        spans = rows.get(row)
        if spans:
            p = x + max(0, row - y - .5) * slope
            q = x + min(v - y, row - y + .5) * slope
            lo, hi = math.floor(min(p, q) + .5), math.ceil(max(p, q) - .5)
            for a, b in spans:
                if lo <= b and hi >= a:
                    return False
    return True


def _nearest_open(rows, rect, point):
    """If the requested endpoint is inside, reach it from the nearest free pixel."""
    x, y = point
    if _line_clear(rows, point, point):
        return point
    best, cost = None, math.inf
    for dy in range(max(y - rect[1], rect[3] - y - 1) + 1):
        if dy * dy >= cost:
            break
        for row in (y - dy, y + dy):
            if rect[1] <= row < rect[3]:
                for _, a, b in _open_row(rows, row, rect):
                    u = max(a, min(x, b))
                    d = (u - x) ** 2 + dy * dy
                    if d < cost:
                        best, cost = (u, row), d
    return best


def _corridor(rows, rect, start, end):
    """Flood connected horizontal runs. The graph has no per-pixel allocation."""
    if start == end:
        return [start]
    if _line_clear(rows, start, end):
        return [start, end]
    first = next((node for node in _open_row(rows, start[1], rect)
                  if node[1] <= start[0] <= node[2]), None)
    if first is None:
        return None
    # Within a band of identical rows, every open run is a rectangle.
    # Only its first and last row can change connectivity. Weight edges
    # by their actual height so the nearer side of a wall still wins.
    levels = {start[1], end[1]}
    for y, intervals in rows.items():
        if y > rect[1] and rows.get(y - 1) != intervals:
            levels.update((y - 1, y))
        if y + 1 < rect[3] and rows.get(y + 1) != intervals:
            levels.update((y, y + 1))
    levels = sorted(levels)
    parents = {first: None}
    distance = {first: 0}
    queue = [(0, first)]
    while queue:
        cost, node = heappop(queue)
        if distance[node] < cost:
            continue
        y, left, right = node
        if y == end[1] and left <= end[0] <= right:
            break
        level = bisect_left(levels, y)
        for index in (level - 1, level + 1):
            if 0 <= index < len(levels):
                row = levels[index]
                candidate = cost + abs(y - row)
                for other in _open_row(rows, row, rect):
                    if left <= other[2] and right >= other[1] and candidate < distance.get(other, math.inf):
                        parents[other] = node
                        distance[other] = candidate
                        heappush(queue, (candidate, other))
    else:
        return None

    # Cross each pair of neighbouring runs in their overlap. Keep only the
    # turns, then remove redundant waypoints with a direct visibility test.
    reverse = [end]
    x = (start[0] + end[0]) // 2
    while (parent := parents[node]) is not None:
        crossing = min(max(x, node[1], parent[1]), node[2], parent[2])
        reverse.extend(((crossing, node[0]), (crossing, parent[0])))
        node = parent
    reverse.append(start)
    points = [start]
    # Search by doubling the visible prefix instead of repeatedly scanning
    # a tall rectangle from its first row.
    i = len(reverse) - 1
    while i:
        limit = i - 1
        jump = 2
        while limit and _line_clear(rows, reverse[i], reverse[max(0, i - jump)]):
            limit = max(0, i - jump)
            jump *= 2
        lo, hi = max(0, i - jump), limit
        while lo < hi:
            mid = (lo + hi) // 2
            if _line_clear(rows, reverse[i], reverse[mid]):
                hi = mid
            else:
                lo = mid + 1
        i = hi
        if reverse[i] != points[-1]:
            points.append(reverse[i])
    return points


def _edge_corridor(rows, rect, start, end):
    a = _nearest_open(rows, rect, start)
    b = _nearest_open(rows, rect, end)
    if a is not None and b is not None and (a != start or b != end):
        path = _corridor(rows, rect, a, b)
        if path is not None:
            return [start, *path, end]
    # A wall can join opposite screen edges. Open a one-pixel lane at
    # the perimeter so the crossing hugs the edge instead of the centre.
    left, top, right, bottom = rect
    inner = {y: [(max(a, left + 1), min(b, right - 2)) for a, b in spans
                 if max(a, left + 1) <= min(b, right - 2)]
             for y, spans in rows.items() if top < y < bottom - 1}
    a = _nearest_open(inner, rect, start)
    b = _nearest_open(inner, rect, end)
    path = _corridor(inner, rect, a, b)
    if path is None:
        # A hole completely enclosed by a polygon has no exit. Cross its
        # wall once and keep the remainder of the path in the exterior.
        path = _leave_enclosure(inner, rect, a, b)
    return [start, *path, end]


def _leave_enclosure(rows, rect, a, b):
    # Find the shortest blocked interval on a straight escape to a screen
    # edge, from either side. Each edge belongs to the exterior component.
    choices = []
    for point in (a, b):
        x, y = point
        for end in ((rect[0], y), (rect[2] - 1, y), (x, rect[1]), (x, rect[3] - 1)):
            dx, dy = end[0] - x, end[1] - y
            size = max(abs(dx), abs(dy))
            if not size:
                choices.append((0, point))
                continue
            inside = 0
            exit_point = point
            for i in range(1, size + 1):
                p = (x + dx * i // size, y + dy * i // size)
                if not _line_clear(rows, p, p):
                    inside += 1
                    exit_point = (p[0] + dx // size, p[1] + dy // size)
            choices.append((inside, exit_point))
    u = min(choices[:4])[1]
    v = min(choices[4:])[1]
    return [a, *_corridor(rows, rect, u, v), b]

def _candidates(database, distance):
    profile = motion._motion_profile()
    if profile.use_default_selection:
        tracks = database.curvature_index.ordinary
        distances = database.curvature_index.ordinary_distances
    elif profile.straightness or profile.min_curvature or profile.max_curvature != math.inf:
        tracks, distances = database.curvature_index.distance_band(profile.min_curvature, profile.max_curvature)
        if not tracks:
            raise motion.InputEmulationError(
                'No recorded mouse trajectory has forward progress within the requested curvature range')
    else:
        tracks, distances = database.tracks, database.distances
    # Prefer the nearest recording, independently of the random seed. Include
    # a more strongly curved alternative from the same distance neighbourhood.
    index = bisect_left(distances, distance)
    nearby = tracks[max(0, index - 6):index + 6]
    ranked = sorted(nearby, key=lambda t: abs(t.source.direct_distance - distance))
    selected = ranked[:5]
    if len(ranked) > 5:
        selected.append(max(ranked[5:], key=lambda t: t.curvature))
    return selected


def _plan_points(plan, start):
    x, y = start
    yield start
    for dx, dy, _ in plan.commands:
        x += dx
        y += dy
        yield x, y


def _clear(rows, plan, start):
    return all(_line_clear(rows, a, b) for a, b in pairwise(_plan_points(plan, start)))


def _bend(points, times, route):
    """Increase a recorded lateral deflection with a smooth zero-endpoint bow."""
    x, y = route[0]
    dx, dy = route[-1][0] - x, route[-1][1] - y
    length = math.hypot(dx, dy)
    ux, uy = dx / length, dy / length
    amplitude = 0.0
    for a, b in route[1:-1]:
        t = ((a - x) * ux + (b - y) * uy) / length
        if not 0 < t < 1:
            return
        offset = ((b - y) * ux - (a - x) * uy) / (4 * t * (1 - t))
        if abs(offset) > length or offset * amplitude < 0:
            return
        if abs(offset) > abs(amplitude):
            amplitude = offset
    if not amplitude:
        return
    # Sparse recordings also need intermediate vertices for a smooth bow.
    samples = motion.paced_samples(points, times, max_step=motion.MOTION_MAX_STEP,
                                   min_interval_ms=motion._MINIMUM_MS)
    bent, ticks = [], []
    for (a, b), stamp in samples:
        t = min(1., max(0., (a * ux + b * uy) / length))
        height = amplitude * 4 * t * (1 - t)
        bent.append((round(a - uy * height), round(b + ux * height)))
        ticks.append(stamp)
    return bent, ticks


def _rounded_turns(route, rows):
    """Round multi-turn detours only where the actual shape leaves room."""
    result = [route[0]]
    for a, corner, b in zip(route, route[1:], route[2:]):
        radius = min(40, math.dist(a, corner) / 3, math.dist(corner, b) / 3)
        while radius >= 3:
            p, q = (tuple(c + (v - c) * radius / math.dist(corner, point)
                          for c, v in zip(corner, point)) for point in (a, b))
            count = math.ceil(radius / 3)
            arc = []
            for i in range(count + 1):
                t = i / count
                arc.append(tuple(round((1-t)**2 * u + 2*t*(1-t) * c + t*t * v)
                                 for u, c, v in zip(p, corner, q)))
            if all(_line_clear(rows, u, v) for u, v in pairwise([result[-1], *arc, b])):
                result.extend(arc)
                break
            radius /= 2
        else:
            result.append(corner)
    return [*result, route[-1]]


def _along_route(track, route):
    """Carry the recording's speed changes around every turn, including sparse corners."""
    route = [route[0]] + [b for a, b in pairwise(route) if a != b]
    lengths = list(accumulate((math.dist(a, b) for a, b in pairwise(route)), initial=0.))
    source = track.source
    indices = motion._distinct_tick_indices(source)
    offsets = list(accumulate((math.dist(a, b) for a, b in pairwise(track.points)), initial=0.))
    scale = lengths[-1] / offsets[-1]
    points, times = [route[0]], [0.]
    j = 1
    for i in range(1, len(indices)):
        lo, hi = offsets[i - 1] * scale, offsets[i] * scale
        before = times[-1]
        stamp = source.times[indices[i]] - source.times[0]
        while j < len(route) - 1 and lengths[j] < hi:
            if lengths[j] > lo:
                points.append(route[j])
                times.append(before + (stamp - before) * (lengths[j] - lo) / (hi - lo))
            j += 1
        t = (hi - lengths[j - 1]) / (lengths[j] - lengths[j - 1])
        points.append(tuple(round(a + (b - a) * t) for a, b in zip(route[j - 1], route[j])))
        times.append(stamp)
    points[-1] = route[-1]
    return points, times


def _leg(database, areas, start, end, rect, rects):
    if start == end:
        return ()
    delta = end[0] - start[0], end[1] - start[1]
    tracks = _candidates(database, math.hypot(*delta))
    factor = database.factor * motion._motion_profile().duration_factor

    def plan(points, times):
        commands = motion._commands_from_points(points, times, time_factor=factor)
        return motion._confined_plan(commands, start, rect, rects)

    blocked = _blocked_rows(areas, rect, _CLEARANCE)
    candidates = []
    for track in tracks:
        points = motion._transform_track_points(track.source, delta)
        points[-1] = delta
        candidates.append((points, track.source.times))
        if blocked and any(a <= start[0] + x <= b for x, y in points
                           for a, b in blocked.get(start[1] + y, ())):
            continue
        direct = plan(points, track.source.times)
        if not blocked or _clear(blocked, direct, start):
            return direct.commands

    route = _corridor(blocked, rect, start, end)
    if route is None:
        strict = _blocked_rows(areas, rect, 0)
        route = _corridor(strict, rect, start, end)
    else:
        strict = _blocked_rows(areas, rect, _REPLAY_MARGIN)
    if route is None:
        route = _edge_corridor(strict, rect, start, end)
    else:
        for source, timestamps in candidates:
            trial = _bend(source, timestamps, route)
            if trial is None:
                break
            points, times = trial
            if all(motion._contains(rect, (start[0] + x, start[1] + y)) for x, y in points):
                bent = plan(points, times)
                if _clear(strict, bent, start):
                    return bent.commands
        # Rounding may consume the extra clearance, but a valid wider
        # corridor must still be preferred over a curve touching the mask.
        rounded = _rounded_turns(route, strict)
        if rounded != route:
            points, times = _along_route(tracks[0], rounded)
            guided = plan(points, times)
            if _clear(strict, guided, start):
                return guided.commands

    points, times = _along_route(tracks[0], route)
    guided = plan(points, times)
    if _clear(strict, guided, start) or not all(_line_clear(strict, a, b) for a, b in pairwise(route)):
        return guided.commands
    # In a very narrow passage, grouping may cut across a corner. Make
    # the route vertices mandatory while keeping a single motion/settle.
    commands = []
    first = 0
    for vertex in route[1:]:
        if vertex == points[first]:
            continue
        last = points.index(vertex, first + 1)
        commands.extend(motion._commands_from_points(points[first:last+1], times[first:last+1],
                                                     time_factor=factor))
        first = last
    return motion._confined_plan(commands, start, rect, rects).commands

def _portal(areas, source, destination, a, b):
    """Retain the qualified crossing depth, moving along the seam if necessary."""
    axis = 1 if a[0] != b[0] else 0
    low = max(source[axis], destination[axis])
    high = min(source[axis + 2], destination[axis + 2])
    rect = (min(source[0], destination[0]), min(source[1], destination[1]),
            max(source[2], destination[2]), max(source[3], destination[3]))
    # Do not move a crossing into a sticky monitor corner to avoid a shape.
    inset = min(motion.SEAM_INSET_PX, (high - low - 1) // 2)
    order = sorted(range(low + inset, high - inset), key=lambda v: abs(v - a[axis]))
    for pad in (_CLEARANCE, 0):
        mask = _blocked_rows(areas, rect, pad)
        for value in order:
            u, v = list(a), list(b)
            u[axis] = v[axis] = value
            deep_u = motion._away_from_seams(u, source, (source, destination))
            deep_v = motion._away_from_seams(v, destination, (source, destination))
            if _line_clear(mask, deep_u, deep_v):
                return tuple(u), tuple(v)
    # A completely covered seam still has to be crossed. Use its edge.
    u, v = list(a), list(b)
    u[axis] = v[axis] = low + inset
    return tuple(u), tuple(v)


def plan_avoiding(database, start, end, areas: tuple[InputArea, ...], rects):
    """Best-effort exclusion. Only normal display and input constraints are hard."""
    if not rects:
        raise motion.InputEmulationError('No physical input monitors are available')
    home = motion._shared_monitor(start, end, rects)
    if home is not None:
        commands = _leg(database, areas, start, end, home, rects)
        return motion.ScreenMotionPlan(tuple(commands), (), rects, home)
    if not any(motion._contains(r, start) for r in rects):
        raise motion.InputEmulationError(f'Input cursor starts outside physical monitors: {start}')
    if not any(motion._contains(r, end) for r in rects):
        raise motion.InputEmulationError(f'Input destination outside physical monitor: {end}')
    route = motion._screen_segment(start, end, rects)
    commands, transitions = [], []
    for a, b in zip(route[::2], route[1::2]):
        source = motion._shared_monitor(start, a, rects)
        destination = next(rect for rect in rects if motion._contains(rect, b))
        a, b = _portal(areas, source, destination, a, b)
        commands.extend(_leg(database, areas, start, a, source, rects))
        axis = 0 if a[0] != b[0] else 1
        if any(rect[axis + 2] - rect[axis] < 3 for rect in (source, destination)):
            raise motion.InputEmulationError('Input monitor transition is narrower than cursor arrival tolerance')
        index = len(commands)
        commands.extend(motion._commands_from_points([a, b], (0, motion._MINIMUM_MS)))
        transitions.append(motion.MonitorTransition(index, len(commands), a, b, source, destination))
        start = b
    commands.extend(_leg(database, areas, start, end, motion._shared_monitor(start, end, rects), rects))
    if len(commands) > motion.MAX_PACED_SAMPLES:
        raise motion.InputEmulationError('Movement requires too many paced samples')
    return motion.ScreenMotionPlan(tuple(commands), tuple(transitions), rects)
