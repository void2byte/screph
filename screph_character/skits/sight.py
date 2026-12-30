"""What was found inside the frame. The findings come from the caller, this package has no computer vision."""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPixmap, QPolygonF


@dataclass(frozen=True)
class Word:
    """A recognized piece of text and its own cut-out of the picture."""

    text: str
    score: float
    area: QRectF
    picture: QPixmap


@dataclass(frozen=True)
class Sight:
    """All places are shares of the frame: (0, 0) is its upper left corner, (1, 1) the lower right."""

    edges: tuple[QPolygonF, ...] = ()  # the lines of the Canny detector
    circle: QRectF | None = None
    ripples: float = 0.  # 1 when the edges lie like waves on water
    skyline: tuple[QPointF, ...] = ()  # the upper outline, when something stands in the frame
    words: tuple[Word, ...] = field(default=())
    change: tuple[str, str] = ("50", "150")  # the value of a parameter before and after an edit

    @property
    def length(self):
        """How much is drawn: the length of all edges, 1 is one side of the frame."""
        lines = (line.toList() for line in self.edges)
        return sum(abs(b.x() - a.x()) + abs(b.y() - a.y()) for line in lines for a, b in zip(line, line[1:]))

    @property
    def kind(self):
        """What the frame holds, the most telling finding first."""
        if len(self.words) >= 2 or sum(len(word.text) for word in self.words) >= 5:
            return "words"
        if self.circle is not None:
            return "circle"
        if self.ripples > .5:
            return "ripples"
        if self.length < 1.:
            return "nothing"
        return "skyline" if self.skyline else "edges"
