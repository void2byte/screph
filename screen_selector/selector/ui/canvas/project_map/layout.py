"""World positions of a bounded map scene. Pure Python and numpy: runs in a worker.

The unit of the world is the width of one frame. Markup sits inside the frame it was
authored on and stands for that frame in every relation. ``clouds`` gathers nodes around
their centres and hangs CV under its frame, ``page`` puts frames and decks of frames in rows
by time and everything else below them, ``strata`` keeps frames on one row in timeline
order and other kinds on bands above and below, ``radial`` and ``force`` (spring embedder)
are plain alternatives. Positions already shown keep their place (spatial memory), so a
change of focus, filter or radius only adds and removes nodes instead of rearranging the map.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field, replace
from functools import partial
from math import copysign, cos, inf, log2, pi, sin, sqrt
from typing import Callable, Hashable, Mapping

import numpy as np

from screen_selector.selector.application.canvas.project_map.walk import SHARED

STRATEGIES = ("clouds", "strata", "radial", "force")
FRAME_STEP = 1.35            # distance between neighbouring frames, in frame widths
CHIP = (0.62, 0.2)           # size of a non-frame node, in frame widths
MARKUP_KINDS = frozenset({"element", "feature", "observation"})
# Bands are stacked outwards from the frame row; an empty band takes no space.
BANDS = {
    "project": -3, "clip_group": -2, "clip": -1,
    "frame": 0,
    "element": 1, "feature": 1, "observation": 1, "group": 1, "track": 1,
    "cv_binding": 2, "method": 3, "cv_result": 3,
    "dataset_model": 4, "dataset": 4, "class": 4,
    "sample": 5, "annotation": 5,
    "dataset_version": 6, "training_run": 7, "trained_model": 8,
}
_ROW_GAP = 0.32
_MAX_SUBROWS = 3
_CV = frozenset({"cv_binding", "cv_result", "method"})
_COLUMN_START, _COLUMN_STEP = 0.36, 0.3   # CV under its frame, the start leaves room for the frame's name


@dataclass(frozen=True, slots=True)
class Item:
    key: Hashable
    kind: str
    hops: int = 0
    size: tuple[float, float] = CHIP
    order: int | None = None              # first timeline placement of a frame
    host: int = -1                        # item index of the frame holding markup
    anchor: tuple[float, float] | None = None  # centre inside the host, 0..1
    time: int | None = None               # where a clip or a section starts on the timeline


@dataclass(frozen=True, slots=True)
class Request:
    items: tuple[Item, ...]
    edges: tuple[tuple[int, int], ...]
    centre: int = -1
    memory: Mapping[Hashable, tuple[float, float]] = field(default_factory=dict)
    strategy: str = "clouds"
    spread: float = 1.0          # distance between members of a cloud or ring (user setting)
    placed: frozenset = frozenset()   # keys the user has put where ``memory`` has them
    parts: bool = False          # clouds of a whole project: its separate parts stand in rows
    page: bool = False           # every frame is a node or lies in a deck: rows by time, whatever the strategy
    uses: tuple[tuple[int, int], ...] = ()  # (user, method) pairs guide placement without joining parts


def compress(steps: int) -> float:
    """Offset of a frame ``steps`` placements away: linear nearby, logarithmic far."""
    n = abs(steps)
    if n <= 3:
        offset = n * FRAME_STEP
    else:
        offset = 3 * FRAME_STEP + FRAME_STEP * (1 + log2(n - 2))
    return offset if steps >= 0 else -offset


def layout(request: Request, check_cancelled: Callable[[], None] = lambda: None) -> dict:
    if request.strategy not in STRATEGIES:
        raise ValueError("Unknown map layout")
    items = request.items
    if not items:
        return {}
    request = _around_a_frame(request)
    free = _free(items)
    if request.page:
        placed = _page(request, free, check_cancelled)
    elif request.strategy == "clouds" and request.parts:
        placed = _parts_in_rows(request, free, check_cancelled)
        if request.uses:
            _place_methods(request, free, placed, check_cancelled)
    elif request.strategy == "clouds":
        placed = _clouds(request, free, check_cancelled)
    elif request.strategy == "radial":
        placed = _radial(request, free)
    elif request.strategy == "force":
        placed = _force(request, free, check_cancelled)
    else:
        placed = _strata(request, free, check_cancelled)
    result = {}
    for i in free:
        result[items[i].key] = placed[i]
    for i, item in enumerate(items):
        if _hosted(items, i) and item.host in placed:
            hx, hy = placed[item.host]
            hw, hh = items[item.host].size
            ax, ay = item.anchor
            result[item.key] = (hx + (ax - 0.5) * hw, hy + (ay - 0.5) * hh)
    return result


def _hosted(items, i) -> bool:
    item = items[i]
    return item.host >= 0 and item.anchor is not None and items[item.host].kind == "frame"


def _free(items) -> list[int]:
    """Nodes with places of their own: neither markup in a frame nor a frame in a deck."""
    return [i for i, item in enumerate(items) if not _hosted(items, i) and not _held(item)]


def _held(item) -> bool:
    """A frame in a deck. The deck gives it a place, which depends on the pane and not on the graph."""
    return item.host >= 0 and item.kind == "frame"


def _around_a_frame(request: Request) -> Request:
    """A centre drawn as a part of a frame leaves the middle to it: markup, and in clouds its CV."""
    items, centre = request.items, request.centre
    if not 0 <= centre < len(items):
        return request
    if _hosted(items, centre):
        return replace(request, centre=items[centre].host)
    if request.strategy == "clouds" and items[centre].kind in {"cv_binding", "cv_result"}:
        adjacent = _neighbours(request)
        near = adjacent[centre].union(*(adjacent[i] for i in adjacent[centre] if items[i].kind == "cv_binding"))
        return replace(request, centre=min((i for i in near if items[i].kind == "frame"), default=centre))
    return request


def _adjacency(request: Request) -> dict[int, list[int]]:
    adjacent = defaultdict(list)
    for a, b in request.edges:
        if a != b:
            adjacent[a].append(b)
            adjacent[b].append(a)
    return adjacent


def _neighbours(request: Request) -> dict[int, set[int]]:
    """Relations outside frames: markup stands for the frame that holds it.

    In clouds what a dataset has taken from markup gathers around the dataset, not at the frames.
    """
    items, clouds = request.items, request.strategy == "clouds"
    stands_for = [item.host if _hosted(items, i) or _held(item) else i for i, item in enumerate(items)]
    stands_for = [stands_for[i] for i in stands_for]   # markup in a frame of a deck stands for the deck
    adjacent = defaultdict(set)
    for a, b in request.edges:
        imported = {items[a].kind, items[b].kind} & {"sample", "annotation"}
        if clouds and imported and (stands_for[a], stands_for[b]) != (a, b):
            continue
        a, b = stands_for[a], stands_for[b]
        if a != b:
            adjacent[a].add(b)
            adjacent[b].add(a)
    return adjacent


def _tree(request: Request, free: list[int], adjacent=None) -> tuple[list[int], dict[int, list[int]]]:
    """Nodes from the centre outwards and what hangs on each of them, frames first in time order.

    What many frames share is followed last: a frame hangs on its neighbour or clip, and not on
    a dataset or method both of them use.
    """
    items = request.items
    adjacent = _neighbours(request) if adjacent is None else adjacent

    def by_time(i):
        order = items[i].time if items[i].order is None else items[i].order
        return items[i].kind != "frame", inf if order is None else order, str(items[i].key)

    root = request.centre if request.centre in set(free) else free[0]
    order, children, found = [], defaultdict(list), set()
    for start in (root, *free):
        if start in found:
            continue
        if order:
            children[root].append(start)  # not connected with the centre: around it
        found.add(start)
        queue, shared = deque([start]), deque()
        while queue or shared:
            node = queue.popleft() if queue else shared.popleft()
            order.append(node)
            for other in sorted(adjacent[node] - found, key=by_time):
                found.add(other)
                children[node].append(other)
                (shared if items[other].kind in SHARED else queue).append(other)
    return order, children


def columns(request: Request) -> dict[int, list[int]]:
    """CV of each frame from top to bottom: a processing, its results and the methods it runs.

    A method serves many frames and goes with the one nearest to the centre.
    """
    request = _around_a_frame(request)
    items = request.items
    free = _free(items)
    if not request.parts:
        return _columns(items, *_tree(request, free))
    adjacent, found = _neighbours(request), {}
    for part in _parts(request, free, adjacent):
        found.update(_columns(items, *_tree(replace(request, centre=part[0]), part, adjacent)))
    return found


def _columns(items, order, children) -> dict[int, list[int]]:
    found = {}
    for frame in order:
        if items[frame].kind != "frame":
            continue
        column, below = [], [c for c in reversed(children[frame]) if items[c].kind in _CV]
        while below:
            node = below.pop()
            if items[node].kind not in _CV:
                children[frame].append(node)   # markup without its relation to the frame goes round it
                continue
            column.append(node)
            below += sorted(reversed(children[node]), key=lambda c: items[c].kind != "method")
        if column:
            found[frame] = column
    return found


# --- strata ---------------------------------------------------------------

def _strata(request: Request, free: list[int], check_cancelled) -> dict[int, tuple[float, float]]:
    items, memory = request.items, request.memory
    adjacent = _adjacency(request)
    # Markup is represented by its host frame when bands are attracted to frames.
    proxy = {i: (items[i].host if _hosted(items, i) else i) for i in range(len(items))}
    pos: dict[int, tuple[float, float]] = {}
    frames = [i for i in free if items[i].kind == "frame"]
    _place_frames(items, frames, memory, request.centre, pos)
    check_cancelled()
    frame_bottom = max((pos[i][1] + items[i].size[1] / 2 for i in frames), default=0.3)
    frame_top = min((pos[i][1] - items[i].size[1] / 2 for i in frames), default=-0.3)
    bands = defaultdict(list)
    for i in free:
        if items[i].kind != "frame":
            bands[BANDS.get(items[i].kind, 1)].append(i)
    # Bands closest to the frames first: their x then attracts the next band.
    below = sorted(b for b in bands if b > 0)
    above = sorted((b for b in bands if b < 0), reverse=True)
    for order, start, sign in ((below, frame_bottom, 1), (above, frame_top, -1)):
        edge = start
        for band in order:
            check_cancelled()
            rows = _place_band(items, bands[band], adjacent, proxy, pos, memory)
            height = max(items[i].size[1] for i in bands[band])
            for row, members in enumerate(rows):
                y = edge + sign * (_ROW_GAP + height / 2 + row * (height + _ROW_GAP / 2))
                for i, x in members:
                    pos[i] = (x, y)
            edge += sign * (_ROW_GAP + len(rows) * height + (len(rows) - 1) * _ROW_GAP / 2)
    return pos


def _place_timeline(items, row, centre, pos):
    """Keep ordered slots, reserving room for every new card between two anchors."""
    anchors = [n for n, i in enumerate(row) if i in pos]
    if not anchors:
        anchors = [row.index(centre) if centre in row else 0]
        pos[row[anchors[0]]] = (0.0, 0.0)
    # A reorder may exchange the occupants of slots, never the direction of time.
    slots = sorted(pos[row[n]][0] for n in anchors)
    pos[row[anchors[0]]] = (slots[0], 0.0)
    for left, right, slot in zip(anchors, anchors[1:], slots[1:]):
        x0 = pos[row[left]][0]
        x1 = max(slot, x0 + (right - left) * FRAME_STEP)
        pos[row[right]] = (x1, 0.0)
        start = items[row[left]].order
        span = items[row[right]].order - start
        for n in range(left + 1, right):
            desired = x0 + (x1 - x0) * (items[row[n]].order - start) / span
            lower = pos[row[n - 1]][0] + FRAME_STEP
            upper = x1 - (right - n) * FRAME_STEP
            pos[row[n]] = (max(lower, min(desired, upper)), 0.0)
    for edge, step in ((anchors[0], -1), (anchors[-1], 1)):
        n = edge + step
        while 0 <= n < len(row):
            previous, current = row[n - step], row[n]
            gap = items[current].order - items[previous].order
            pos[current] = (pos[previous][0] + compress(gap), 0.0)
            n += step


def _place_frames(items, frames, memory, centre, pos):
    pos.update((i, memory[items[i].key]) for i in frames if items[i].key in memory)
    timed = sorted((i for i in frames if items[i].order is not None), key=lambda i: items[i].order)
    if timed:
        _place_timeline(items, timed, centre, pos)
    # Standalone images: continue the frame row, wrap below it after twelve.
    rest = [i for i in frames if i not in pos]
    if rest:
        rest.sort(key=lambda i: str(items[i].key))
        row_x = [p[0] for p in pos.values()]
        start = (max(row_x) + FRAME_STEP) if row_x else 0.0
        if 0 <= centre < len(items) and centre in rest:
            rest.remove(centre)
            rest.insert(0, centre)
            if not row_x:
                start = 0.0
        height = max(items[i].size[1] for i in rest)
        for n, i in enumerate(rest):
            pos[i] = (start + (n % 12) * FRAME_STEP, (n // 12) * (height + 0.35))
    _separate_frames(items, timed, [i for i in frames if items[i].order is None], pos)


def _separate_frames(items, timed, frames, pos):
    """Standalone images yield to the timeline row when it grows."""
    taken = [(*pos[i], *items[i].size) for i in timed]
    for i in sorted(frames, key=lambda i: (pos[i][1], pos[i][0])):
        x, y = pos[i]
        w, h = items[i].size
        moved = True
        while moved:
            moved = False
            for tx, ty, tw, th in taken:
                if abs(tx - x) < (tw + w) / 2 + 0.1 and abs(ty - y) < (th + h) / 2 + 0.1:
                    x = tx + (tw + w) / 2 + 0.35
                    moved = True
        pos[i] = (x, y)
        taken.append((x, y, w, h))


def _place_band(items, members, adjacent, proxy, pos, memory):
    targets = []
    for i in members:
        key = items[i].key
        if key in memory:
            targets.append((memory[key][0], i, True))
            continue
        xs = [pos[proxy[j]][0] for j in adjacent.get(i, ()) if proxy[j] in pos]
        if not xs:
            # Second order: attach to a neighbour of a neighbour on another band.
            xs = [pos[proxy[k]][0] for j in adjacent.get(i, ()) for k in adjacent.get(j, ())
                  if proxy[k] in pos]
        targets.append((sum(xs) / len(xs) if xs else 0.0, i, False))
    targets.sort(key=lambda t: (t[0], str(items[t[1]].key)))
    rows: list[list[tuple[int, float]]] = []
    for x, i, _remembered in targets:
        w = items[i].size[0] + 0.12

        def overflow(row):
            last_i, last_x = row[-1]
            return last_x + (items[last_i].size[0] + 0.12 + w) / 2 - x

        # A node may move by half its width before it opens another row.
        fitting = [row for row in rows if overflow(row) <= w * 0.5]
        if fitting:
            fitting[0].append((i, x))
        elif len(rows) < _MAX_SUBROWS:
            rows.append([(i, x)])
        else:
            min(rows, key=overflow).append((i, x))
    return [_sweep(items, row) for row in rows]


def _sweep(items, row):
    """Remove overlaps along one row and keep the row centred on its targets."""
    if not row:
        return row
    gap = 0.12
    xs = [x for _, x in row]
    widths = [items[i].size[0] + gap for i, _ in row]
    out = xs[:]
    for k in range(1, len(out)):
        out[k] = max(out[k], out[k - 1] + (widths[k - 1] + widths[k]) / 2)
    shift = (sum(xs) - sum(out)) / len(out)
    return [(i, x + shift) for (i, _), x in zip(row, out)]


# --- clouds ---------------------------------------------------------------
#
# Each node keeps the nodes that hang only on it (leaves) as a cloud around
# itself; a node with its own followers becomes a satellite with its own cloud,
# placed away from its parent. Clouds are sized bottom-up and pushed apart as
# discs, so the picture is groups around their centres rather than rows. The
# idea follows directory clouds in Gource; nothing of its code is used.
# CV is a list under its frame and moves with it as one body.

_GOLDEN = pi * (3 - sqrt(5))


def _turned(angle: float, side: float) -> float:
    return abs((angle - side + pi) % (2 * pi) - pi)


def _ring_slots(count: int, distance: float, spacing: float, below: bool, timed: bool):
    """(angle, distance, beside) of places around a node: each ring holds as many as fit along it.

    Under a node with CV ``below`` there are none. The ones ``beside`` a frame with a place in time
    are for its neighbours in time, at least ``count`` others are free for anything, from the top
    down: the clip of a frame stands above it.
    """
    slots, room = [], 0
    while room < count:
        around = max(1, int(2 * pi * distance / spacing))
        if timed:
            around = max(4, around - around % 4)   # with places exactly to the left and to the right
            angles = sorted((k / around * 2 * pi - pi / 2 for k in range(around)),
                            key=lambda angle: round(_turned(angle, -pi / 2), 6))
        else:
            angles = [(k + 0.5) / around * 2 * pi - pi / 2 for k in range(around)]
        for angle in angles:
            if below and _turned(angle, pi / 2) < 0.5:
                continue
            beside = timed and min(_turned(angle, 0.0), _turned(angle, pi)) < 0.5
            slots.append((angle, distance, beside))
            room += not beside
        distance += spacing
    return slots


_PART_GAP = 1.6        # frame widths between the parts of a whole project
_PART_SHAPE = 1.7      # width of the whole project for a height of one, as a pane is


def _parts(request: Request, free: list[int], adjacent) -> list[list[int]]:
    """Nodes that relations join, the centre of each part first. The parts go in the order of time."""
    items, found, parts = request.items, set(), []
    for start in free:
        if start in found:
            continue
        found.add(start)
        part = [start]
        for node in part:   # grows as it is read
            new = adjacent[node] - found
            found |= new
            part += sorted(new)
        # What most of the part hangs on: a section, a clip, a dataset. A frame alone is its own centre.
        centre = max(part, key=lambda i: (items[i].kind not in _CV, len(adjacent[i]) if len(part) > 2 else 0,
                                          items[i].kind == "frame", -i))
        part.remove(centre)
        parts.append([centre, *part])

    def by_time(part):
        times = [t for i in part for t in (items[i].order, items[i].time) if t is not None]
        # Many small parts pack better together, after the sections.
        return len(part) <= 6, min(times, default=inf), str(items[part[0]].key)

    return sorted(parts, key=by_time)


def _parts_in_rows(request: Request, free: list[int], check_cancelled, *, adjacent=None, gap=_PART_GAP,
                   width_limit=0.0) -> dict[int, tuple[float, float]]:
    """A whole project as a page: every part is a cloud of its own, the parts stand in rows by time.

    Around one centre the parts of a large project would press into each other. A part seen before
    stays where it is, new ones start a row below everything.
    """
    items, memory = request.items, request.memory
    adjacent = _neighbours(request) if adjacent is None else adjacent
    request = replace(request, placed=request.placed.union(memory))   # only newcomers look for room
    pos, column, fresh, bottom = {}, {}, [], None
    for part in _parts(request, free, adjacent):
        check_cancelled()
        known = [i for i in part if items[i].key in memory]
        if known and items[part[0]].key not in memory:   # its centre is new: among the nodes it has joined
            middle = [sum(memory[items[i].key][axis] for i in known) / len(known) for axis in (0, 1)]
            request = replace(request, memory={**request.memory, items[part[0]].key: tuple(middle)})
        own = _clouds(replace(request, centre=part[0]), part, check_cancelled, adjacent)
        column.update(_columns(items, *_tree(replace(request, centre=part[0]), part, adjacent)))
        left = min(own[i][0] - items[i].size[0] / 2 for i in part)
        right = max(own[i][0] + items[i].size[0] / 2 for i in part)
        top = min(own[i][1] - items[i].size[1] / 2 for i in part)
        low = max(own[i][1] + items[i].size[1] / 2 for i in part)
        if known:
            pos.update(own)
            bottom = low if bottom is None else max(bottom, low)
        else:
            fresh.append((own, left, top, right - left + gap, low - top + gap))
    area = sum(width * height for *_, width, height in fresh)
    limit = max([width_limit, sqrt(area * _PART_SHAPE), *(width for *_, width, _ in fresh)]) * 1.02
    x, y, tallest = 0.0, 0.0 if bottom is None else bottom + gap, 0.0
    for own, left, top, width, height in fresh:
        if x and x + width > limit:
            x, y, tallest = 0.0, y + tallest, 0.0
        for i, (px, py) in own.items():
            pos[i] = px - left + x, py - top + y
        x, tallest = x + width, max(tallest, height)
    if bottom is not None:   # what has joined a part may have met its neighbour
        _separate_discs(request, free, pos, partial(_radius, items), column)
    return pos


def _place_methods(request, free, pos, check_cancelled):
    """Shorten links to new methods without repacking the project or moving remembered nodes."""
    items = request.items
    users = defaultdict(set)
    for source, method in request.uses:
        key = items[method].key
        if key not in request.memory and key not in request.placed:
            users[method].add(items[source].host if _hosted(items, source) else source)
    if not users:
        return

    # Keep even unprocessed methods reserved: a crowded search may leave one at its old spot.
    index = {i: n for n, i in enumerate(free)}
    points = np.array([pos[i] for i in free], dtype=float)
    sizes = np.array([items[i].size for i in free])
    for method in sorted(users, key=lambda i: (-len(users[i]), i)):
        check_cancelled()
        n = index[method]
        links = np.array([pos[i] for i in sorted(users[method])])
        separation = (sizes + sizes[n]) * 0.5 + 0.45
        separation[n] = 0  # its own old position is free
        spot = _method_spot(points[n], links, points, separation, check_cancelled)
        points[n] = spot
        pos[method] = float(spot[0]), float(spot[1])


def _method_spot(current, links, points, separation, check_cancelled):
    """Search around the geometric median, with a bounded grid in frame widths."""
    centre = links.mean(axis=0)
    if len(links) > 2:
        for _ in range(32):
            dx, dy = (links - centre).T
            weights = 1 / np.maximum(np.hypot(dx, dy), 1e-6)
            updated = weights @ links / weights.sum()
            if np.hypot(*(updated - centre)) < 1e-6:
                break
            centre = updated

    distance = np.max(np.abs(points - centre) - separation, axis=1)
    for radius in (1, 2, 4, 8, 16):
        check_cancelled()
        steps = np.arange(-radius, radius + 0.5, 0.5)
        xs, ys = centre[0] + steps, centre[1] + steps
        # A cell is blocked if the same rectangle covers both coordinates.
        # The boolean product avoids a grid x nodes x axes array.
        near = distance < radius
        across = np.abs(xs - points[near, 0, None]) < separation[near, 0, None]
        down = np.abs(ys - points[near, 1, None]) < separation[near, 1, None]
        rows, cols = np.nonzero(~(down.T @ across))
        if len(rows):
            choices = np.column_stack((xs[cols], ys[rows]))
            # Bound temporary storage even for many users and a large last grid.
            best, length = current, np.linalg.norm(links - current, axis=1).sum()
            for start in range(0, len(choices), 64):
                check_cancelled()
                batch = choices[start:start + 64]
                lengths = np.linalg.norm(batch[:, None] - links, axis=2).sum(axis=1)
                k = lengths.argmin()
                if lengths[k] < length:
                    best, length = batch[k], lengths[k]
            return best
    return current


def _radius(items, i, below=0.0, tallest=inf):
    w, h = items[i].size
    return 0.5 * sqrt(w * w + (min(h, tallest) + below) ** 2)


def _clouds(request: Request, free: list[int], check_cancelled, adjacent=None) -> dict[int, tuple[float, float]]:
    items, memory = request.items, request.memory
    order, children = _tree(request, free, adjacent)
    root = order[0]
    column = _columns(items, order, children)
    hung = {node for nodes in column.values() for node in nodes}
    order = [node for node in order if node not in hung]
    children = {node: [c for c in children[node] if c not in hung] for node in order}
    own = partial(_radius, items)

    def rings(node):
        """Leaves of a node, places for them and the radius of the cloud they make."""
        leaves = [c for c in children[node] if not children[c]]
        if not leaves:
            return leaves, [], own(node)
        # One very tall frame gets its room from the neighbours in the end, the cloud is not spread for it.
        size = max(own(c, _COLUMN_START + _COLUMN_STEP * len(column[c]) if c in column else 0.0, 0.75) for c in leaves)
        spacing = 2.15 * request.spread * size
        slots = _ring_slots(len(leaves), own(node) + 0.35 + spacing * 0.55, spacing,
                            node in column, items[node].order is not None)
        return leaves, slots, slots[-1][1] + spacing * 0.5

    # Bottom-up: radius of a node's leaf cloud and of its whole subtree.
    cloud, whole, area = {}, {}, {}
    for node in reversed(order):
        cloud[node] = rings(node)[2]
        satellites = [c for c in children[node] if children[c]]
        # Gource sizes a directory by the square root of everything under it, so a
        # deep chain stays compact instead of growing with its length.
        area[node] = cloud[node] ** 2 + sum(area[c] for c in satellites)
        whole[node] = sqrt(area[node])
    check_cancelled()
    pos = {root: memory.get(items[root].key, (0.0, 0.0))}

    def place(node, x, y):
        """Where the node was seen last, or (x, y). What stood under the centre steps aside for its CV."""
        key = items[node].key
        if key not in memory:
            return x, y
        x, y = memory[key]
        if root in column and key not in request.placed:
            w, h = items[node].size
            dx, dy = x - pos[root][0], y - pos[root][1] - items[root].size[1] / 2
            beside = (w + CHIP[0]) / 2 + 0.12
            if abs(dx) < beside and -h / 2 < dy < _COLUMN_START + _COLUMN_STEP * len(column[root]) + h / 2:
                x = pos[root][0] + copysign(beside, dx)
        return x, y

    # The clip and the groups of a frame go above it, under it stands its CV.
    heading = {root: -pi / 2 if items[root].kind == "frame" else None}
    for node in order:
        x, y = pos[node]
        own_order = items[node].order

        def steps(c):
            """How far a frame stands from this one in time, 0 when that has no meaning."""
            return items[c].order - own_order if None not in (own_order, items[c].order) else 0

        leaves, slots, _ = rings(node)
        satellites = [c for c in children[node] if children[c]]
        timed = [c for c in satellites if steps(c)]
        busy = {steps(c) > 0 for c in timed}
        # Time reads left to right: earlier frames take the places nearest the left, later ones
        # nearest the right (a soft anchor), unless a frame with followers of its own stands there.
        # The rest keep their order: frames around a clip or a method go round it in time.
        for leaf in sorted(leaves, key=lambda c: abs(steps(c)) or inf):
            later = steps(leaf) > 0
            if steps(leaf):
                side = 0.0 if later else pi
                slot = min((s for s in slots if later not in busy or _turned(s[0], side) >= 0.5),
                           key=lambda s: (s[1], _turned(s[0], side)))
            else:
                slot = next(s for s in slots if not s[2])
            slots.remove(slot)
            angle, distance, _ = slot
            pos[leaf] = place(leaf, x + distance * cos(angle), y + distance * sin(angle))
        for sign in (-1, 1):
            members = sorted((c for c in timed if (steps(c) < 0) == (sign < 0)), key=lambda c: abs(steps(c)))
            for k, child in enumerate(members):
                swing = 0.5 * ((k + 1) // 2) * (1 if k % 2 else -1)
                angle = (pi if sign < 0 else 0.0) + swing
                # The nearest frames in time sit beside the frame, as on a timeline row.
                distance = own(node) + own(child) + 0.3 if k < 2 else cloud[node] + cloud[child] + 0.4
                pos[child] = place(child, x + distance * cos(angle), y + distance * sin(angle))
                heading[child] = angle
        satellites = [c for c in satellites if c not in timed]
        if satellites:
            weights = [whole[c] for c in satellites]
            total = sum(weights)
            if heading[node] is None:
                span, start = 2 * pi, -pi / 2
            else:
                span = min(2 * pi * 0.75, pi * 0.6 + 0.35 * len(satellites))
                start = heading[node] - span / 2
            cursor = start
            for child, weight in zip(satellites, weights):
                share = span * weight / total
                angle = cursor + share / 2
                cursor += share
                # Side by side they need room for everything under them, a single one stands close.
                reach = 0.5 * (cloud[child] + whole[child]) if len(satellites) > 1 else cloud[child]
                distance = cloud[node] + reach + 0.4
                pos[child] = place(child, x + distance * cos(angle), y + distance * sin(angle))
                heading[child] = angle
    for frame, nodes in column.items():
        x, y = pos[frame]
        y += items[frame].size[1] / 2 + _COLUMN_START
        for k, node in enumerate(nodes):
            pos[node] = memory.get(items[node].key, (x, y + k * _COLUMN_STEP))
    check_cancelled()
    _separate_discs(request, free, pos, own, column)
    return pos


def _separate_discs(request, free, pos, own, column):
    """Push overlapping nodes apart. Remembered nodes barely move (spatial memory), those the
    user has placed not at all. A frame and the CV under it move as one body."""
    items, index = request.items, list(free)
    if len(index) < 2:
        return
    p = np.array([pos[i] for i in index], dtype=float)
    radius = np.array([own(i) * 0.92 for i in index])
    weight = np.array([0.0 if items[i].key in request.placed else 0.08 if items[i].key in request.memory else 1.0
                       for i in index])
    # Break ties only at coincident centres. Perturbing every remembered position
    # here accumulates a visible drift over repeated seeks and filter changes.
    seen = set()
    for n, i in enumerate(index):
        if pos[i] in seen:
            p[n] += np.array((cos(n * _GOLDEN), sin(n * _GOLDEN))) * 1e-3
        seen.add(pos[i])
    need = radius[:, None] + radius[None, :] + 0.12
    place = {i: n for n, i in enumerate(index)}
    body = np.arange(len(index))
    for frame, nodes in column.items():
        body[[place[node] for node in nodes]] = place[frame]
    together = body[:, None] == body[None, :]
    apart = [n for n, i in enumerate(index) if items[i].key in request.placed]
    body[apart] = apart   # CV the user has put elsewhere does not pull its frame
    for _ in range(80):
        delta = p[:, None, :] - p[None, :, :]
        distance = np.maximum(np.sqrt(np.einsum("ijk,ijk->ij", delta, delta)), 1e-6)
        overlap = np.clip(need - distance, 0, None)
        overlap[together] = 0
        if overlap.max() < 0.03:
            break
        push = np.zeros_like(p)
        np.add.at(push, body, np.einsum("ijk,ij->ik", delta, overlap / (2 * distance)))
        # The mean over the pushed parts of a body, their sum would throw it past its place.
        parts = np.maximum(np.bincount(body, overlap.any(axis=1), len(index)), 1)
        p += (push * (weight / parts)[:, None])[body]
    for n, i in enumerate(index):
        pos[i] = (float(p[n][0]), float(p[n][1]))


# --- page -----------------------------------------------------------------

_PAGE_GAP = (0.5, 0.72)    # between frames and decks, below them with room for a name
_BELOW_PAGE = 1.1


def _page(request: Request, free: list[int], check_cancelled) -> dict[int, tuple[float, float]]:
    """Frames and decks in rows, by time as in a text. What is not a picture stands below them.

    A card seen before stays where it is, a new one goes on after the last row.
    """
    items, memory = request.items, request.memory
    hung = columns(request)
    cards = sorted((i for i in free if items[i].kind in {"frame", "clip", "clip_group"}),
                   key=lambda i: (inf if items[i].order is None else items[i].order, str(items[i].key)))
    across, down = (gap * request.spread for gap in _PAGE_GAP)
    column = {i: _COLUMN_START + _COLUMN_STEP * len(hung[i]) for i in hung}

    def box(i, x, y):
        w, h = items[i].size
        return x - w / 2, y - h / 2, x + w / 2, y + h / 2 + column.get(i, 0.0)

    pos, taken, fresh = {}, [], []
    for i in cards:
        spot = memory.get(items[i].key)
        own = box(i, *spot) if spot else None
        # A deck that has grown may have met its neighbour. What the user has placed stays anyway.
        if own is None or items[i].key not in request.placed and any(
                own[0] < b[2] and b[0] < own[2] and own[1] < b[3] and b[1] < own[3] for b in taken):
            fresh.append(i)
            continue
        pos[i] = spot
        taken.append(own)
    check_cancelled()
    left = min((b[0] for b in taken), default=0.0)
    area = sum((items[i].size[0] + across) * (items[i].size[1] + column.get(i, 0.0) + down) for i in cards)
    widest = max((items[i].size[0] + across for i in cards), default=0.0)
    right = max((b[2] for b in taken), default=left + max(sqrt(area * _PART_SHAPE), widest) * 1.03)
    row, x = [], left
    if taken:   # go on in the row of the lowest card
        last = max(pos, key=lambda i: (pos[i][1], pos[i][0]))
        middle = pos[last][1]
        end = max(b[2] for b in taken if b[1] < middle < b[3]) + across
        while fresh and end + items[fresh[0]].size[0] <= right + 1e-6:
            i = fresh[0]
            spot = end + items[i].size[0] / 2, middle
            pos[i] = spot
            taken.append(box(i, *spot))
            end += items[i].size[0] + across
            fresh.pop(0)
    top = max((b[3] for b in taken), default=-down) + down

    def close(row, top):
        """Cards of a row share its middle. Returns where the next row starts."""
        middle = top + max(items[i].size[1] for i, _ in row) / 2
        for i, start in row:
            pos[i] = start + items[i].size[0] / 2, middle
        return max(box(i, *pos[i])[3] for i, _ in row) + down

    for i in fresh:
        if row and x + items[i].size[0] > right + 1e-6:
            top, row, x = close(row, top), [], left
        row.append((i, x))
        x += items[i].size[0] + across
    if row:
        top = close(row, top)
    for frame, nodes in hung.items():
        x, y = pos[frame][0], pos[frame][1] + items[frame].size[1] / 2 + _COLUMN_START
        for k, node in enumerate(nodes):
            pos[node] = memory.get(items[node].key, (x, y + k * _COLUMN_STEP))
    rest = [i for i in free if i not in pos]
    if rest:
        check_cancelled()
        within = set(rest)
        adjacent = defaultdict(set, {i: others & within for i, others in _neighbours(request).items() if i in within})
        placed = _parts_in_rows(replace(request, strategy="clouds"), rest, check_cancelled,
                                adjacent=adjacent, gap=0.7, width_limit=right - left)
        # They step aside as the page grows, the ones the user has placed do not.
        shift = top - down + _BELOW_PAGE - min(placed[i][1] - items[i].size[1] / 2 for i in rest)
        if not any(items[i].key in memory for i in rest):
            aside = left - min(placed[i][0] - items[i].size[0] / 2 for i in rest)
        else:
            aside, shift = 0.0, max(0.0, shift)
        for i in rest:
            fixed = items[i].key in request.placed
            pos[i] = placed[i] if fixed else (placed[i][0] + aside, placed[i][1] + shift)
    return pos


# --- radial ---------------------------------------------------------------

def _radial(request: Request, free: list[int]) -> dict[int, tuple[float, float]]:
    order, children = _tree(request, free)
    root = order[0]
    origin = request.memory.get(request.items[root].key, (0.0, 0.0))
    leaves = {}
    for node in reversed(order):
        leaves[node] = max(1, sum(leaves[c] for c in children[node]))
    depth = {root: 0}
    angle = {root: (0.0, 2 * pi)}
    pos = {root: origin}
    for node in order:
        start, span = angle[node]
        for child in children[node]:
            depth[child] = depth[node] + 1
            share = span * leaves[child] / leaves[node]
            angle[child] = (start, share)
            middle = start + share / 2
            radius = 1.6 * request.spread * depth[child]
            pos[child] = (origin[0] + radius * cos(middle), origin[1] + radius * sin(middle))
            start += share
    return pos


# --- force ----------------------------------------------------------------

def _force(request: Request, free: list[int], check_cancelled) -> dict[int, tuple[float, float]]:
    items = request.items
    index = {i: n for n, i in enumerate(free)}
    seed = _radial(request, free)
    p = np.array([request.memory.get(items[i].key, seed[i]) for i in free], dtype=float)
    remembered = np.array([items[i].key in request.memory for i in free])
    anchor = p.copy()
    edges = np.array([(index[a], index[b]) for a, others in _neighbours(request).items() for b in sorted(others)
                      if a < b], dtype=int).reshape(-1, 2)
    n = len(free)
    k = 1.4 * request.spread
    temperature = 1.0
    for step in range(160):
        if step % 20 == 0:
            check_cancelled()
        delta = p[:, None, :] - p[None, :, :]
        distance = np.sqrt((delta ** 2).sum(-1)) + 1e-6
        force = (delta / distance[..., None] * (k * k / distance)[..., None]).sum(1)
        if len(edges):
            d = p[edges[:, 0]] - p[edges[:, 1]]
            length = np.sqrt((d ** 2).sum(-1)) + 1e-6
            pull = d * (length / k)[:, None]
            np.add.at(force, edges[:, 0], -pull)
            np.add.at(force, edges[:, 1], pull)
        # Remembered nodes are held by a spring to their place: spatial memory.
        force[remembered] += (anchor[remembered] - p[remembered]) * 4.0
        size = np.sqrt((force ** 2).sum(-1)) + 1e-9
        p += force / size[:, None] * np.minimum(size, temperature)[:, None]
        temperature = max(0.02, temperature * 0.97)
    if n and 0 <= request.centre < len(items) and request.centre in index:
        # Keep the centre where it was so the camera does not jump.
        c = index[request.centre]
        target = request.memory.get(items[request.centre].key, (0.0, 0.0))
        p += np.array(target) - p[c]
    return {i: (float(p[index[i]][0]), float(p[index[i]][1])) for i in free}


# --- metrics for the comparison --------------------------------------------

def metrics(request: Request, positions: Mapping) -> dict[str, float]:
    """Overlaps, crossings and edge length spread of one result."""
    items = request.items
    # Markup inside its own frame is containment, not an overlap.
    boxes = [(positions[it.key], it.size) for i, it in enumerate(items)
             if it.key in positions and not _hosted(items, i)]
    overlaps = 0
    for a in range(len(boxes)):
        (ax, ay), (aw, ah) = boxes[a]
        for b in range(a + 1, len(boxes)):
            (bx, by), (bw, bh) = boxes[b]
            if abs(ax - bx) < (aw + bw) / 2 and abs(ay - by) < (ah + bh) / 2:
                overlaps += 1
    segments = [(positions[items[a].key], positions[items[b].key]) for a, b in request.edges
                if items[a].key in positions and items[b].key in positions]
    lengths = [sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2) for (x1, y1), (x2, y2) in segments]
    mean = sum(lengths) / len(lengths) if lengths else 0.0
    spread = sqrt(sum((v - mean) ** 2 for v in lengths) / len(lengths)) / mean if mean else 0.0
    return {"overlaps": float(overlaps), "crossings": float(_crossings(segments)),
            "edge_spread": spread, "mean_edge": mean}


def _crossings(segments) -> int:
    if len(segments) < 2:
        return 0
    s = np.array([[a[0], a[1], b[0], b[1]] for a, b in segments], dtype=float)
    p, r = s[:, :2], s[:, 2:] - s[:, :2]
    q, t = p[None, :, :], r[None, :, :]
    cross = r[:, None, 0] * t[..., 1] - r[:, None, 1] * t[..., 0]
    qp = q - p[:, None, :]
    with np.errstate(divide="ignore", invalid="ignore"):
        u = (qp[..., 0] * t[..., 1] - qp[..., 1] * t[..., 0]) / cross
        v = (qp[..., 0] * r[:, None, 1] - qp[..., 1] * r[:, None, 0]) / cross
    hit = (np.abs(cross) > 1e-9) & (u > 1e-6) & (u < 1 - 1e-6) & (v > 1e-6) & (v < 1 - 1e-6)
    return int(np.triu(hit, 1).sum())


def displacement(before: Mapping, after: Mapping) -> float:
    """Mean movement of nodes present in both results: the stability measure."""
    common = before.keys() & after.keys()
    if not common:
        return 0.0
    return sum(sqrt((before[k][0] - after[k][0]) ** 2 + (before[k][1] - after[k][1]) ** 2)
               for k in common) / len(common)
