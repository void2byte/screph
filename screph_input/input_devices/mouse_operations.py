"""Pure integer-pixel input regions and sampling; no device or GUI dependency."""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass
import math
import random

from .capabilities import integer


@dataclass(frozen=True)
class InputArea:
    """Validated rectangular, circular or polygonal region in physical pixels."""
    bounds: tuple[int, int, int, int]
    spans: tuple[tuple[int, int, int], ...]
    specification: object

    def to_spec(self):
        return deepcopy(self.specification)

    def contains(self, point):
        px, py = point
        if not self.spans:
            x, y, w, h = self.bounds
            return x <= px < x+w and y <= py < y+h
        return any(y == py and left <= px <= right for y, left, right in self.spans)

    def representative_point(self):
        """Deterministic interior point for recording; never a hole's centre."""
        x, y, w, h = self.bounds
        center = x+w//2, y+h//2
        if self.contains(center):
            return center
        candidates = ((max(left, min(center[0], right)), row) for row, left, right in self.spans)
        return min(candidates, key=lambda p: (p[0]-center[0])**2+(p[1]-center[1])**2)

    def translated(self, dx, dy):
        dx, dy = integer(dx, 'area dx'), integer(dy, 'area dy')
        spec = self.to_spec()
        if isinstance(spec, tuple):
            x, y, w, h = spec
            spec = x+dx, y+dy, w, h
        elif spec['shape'] == 'circle':
            spec['center'] = spec['center'][0]+dx, spec['center'][1]+dy
        else:
            spec['points'] = tuple((x+dx, y+dy) for x, y in spec['points'])
            spec['holes'] = tuple(tuple((x+dx, y+dy) for x, y in ring) for ring in spec['holes'])
        x, y, w, h = self.bounds
        return InputArea((x+dx, y+dy, w, h),
                         tuple((row+dy, left+dx, right+dx) for row, left, right in self.spans), spec)

    def sample(self):
        x, y, width, height = self.bounds
        center_x, center_y = x+width//2, y+height//2
        # Preserve centre bias. A finite span draw also handles thin/concave areas.
        for _ in range(16):
            if random.random() < 0.7:
                px = int(center_x + random.gauss(0, max(1.0, (width//2)/3)))
                py = int(center_y + random.gauss(0, max(1.0, (height//2)/3)))
            else:
                px, py = random.randint(x, x+width-1), random.randint(y, y+height-1)
            point = max(x, min(px, x+width-1)), max(y, min(py, y+height-1))
            if self.contains(point):
                return point
        cumulative, total = [], 0
        for _, left, right in self.spans:
            total += right-left+1
            cumulative.append(total)
        offset = random.randrange(total)
        index = bisect_right(cumulative, offset)
        row, left, _ = self.spans[index]
        previous = cumulative[index-1] if index else 0
        return left+offset-previous, row


def _points(values):
    result = tuple((integer(x, 'area x'), integer(y, 'area y')) for x, y in values)
    if len(result) < 3:
        raise ValueError('Polygon needs at least three points')
    return result


def _row_intervals(ring, y):
    cuts = []
    for (x1, y1), (x2, y2) in zip(ring, (*ring[1:], ring[0])):
        if (y1 <= y < y2) or (y2 <= y < y1):
            cuts.append(x1+(y-y1)*(x2-x1)/(y2-y1))
    cuts.sort()
    return [(math.ceil(start-0.5), math.ceil(end-0.5)-1)
            for start, end in zip(cuts[::2], cuts[1::2]) if math.ceil(end-0.5) > math.ceil(start-0.5)]


def parse_area(area):
    """Tuple/rect dict, circle {center,radius}, or polygon {points,holes}.

    Polygon membership uses pixel centres and even-odd fill; holes subtract.
    Empty shapes fail; they are never replaced by their bounding rectangle.
    """
    if isinstance(area, InputArea):
        return area
    if not isinstance(area, dict) or area.get('shape', 'rect') == 'rect':
        values = (area[name] for name in ('x', 'y', 'width', 'height')) if isinstance(area, dict) else area
        x, y, w, h = values
        bounds = (integer(x, 'area x'), integer(y, 'area y'),
                  integer(w, 'area width', minimum=1), integer(h, 'area height', minimum=1))
        return InputArea(bounds, (), bounds)
    if area['shape'] == 'circle':
        cx, cy = (integer(v, 'circle centre') for v in area['center'])
        radius = integer(area['radius'], 'circle radius', minimum=1)
        rows = []
        for dy in range(-radius, radius+1):
            dx = math.isqrt(radius*radius-dy*dy)
            rows.append((cy+dy, cx-dx, cx+dx))
        return InputArea((cx-radius, cy-radius, 2*radius+1, 2*radius+1), tuple(rows),
                         dict(shape='circle', center=(cx, cy), radius=radius))
    if area['shape'] != 'polygon':
        raise ValueError('Area shape must be rect, circle or polygon')
    points = _points(area['points'])
    holes = tuple(_points(ring) for ring in area.get('holes', ()))
    xs, ys = zip(*points)
    rows = []
    for y in range(min(ys), max(ys)):
        intervals = _row_intervals(points, y+0.5)
        for hole in holes:
            for cut_left, cut_right in _row_intervals(hole, y+0.5):
                clipped = []
                for left, right in intervals:
                    if cut_right < left or cut_left > right:
                        clipped.append((left, right))
                    else:
                        if left < cut_left: clipped.append((left, cut_left-1))
                        if right > cut_right: clipped.append((cut_right+1, right))
                intervals = clipped
        rows.extend((y, left, right) for left, right in intervals)
    if not rows:
        raise ValueError('Polygon contains no clickable pixels')
    return InputArea((min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)), tuple(rows),
                     dict(shape='polygon', points=points, holes=holes))


def parse_avoid_areas(avoid) -> tuple[InputArea, ...]:
    """Normalize one desktop area or a sequence of areas before dispatch."""
    if avoid is None:
        return ()
    if isinstance(avoid, (InputArea, dict)):
        avoid = (avoid,)
    elif isinstance(avoid, Sequence) and not isinstance(avoid, (str, bytes, bytearray)):
        # A flat (x, y, width, height) is one rectangle, even when supplied as a list.
        if avoid and not isinstance(avoid[0], (InputArea, dict, Sequence)):
            avoid = (avoid,)
    else:
        raise ValueError('avoid must be one area or a sequence of areas')
    try:
        return tuple(parse_area(item) for item in avoid)
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError('Invalid area in avoid') from exc


def _merge_intervals(spans):
    merged = []
    for left, right in sorted(spans):
        if merged and left <= merged[-1][1] + 1:
            merged[-1] = merged[-1][0], max(merged[-1][1], right)
        else:
            merged.append((left, right))
    return merged


def _blocked_rows(areas, rect, pad):
    """Union of the actual pixel spans, including holes, clipped before expansion."""
    left, top, right, bottom = rect
    rows = {}
    for area in areas:
        x, y, w, h = area.bounds
        if x >= right + pad or x + w <= left - pad or y >= bottom + pad or y + h <= top - pad:
            continue
        if not area.spans:
            for row in range(max(y - pad, top), min(y + h + pad, bottom)):
                rows.setdefault(row, []).append((max(left, x - pad), min(right - 1, x + w - 1 + pad)))
            continue
        for row, a, b in area.spans:
            if b + pad < left or a - pad >= right:
                continue
            span = max(left, a - pad), min(right - 1, b + pad)
            for py in range(max(row - pad, top), min(row + pad + 1, bottom)):
                rows.setdefault(py, []).append(span)
    return {y: _merge_intervals(spans) for y, spans in rows.items()}


def _open_row(rows, y, rect):
    left, _, right, _ = rect
    for a, b in rows.get(y, ()):
        if left < a:
            yield y, left, a - 1
        left = b + 1
    if left < right:
        yield y, left, right - 1


def move_target_point(area: InputArea, avoid: tuple[InputArea, ...], *, recording=False):
    """Project a covered sample onto the nearest free part of the target, if any."""
    point = area.representative_point() if recording else area.sample()
    x, y, width, height = area.bounds
    if not avoid or (width, height) == (1, 1) or not any(a.contains(point) for a in avoid):
        return point
    bounds = x, y, x + width, y + height
    blocked = _blocked_rows(avoid, bounds, 0)
    spans = area.spans or ((row, x, x + width - 1) for row in range(y, y + height))
    best, cost = point, math.inf
    for row, left, right in spans:
        dy = row - point[1]
        if dy * dy >= cost:
            continue
        for _, a, b in _open_row(blocked, row, bounds):
            lo, hi = max(left, a), min(right, b)
            if lo <= hi:
                px = min(max(point[0], lo), hi)
                dist = (px - point[0]) ** 2 + dy * dy
                if dist < cost:
                    best, cost = (px, row), dist
    return best


def _get_random_point_in_area(area):
    return parse_area(area).sample()

