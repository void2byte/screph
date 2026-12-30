"""Outlines of a change which is offered and not made yet: as it is and as it would be."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF

from screen_selector.selector.domain.canvas_render_snapshot import freeze_canvas_render_value
from screen_selector.selector.ui.canvas.rendering.view_aid_registry import CanvasViewAidDefinition

VIEW_AID = "offered_change"
BEFORE, AFTER = QColor("#d8d8d8"), QColor("#ffbf69")
_SHADOW = QColor(0, 0, 0, 170)

Outline = Sequence[tuple[float, float]]


def _normalize(payload: object) -> object:
    return freeze_canvas_render_value(dict(payload)) if isinstance(payload, Mapping) else {}


def _draw(painter: QPainter, payload: object, _context) -> None:
    if not isinstance(payload, Mapping):
        return
    painter.save()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for key, color, style in (("before", BEFORE, Qt.PenStyle.SolidLine), ("after", AFTER, Qt.PenStyle.DashLine)):
        for outline in payload.get(key) or ():
            shape = QPolygonF([QPointF(x, y) for x, y in outline])
            for pen in (QPen(_SHADOW, 4), QPen(color, 2, style)):
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawPolygon(shape)
    painter.restore()


def install_proposal(view) -> None:
    view.register_view_aid(
        CanvasViewAidDefinition(VIEW_AID, "view_aids", _normalize, _draw, None, 140), initial_payload={})


def show_proposal(view, before: Sequence[Outline], after: Sequence[Outline]) -> None:
    view.apply_shared_overlay(VIEW_AID, {"before": before, "after": after} if before or after else {})


__all__ = ["install_proposal", "show_proposal"]
