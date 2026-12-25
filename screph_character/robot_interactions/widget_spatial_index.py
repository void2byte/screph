"""Small parent-pixel spatial hash; GUI geometry remains owned by WidgetWorld."""
from collections import defaultdict
import math

from .geometry import Rect


class WidgetSpatialIndex:
    def __init__(self, cell_size=128):
        self.cell_size = cell_size
        self._cells = defaultdict(set)
        self._rects = {}
        self._memberships = {}

    def _coordinates(self, rect):
        if rect.width <= 0 or rect.height <= 0:
            return
        for x in range(math.floor(rect.left / self.cell_size), math.floor(rect.right / self.cell_size) + 1):
            for y in range(math.floor(rect.top / self.cell_size), math.floor(rect.bottom / self.cell_size) + 1):
                yield x, y

    def remove(self, identity):
        for cell in self._memberships.pop(identity, ()):
            values = self._cells[cell]
            values.discard(identity)
            if not values:
                del self._cells[cell]
        self._rects.pop(identity, None)

    def update(self, identity, rect):
        if self._rects.get(identity) == rect:
            return
        self.remove(identity)
        if rect is None or rect.width <= 0 or rect.height <= 0:
            return
        cells = tuple(self._coordinates(rect))
        self._rects[identity] = rect
        self._memberships[identity] = cells
        for cell in cells:
            self._cells[cell].add(identity)

    def near(self, region):
        candidates = set()
        for cell in self._coordinates(region):
            candidates.update(self._cells.get(cell, ()))
        return tuple(identity for identity in candidates if self._rects[identity].intersects(region))

    def clear(self):
        self._cells.clear()
        self._rects.clear()
        self._memberships.clear()
