"""A deck of frames on the map: overlapping cards from far away, cards side by side close up.

Pure geometry. A deck takes the same room at every zoom, so opening it moves nothing else. Its
cards part while the camera comes closer and never get smaller on the way.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil, log

from PySide6.QtCore import QPointF, QRectF, QSizeF

CARDS = 8            # cards seen in a folded deck, the rest come out as it opens
_STEP = 0.3          # how far a card shows from under the next one, in frame widths
_ROOM = 0.62         # height of a folded deck
_NAME = 0.08         # room for a name below an open card
_SHARE = 0.92        # of its cell that an open card takes
_FILL = 0.86         # of the pane that an open deck takes
_TURNS = (-5.0, 4.0, -2.5, 5.5, -4.0, 3.0, -5.5, 2.0)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def smooth(t: float) -> float:
    t = clamp(t)
    return t * t * (3 - 2 * t)


def mix(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def fitted(aspect: float, width: float, height: float) -> tuple[float, float]:
    """The largest card of these proportions inside ``width`` x ``height``."""
    width = min(width, height / aspect)
    return width, width * aspect


def deck_size(count: int) -> tuple[float, float]:
    """Room of a deck on the map, in frame widths."""
    return 1 + _STEP * (min(count, CARDS) - 1), _ROOM


@dataclass(frozen=True, slots=True)
class DeckPlan:
    """How one deck opens. Lengths are in frame widths, scales in pixels of a frame width."""

    width: float                             # of the deck
    card: float                              # width of every card in the folded deck
    aspect: float                            # and its height for a width of one
    shown: frozenset[int]                    # cards seen in the folded deck
    sizes: tuple[tuple[float, float], ...]   # open cards
    spots: tuple[tuple[float, float], ...]   # their centres from the middle of the deck
    reach: float                             # height of the open deck
    closed: float                            # up to this scale the deck is folded
    opened: float                            # from this one its cards lie side by side
    power: float

    def spread(self, scale: float) -> float:
        """How far the cards have parted, 0..1. Their size on screen only grows on the way."""
        if scale <= self.closed:
            return 0.0
        if scale >= self.opened:
            return 1.0
        cell = max(width for width, _ in self.sizes)
        return clamp((self.card - self.card * (scale / self.closed) ** (self.power - 1)) / (self.card - cell))

    def place(self, k: int, centre: QPointF, scale: float, t: float) -> tuple[QRectF, float, float]:
        """Card ``k`` on screen, its turn in degrees and its opacity, for a deck open by ``t``."""
        along = k / (len(self.sizes) - 1) - 0.5
        (x, y), (w, h) = self.spots[k], self.sizes[k]
        w, h = mix(self.card, w, t) * scale, mix(self.card * self.aspect, h, t) * scale
        x = centre.x() + mix(along * (self.width - self.card), x, t) * scale
        y = centre.y() + y * t * scale
        return (QRectF(x - w / 2, y - h / 2, w, h), _TURNS[k % len(_TURNS)] * (1 - t),
                1.0 if k in self.shown else clamp(4 * t))

    def folded(self, centre: QPointF, scale: float) -> QRectF:
        w, h = self.width * scale, self.card * self.aspect * scale
        return QRectF(centre.x() - w / 2, centre.y() - h / 2, w, h)


def deck_plan(aspects: list[float], pane: QSizeF, room: QSizeF, closed: float, handoff: float) -> DeckPlan:
    """Open the deck so that all of it fits ``room``: any card can be aimed at without dragging.

    ``closed`` is the scale at which the whole project is in view. ``handoff`` is the share of the
    pane an open frame takes when Canvas gives the camera to the map: the deck is open by then, so
    the frame leaves for the place its card has.
    """
    count = len(aspects)
    width, _ = deck_size(count)
    aspect = clamp(sum(min(1.0, value) for value in aspects) / count, 0.4, 0.72)
    card = min(1.0, _ROOM / aspect)

    def fits(columns):
        """The largest scale at which that many columns are in the room."""
        rows = ceil(count / columns)
        return _FILL * min(room.width() / width, room.height() / (rows * (width / columns * aspect + _NAME) + 0.12))

    def seen(columns):
        return width / columns * _SHARE * fits(columns)

    choices = range(count, 0, -1)
    enough = min(max(map(seen, choices)), max(150.0, 0.95 * card * closed))
    columns = next(c for c in choices if seen(c) >= enough * (1 - 1e-9))
    rows, cell = ceil(count / columns), width / columns
    line = cell * aspect + _NAME
    side = min(cell * _SHARE, card * 0.95)
    sizes = tuple(fitted(value, side, side * aspect * 1.04) for value in aspects)
    opened = max(closed * 1.25, min(fits(columns), closed * (card / side) ** 1.3))
    limit = 0.95 * handoff * min(pane.width() / side, pane.height() / (side * aspect * 1.04))
    if opened > limit:
        opened, closed = limit, min(closed, limit / 1.25)
    widest = max(w for w, _ in sizes)
    seen_cards = min(count, CARDS)
    return DeckPlan(
        width, card, aspect, frozenset(round(k * (count - 1) / (seen_cards - 1)) for k in range(seen_cards)), sizes,
        tuple((((k % columns) + 0.5) * cell - width / 2, (k // columns - (rows - 1) / 2) * line - _NAME / 2)
              for k in range(count)),
        rows * line, closed, opened, log(widest * opened / (card * closed)) / log(opened / closed))
