"""Screen-space titles and timed changes of detail in the Canvas map."""

from __future__ import annotations

from typing import Callable, Iterable

from PySide6.QtCore import QRectF, QSizeF, Qt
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


def title_row(rect: QRectF, occupied: list[QRectF], cards: Callable[[QRectF], Iterable[QRectF]] = lambda reach: (),
              rows=TITLE_ROWS) -> int | None:
    """Keep the original horizontal anchor. Try nearby lines before hiding a title.

    ``cards`` gives the pictures that meet a rectangle, they are in the way too. The place found
    joins ``occupied``.
    """
    height = rect.height()
    text = rect.adjusted(4, 0.5, -4, -0.5)   # neighbours may touch and share the margin beside the letters
    reach = text.adjusted(0, min(rows) * height, 0, max(rows) * height)
    near = [*(other for other in occupied if other.intersects(reach)), *cards(reach)]
    for row in rows:
        candidate = text.translated(0, row * height)
        if not any(candidate.intersects(other) for other in near):
            occupied.append(rect.translated(0, row * height))
            return row
    return None
