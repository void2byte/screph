"""Screen-stable cursor guides for precise canvas authoring."""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen


class CursorGuidesRenderer:
    """Draw guides and their coupled software cursor in one paint pass."""

    CURSOR_HALF_SPAN_PX = 12.5
    CURSOR_OUTLINE_WIDTH_PX = 3.0
    CURSOR_STROKE_WIDTH_PX = 1.0
    CURSOR_OUTER_RADIUS_PX = 4.0
    CURSOR_RING_RADIUS_PX = 3.5
    CURSOR_CENTER_RADIUS_PX = 2.0

    def draw(
        self,
        painter: QPainter,
        payload: Mapping | None,
        *,
        bounds: QRectF,
        scale_factor: float,
    ) -> bool:
        if not isinstance(payload, Mapping) or not bool(payload.get("enabled")):
            return False
        if bounds.isEmpty():
            return False
        raw_point = payload.get("point")
        if isinstance(raw_point, QPointF):
            point = QPointF(raw_point)
        else:
            return False
        if not bounds.contains(point):
            return False

        horizontal = bool(payload.get("horizontal", True))
        vertical = bool(payload.get("vertical", True))
        draw_cursor = bool(payload.get("draw_cursor", False))
        if not horizontal and not vertical and not draw_cursor:
            return False

        color = QColor(str(payload.get("color") or "#00C2FF"))
        if not color.isValid():
            color = QColor("#00C2FF")
        opacity = max(0, min(100, int(payload.get("opacity_percent", 65))))
        color.setAlphaF(opacity / 100.0)
        scale = max(0.05, float(scale_factor))
        width = max(0.5, min(10.0, float(payload.get("width", 1.0))))
        pen = QPen(color)
        pen.setWidthF(width / scale)
        pen.setCosmetic(False)
        pen.setStyle(
            Qt.PenStyle.DashLine
            if bool(payload.get("dashed", True))
            else Qt.PenStyle.SolidLine
        )

        painter.save()
        painter.setClipRect(bounds)
        if horizontal or vertical:
            painter.setPen(pen)
            if horizontal:
                painter.drawLine(
                    QPointF(bounds.left(), point.y()),
                    QPointF(bounds.right(), point.y()),
                )
            if vertical:
                painter.drawLine(
                    QPointF(point.x(), bounds.top()),
                    QPointF(point.x(), bounds.bottom()),
                )
        if draw_cursor:
            self._draw_cursor(painter, point, scale)
        painter.restore()
        return True

    def _draw_cursor(
        self,
        painter: QPainter,
        point: QPointF,
        scale: float,
    ) -> None:
        """Keep the software cursor and guides on the same rendered frame."""

        half_span = self.CURSOR_HALF_SPAN_PX / scale
        horizontal_start = QPointF(point.x() - half_span, point.y())
        horizontal_end = QPointF(point.x() + half_span, point.y())
        vertical_start = QPointF(point.x(), point.y() - half_span)
        vertical_end = QPointF(point.x(), point.y() + half_span)

        for color, width in (
            (QColor(0, 0, 0, 230), self.CURSOR_OUTLINE_WIDTH_PX),
            (QColor("#ffffff"), self.CURSOR_STROKE_WIDTH_PX),
        ):
            cursor_pen = QPen(color)
            cursor_pen.setWidthF(width / scale)
            cursor_pen.setCosmetic(False)
            cursor_pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(cursor_pen)
            painter.drawLine(horizontal_start, horizontal_end)
            painter.drawLine(vertical_start, vertical_end)

        painter.setPen(Qt.PenStyle.NoPen)
        for color, radius_px in (
            (QColor(0, 0, 0, 230), self.CURSOR_OUTER_RADIUS_PX),
            (QColor("#ffffff"), self.CURSOR_RING_RADIUS_PX),
            (QColor("#ff0000"), self.CURSOR_CENTER_RADIUS_PX),
        ):
            painter.setBrush(color)
            radius = radius_px / scale
            painter.drawEllipse(point, radius, radius)


__all__ = ["CursorGuidesRenderer"]
