"""Pure integer-pixel input regions and sampling; no device or GUI dependency."""
from __future__ import annotations

from bisect import bisect_right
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


def _get_random_point_in_area(area):
    return parse_area(area).sample()

