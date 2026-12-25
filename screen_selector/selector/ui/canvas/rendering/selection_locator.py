"""Selection locator timing, geometry and painting outside the Canvas widget."""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping

from PySide6.QtCore import QObject, QPointF, QRectF, QElapsedTimer, QTimer, Signal, Qt
from PySide6.QtGui import QColor, QPainter, QPen

logger = logging.getLogger(__name__)


class CanvasSelectionLocator(QObject):
    """Own one bounded pulse used to reveal a selected element."""

    changed = Signal()

    def __init__(
        self, parent: QObject | None = None, *, duration_ms: int = 3000
    ) -> None:
        super().__init__(parent)
        self._element_id: str | None = None
        self._elapsed = QElapsedTimer()
        self._duration_ms = max(1, int(duration_ms))
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)
        # A new or finished locator must also erase what was painted before.
        self._repaint_all = True

    @property
    def element_id(self) -> str | None:
        return self._element_id

    @property
    def active(self) -> bool:
        return self._timer.isActive()

    def start(
        self,
        element_id: str | None,
        *,
        elements: Mapping[str, object],
        pulse: bool = True,
    ) -> bool:
        if not element_id:
            self.clear()
            return True
        element_key = str(element_id)
        if element_key not in elements:
            logger.warning(
                "Canvas selection locator requested for invisible or missing element %s",
                element_key,
            )
            return False
        self._element_id = element_key
        if pulse:
            self._elapsed.restart()
            self._timer.start()
        else:
            self._timer.stop()
        self._repaint_all = True
        self.changed.emit()
        return True

    def clear(self) -> None:
        self._element_id = None
        self._timer.stop()
        self._repaint_all = True
        self.changed.emit()

    # Largest pulse expansion (26) + halo offset (8) + half of its pen (4) + antialiasing.
    PULSE_MARGIN = 40.0

    def take_repaint_bounds(
        self,
        *,
        elements: Mapping[str, object],
        scale_factor: float,
    ) -> QRectF | None:
        """Widget area one pulse frame can change; ``None`` for the whole view.

        The pulse runs for seconds at the display rate. Repainting the whole
        frame on every tick redraws all markup and relations for an animation
        that touches only the surroundings of one element.
        """
        if self._repaint_all or self._element_id is None or not self._timer.isActive():
            self._repaint_all = False
            return None
        element = elements.get(self._element_id)
        rect = (
            self.widget_rect_for_element(element, scale_factor=scale_factor)
            if element is not None
            else None
        )
        if rect is None:
            return None
        margin = self.PULSE_MARGIN
        return rect.adjusted(-margin, -margin, margin, margin)

    def widget_rect_for_element(
        self,
        element: object,
        *,
        scale_factor: float,
        include_pulse_extent: bool = False,
    ) -> QRectF | None:
        rect = self._element_widget_rect(element, scale_factor=scale_factor)
        if rect is None:
            return None
        target = self.minimum_centered_rect(rect, 28.0, 28.0).adjusted(
            -4.0,
            -4.0,
            4.0,
            4.0,
        )
        if include_pulse_extent:
            target = self.minimum_centered_rect(target, 64.0, 64.0)
        return target

    def draw(
        self,
        painter: QPainter,
        *,
        annotations_visible: bool,
        selected_element_id: str | None,
        elements: Mapping[str, object],
        scale_factor: float,
    ) -> None:
        selected_key = str(selected_element_id or "")
        if (
            not annotations_visible
            or not selected_key
            or not self._timer.isActive()
            or self._element_id != selected_key
            or not self._elapsed.isValid()
        ):
            return
        element = elements.get(selected_key)
        target_rect = (
            self.widget_rect_for_element(element, scale_factor=scale_factor)
            if element is not None
            else None
        )
        if target_rect is None:
            logger.debug(
                "Selected element %s has no locator rect",
                selected_key,
            )
            return

        painter.save()
        painter.resetTransform()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        progress = min(
            1.0,
            max(0, self._elapsed.elapsed()) / float(self._duration_ms),
        )
        expansion, alpha, corner_length = self.jump_state(progress)
        jump_rect = QRectF(target_rect).adjusted(
            -expansion,
            -expansion,
            expansion,
            expansion,
        )
        self._draw_halo(painter, jump_rect, alpha)
        self._draw_brackets(
            painter,
            jump_rect,
            QColor(0, 0, 0, max(0, min(235, alpha))),
            5.0,
            corner_length=corner_length,
        )
        self._draw_brackets(
            painter,
            jump_rect,
            QColor(255, 212, 0, max(0, min(255, int(alpha * 1.15)))),
            2.4,
            corner_length=corner_length,
        )
        painter.restore()

    @staticmethod
    def jump_state(progress: float) -> tuple[float, int, float]:
        t = max(0.0, min(1.0, float(progress)))
        damping = (1.0 - t) ** 1.35
        jump = abs(math.sin(t * math.pi * 7.0))
        expansion = 4.0 + 22.0 * jump * damping
        alpha = int(round(235.0 * ((1.0 - t) ** 1.25)))
        corner_length = 14.0 + 5.0 * jump * damping
        return expansion, alpha, corner_length

    @staticmethod
    def minimum_centered_rect(
        rect: QRectF,
        min_width: float,
        min_height: float,
    ) -> QRectF:
        normalized = QRectF(rect).normalized()
        width = max(float(min_width), normalized.width())
        height = max(float(min_height), normalized.height())
        center = normalized.center()
        return QRectF(
            center.x() - width / 2.0,
            center.y() - height / 2.0,
            width,
            height,
        )

    def _advance(self) -> None:
        if not self._elapsed.isValid():
            self._timer.stop()
            return
        if self._elapsed.elapsed() >= self._duration_ms:
            self._timer.stop()
            self._element_id = None
            self._repaint_all = True
        self.changed.emit()

    @staticmethod
    def _element_widget_rect(
        element: object,
        *,
        scale_factor: float,
    ) -> QRectF | None:
        try:
            x = float(element.x1)
            y = float(element.y1)
            width = float(element.width)
            height = float(element.height)
        except (TypeError, ValueError, AttributeError):
            logger.warning(
                "Cannot compute locator rect for element with invalid geometry: %r",
                element,
            )
            return None
        values = (x, y, width, height)
        if not all(math.isfinite(value) for value in values):
            logger.warning(
                "Cannot compute locator rect for non-finite geometry: %r",
                element,
            )
            return None
        scale = max(0.0001, float(scale_factor or 1.0))
        return QRectF(x * scale, y * scale, width * scale, height * scale).normalized()

    @staticmethod
    def _draw_halo(painter: QPainter, rect: QRectF, alpha: int) -> None:
        halo_rect = QRectF(rect).adjusted(-8.0, -8.0, 8.0, 8.0)
        halo_pen = QPen(QColor(255, 212, 0, max(0, min(70, alpha // 3))), 8.0)
        halo_pen.setCosmetic(True)
        halo_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(halo_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(halo_rect, 3.0, 3.0)

    @staticmethod
    def _draw_brackets(
        painter: QPainter,
        rect: QRectF,
        color: QColor,
        width: float,
        *,
        corner_length: float,
    ) -> None:
        normalized = QRectF(rect).normalized()
        length = max(
            8.0,
            min(
                float(corner_length),
                normalized.width() / 2.0,
                normalized.height() / 2.0,
            ),
        )
        pen = QPen(color, float(width))
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        left, right = normalized.left(), normalized.right()
        top, bottom = normalized.top(), normalized.bottom()
        painter.drawLine(QPointF(left, top), QPointF(left + length, top))
        painter.drawLine(QPointF(left, top), QPointF(left, top + length))
        painter.drawLine(QPointF(right, top), QPointF(right - length, top))
        painter.drawLine(QPointF(right, top), QPointF(right, top + length))
        painter.drawLine(QPointF(left, bottom), QPointF(left + length, bottom))
        painter.drawLine(QPointF(left, bottom), QPointF(left, bottom - length))
        painter.drawLine(QPointF(right, bottom), QPointF(right - length, bottom))
        painter.drawLine(QPointF(right, bottom), QPointF(right, bottom - length))
