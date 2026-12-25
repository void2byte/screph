"""Pictures above a map node: where they lie and which of them fit.

The size of a picture is never cut here, the wheel opens a frame by making its picture large.
When there is no room for all of them, some are left out.
"""

from __future__ import annotations

from math import cos, pi, sin
from typing import Iterable, Sequence

from PySide6.QtCore import QRectF

TURNS = (-5.0, 4.0, -2.5, 6.0, -3.5)  # degrees of the pictures in a folded pile
PANE_SHARE = 0.5                      # of the pane that several pictures of one node may take


def picture_cells(x: float, bottom: float, width: float, aspects: Sequence[float],
                  spread: float) -> list[tuple[QRectF, float, float]]:
    """(card, turn, opacity) of each picture, the one on top first. None reaches below ``bottom``.

    ``spread`` 0 is a folded pile. At 1 the first picture stands over the name of the node and
    the others fill the half-plane above it.
    """
    cells = []
    for k, aspect in enumerate(aspects):
        alpha = 1.0 if k < 4 else min(1.0, spread * (len(aspects) - 4) - (k - 4))
        if alpha <= 0.0:
            break
        height = width * aspect
        pile = min(k, 3) * 4.0 * (1 - spread)
        # Steps of the golden section share out the half-plane evenly for any number of pictures.
        angle = pi * (k * 0.618034 % 1.0)
        reach = width * 0.8 * k ** 0.5 * spread
        card = QRectF(x - width / 2 + pile + cos(angle) * reach,
                      bottom - height - pile - sin(angle) * reach * 0.8, width, height)
        cells.append((card, TURNS[k % len(TURNS)] * (1 - spread), alpha))
    return cells


def united(cards: Iterable[QRectF]) -> QRectF:
    area = QRectF()
    for card in cards:
        area = area.united(card)
    return area


def fitting(cards: Sequence[QRectF], pane_area: float, large: Iterable[QRectF],
            taken: Iterable[tuple[QRectF, Sequence[QRectF]]], aimed: int = -1) -> set[int]:
    """Which pictures of a node are shown.

    A picture gives way to frames at a working size (``large``) and to the pictures of nodes nearer
    to the centre (``taken``: their common area and the cards). Several pictures together leave
    half of the pane free. The one the wheel is turned over (``aimed``) stays in any case.
    """
    whole = united(cards)
    near = [card for card in large if card.intersects(whole)]
    near += (card for area, group in taken if area.intersects(whole) for card in group)
    limit = PANE_SHARE * pane_area
    kept, area = set(), QRectF()
    for k in sorted(range(len(cards)), key=lambda k: k != aimed):
        card = cards[k]
        if k != aimed and any(card.intersects(other) for other in near):
            continue
        grown = area.united(card)
        if kept and grown.width() * grown.height() > limit:
            break
        kept.add(k)
        area = grown
    return kept
