"""Screen-space titles and timed changes of detail in the Canvas map."""

from __future__ import annotations

from math import floor

from PySide6.QtCore import QSizeF, Qt
from PySide6.QtGui import QFontMetrics


class DetailTransitions:
    """One clock for the visible scene. Retarget from the current value on reversal."""

    DURATION = 0.22

    def __init__(self):
        self._previous = {}
        self._values = {}
        self._still = False
        self.active = False

    def begin(self, now: float, *, still: bool = False):
        """``still``: every detail is at its target at once, no frame is drawn for a transition."""
        self._now, self._still = now, still
        self._previous, self._values = self._values, {}
        self.active = False

    def blend(self, key, target: float) -> float:
        """Sample once per key and paint. Unseen keys start at their natural detail."""
        if self._still:
            return target
        start, end, since = self._previous.get(key, (target, target, self._now))
        value = end
        if start != end:
            t = min(1.0, (self._now - since) / self.DURATION)
            value = start + (end - start) * t * t * (3 - 2 * t)
            if t >= 1.0:
                start = value = end
        if target != end:
            start, since = value, self._now
        self._values[key] = (start, target, since)
        if start != target:
            self.active = True
        return value


def title_line(metrics: QFontMetrics, text: str, pane_width: int) -> tuple[str, QSizeF]:
    """Measure a single line in logical pixels, independent of world zoom."""
    limit = min(260, max(1, pane_width // 2))
    # Names differ at both ends: a file by its date, CV by the number of elements after the method.
    line = metrics.elidedText(" ".join(text.split()), Qt.TextElideMode.ElideMiddle, limit)
    return line, QSizeF(metrics.horizontalAdvance(line) + 8, metrics.height() + 4)


TITLE_ROWS = (0, 1, -1, 2, -2)   # lines a title may move by, in the order they are tried
LIST_ROWS = tuple(range(9))      # the same for a line of a list, it stays in order


class OccupiedRows:
    """Cards, dots and earlier names indexed by horizontal bands in pane coordinates."""

    BAND = 32

    def __init__(self, boxes=()):
        self.bands = {}
        for rect in boxes:
            self.add(rect)

    def add(self, rect, pile=-1):
        return self.add_box(*rect.getCoords(), pile)

    def add_box(self, left, top, right, bottom, pile=-1):
        box = [left, top, right, bottom, pile]
        for band in range(floor(top / self.BAND), floor(bottom / self.BAND) + 1):
            self.bands.setdefault(band, []).append(box)
        return box

    def overlaps(self, x1, y1, x2, y2, own=None):
        for band in range(floor(y1 / self.BAND), floor(y2 / self.BAND) + 1):
            for left, top, right, bottom, pile in self.bands.get(band, ()):
                if left < x2 and right > x1 and top < y2 and bottom > y1 and pile != own:
                    return True
        return False

    def place(self, x1, y1, x2, y2, rows, own, dot):
        """Try the same lines in order. A placed title replaces its own dot."""
        if dot is not None:
            previous, dot[0] = dot[0], float("inf")
        height = y2 - y1
        # Neighbours can share the empty margin around the letters.
        x1, y1, x2, y2 = x1 + 4, y1 + 0.5, x2 - 4, y2 - 0.5
        for row in rows:
            first, last = y1 + row * height, y2 + row * height
            if not self.overlaps(x1, first, x2, last, own):
                return row
        if dot is not None:
            dot[0] = previous
        return None
