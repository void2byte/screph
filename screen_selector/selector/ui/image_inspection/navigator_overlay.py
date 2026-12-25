"""Resizable minimap overlay for the selector scroll viewport."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.viewport_state import ViewportState


class CanvasNavigatorOverlay(QWidget):
    recenter_requested = Signal(object)
    size_changed = Signal(int, int)

    DEFAULT_SIZE = QSize(180, 120)
    MINIMUM_SIZE = QSize(120, 80)
    MAXIMUM_SIZE = QSize(480, 320)
    RESIZE_GRIP_SIZE = 20

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("selectorCanvasNavigator")
        self.setMinimumSize(self.MINIMUM_SIZE)
        self.setMaximumSize(self.MAXIMUM_SIZE)
        self.resize(self.DEFAULT_SIZE)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(
            self.tr("Перемещение: перетаскивание. Размер: левый нижний угол.")
        )
        self.setMouseTracking(True)
        self._source: CanvasImageSource | None = None
        self._thumbnail = QPixmap()
        self._state = ViewportState()
        self._dragging = False
        self._resizing = False
        self._resize_start_global = QPointF()
        self._resize_start_size = QSize(self.DEFAULT_SIZE)
        self.hide()

    def set_navigator_size(self, width: int, height: int) -> QSize:
        """Resize the minimap within its supported persistent bounds."""
        target = QSize(
            max(
                self.MINIMUM_SIZE.width(),
                min(int(width), self.MAXIMUM_SIZE.width()),
            ),
            max(
                self.MINIMUM_SIZE.height(),
                min(int(height), self.MAXIMUM_SIZE.height()),
            ),
        )
        if target == self.size():
            return QSize(self.size())
        self.resize(target)
        self.update()
        self.size_changed.emit(target.width(), target.height())
        return QSize(target)

    def set_source(self, source: CanvasImageSource | None) -> None:
        self._source = source
        self._thumbnail = (
            source.to_pixmap() if source is not None else QPixmap()
        )
        self.update()

    def set_viewport_state(self, state: ViewportState) -> None:
        self._state = state
        self.update()

    def paintEvent(self, event) -> None:
        del event
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.fillRect(self.rect(), QColor(25, 25, 25, 225))
            content = self._image_rect()
            if self._thumbnail.isNull() or content.isEmpty():
                return
            painter.drawPixmap(content.toRect(), self._thumbnail)
            viewport_rect = self._viewport_overlay_rect(content)
            pen = QPen(QColor(255, 200, 0), 2)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QColor(255, 200, 0, 35))
            painter.drawRect(viewport_rect)
            border = QPen(QColor(220, 220, 220, 190))
            border.setCosmetic(True)
            painter.setPen(border)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(content)
            self._paint_resize_grip(painter)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        if self._resize_grip_rect().contains(event.position()):
            self._resizing = True
            self._resize_start_global = event.globalPosition()
            self._resize_start_size = QSize(self.size())
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
            event.accept()
            return
        self._dragging = True
        self._emit_recenter(event.position())
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._resizing:
            delta = event.globalPosition() - self._resize_start_global
            width = self._resize_start_size.width() - int(round(delta.x()))
            height = self._resize_start_size.height() + int(round(delta.y()))
            parent = self.parentWidget()
            if parent is not None:
                width = min(
                    width,
                    max(self.MINIMUM_SIZE.width(), parent.width() - 16),
                )
                height = min(
                    height,
                    max(self.MINIMUM_SIZE.height(), parent.height() - 16),
                )
            self.set_navigator_size(width, height)
            event.accept()
            return
        if not self._dragging:
            self.setCursor(
                Qt.CursorShape.SizeBDiagCursor
                if self._resize_grip_rect().contains(event.position())
                else Qt.CursorShape.PointingHandCursor
            )
            event.accept()
            return
        self._emit_recenter(event.position())
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._resizing:
            self._resizing = False
            self.setCursor(
                Qt.CursorShape.SizeBDiagCursor
                if self._resize_grip_rect().contains(event.position())
                else Qt.CursorShape.PointingHandCursor
            )
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._dragging
        ):
            self._dragging = False
            self._emit_recenter(event.position())
            event.accept()
            return
        event.ignore()

    def leaveEvent(self, event) -> None:
        if not self._resizing:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().leaveEvent(event)

    def _emit_recenter(self, position: QPointF) -> None:
        content = self._image_rect()
        if content.isEmpty() or not content.contains(position):
            return
        image_width, image_height = self._state.image_size
        normalized_x = (position.x() - content.left()) / content.width()
        normalized_y = (position.y() - content.top()) / content.height()
        self.recenter_requested.emit(
            QPointF(
                max(0.0, min(float(image_width), normalized_x * image_width)),
                max(
                    0.0,
                    min(float(image_height), normalized_y * image_height),
                ),
            )
        )

    def _image_rect(self) -> QRectF:
        image_width, image_height = self._state.image_size
        if image_width <= 0 or image_height <= 0:
            return QRectF()
        bounds = QRectF(self.rect()).adjusted(5, 5, -5, -5)
        scale = min(
            bounds.width() / image_width,
            bounds.height() / image_height,
        )
        width = image_width * scale
        height = image_height * scale
        return QRectF(
            bounds.center().x() - width / 2.0,
            bounds.center().y() - height / 2.0,
            width,
            height,
        )

    def _viewport_overlay_rect(self, image_rect: QRectF) -> QRectF:
        image_width, image_height = self._state.image_size
        x, y, width, height = self._state.visible_image_rect
        return QRectF(
            image_rect.left() + (x / image_width) * image_rect.width(),
            image_rect.top() + (y / image_height) * image_rect.height(),
            (width / image_width) * image_rect.width(),
            (height / image_height) * image_rect.height(),
        )

    def _resize_grip_rect(self) -> QRectF:
        size = float(self.RESIZE_GRIP_SIZE)
        return QRectF(0.0, max(0.0, self.height() - size), size, size)

    def _paint_resize_grip(self, painter: QPainter) -> None:
        painter.save()
        pen = QPen(QColor(235, 235, 235, 210), 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        bottom = self.height() - 4
        for offset in (0, 5, 10):
            painter.drawLine(4, bottom - offset, 14 - offset, bottom - 10)
        painter.restore()
