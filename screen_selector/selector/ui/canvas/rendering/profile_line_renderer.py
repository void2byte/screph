"""Canvas overlay renderer for the current raw-source profile line."""

from __future__ import annotations

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QPainter, QPen

from screen_selector.selector.domain.measurement import LineMeasurement


class ProfileLineRenderer:
    def draw(
        self,
        painter: QPainter,
        measurements: tuple[LineMeasurement, ...],
        selected_id: str,
        preview: tuple[QPointF, QPointF] | None,
        *,
        scale: float,
    ) -> None:
        for measurement in measurements:
            selected = measurement.measurement_id == selected_id
            self._draw_line(
                painter,
                measurement.start,
                measurement.end,
                scale=scale,
                selected=selected,
                preview=False,
            )
        if preview is not None:
            self._draw_line(
                painter,
                preview[0],
                preview[1],
                scale=scale,
                selected=True,
                preview=True,
            )

    @staticmethod
    def _draw_line(
        painter: QPainter,
        start: QPointF,
        end: QPointF,
        *,
        scale: float,
        selected: bool,
        preview: bool,
    ) -> None:
        painter.save()
        outer = QPen(QColor(20, 20, 20, 210))
        outer.setCosmetic(True)
        outer.setWidthF(5.0 if selected else 4.0)
        painter.setPen(outer)
        painter.drawLine(start, end)
        color = QColor(255, 200, 0) if selected else QColor(0, 210, 255)
        if preview:
            color.setAlpha(190)
        inner = QPen(color)
        inner.setCosmetic(True)
        inner.setWidthF(2.0 if selected else 1.5)
        painter.setPen(inner)
        painter.drawLine(start, end)
        radius = 4.0 / max(float(scale), 1e-6)
        painter.setBrush(color)
        painter.drawEllipse(start, radius, radius)
        painter.drawEllipse(end, radius, radius)
        painter.restore()

    @staticmethod
    def measurement_at_position(
        measurements: tuple[LineMeasurement, ...],
        position: QPointF,
        *,
        scale: float,
        hit_width_px: float = 7.0,
    ) -> str:
        tolerance = float(hit_width_px) / max(float(scale), 1e-6)
        for measurement in reversed(measurements):
            distance = ProfileLineRenderer._distance_to_segment(
                position,
                measurement.start,
                measurement.end,
            )
            if distance <= tolerance:
                return measurement.measurement_id
        return ""

    @staticmethod
    def _distance_to_segment(
        point: QPointF,
        start: QPointF,
        end: QPointF,
    ) -> float:
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        if dx == 0.0 and dy == 0.0:
            return ((point.x() - start.x()) ** 2 + (point.y() - start.y()) ** 2) ** 0.5
        length_sq = dx * dx + dy * dy
        t = ((point.x() - start.x()) * dx + (point.y() - start.y()) * dy) / length_sq
        t = max(0.0, min(1.0, t))
        closest_x = start.x() + t * dx
        closest_y = start.y() + t * dy
        return ((point.x() - closest_x) ** 2 + (point.y() - closest_y) ** 2) ** 0.5
