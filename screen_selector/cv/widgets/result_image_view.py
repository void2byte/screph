from __future__ import annotations

"""Reusable pixel-preserving viewport for inspecting a CV result image."""

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPalette, QPixmap, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QSizePolicy,
    QWidget,
)


class ResultImageView(QGraphicsView):
    """Inspect one immutable snapshot with fitting, zooming, panning and pixel feedback."""

    zoom_changed = Signal(float)
    pixel_hovered = Signal(object)

    _MINIMUM_ZOOM = 0.05
    _MAXIMUM_ZOOM = 32.0
    _USABLE_THUMBNAIL_SIZE = QSize(240, 180)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._image: QImage | None = None
        self._pixmap_item: QGraphicsPixmapItem | None = None
        self._fit_mode = True
        self._empty_text_source = ""

        self.setObjectName("resultImageView")
        self.setAccessibleName(self.tr("Просмотр результата обработки"))
        self.setAccessibleDescription(
            self.tr("Масштабируйте колесом мыши и перетаскивайте изображение для просмотра")
        )
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._empty_label = QLabel(self.viewport())
        self._empty_label.setObjectName("resultImageViewEmptyText")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._empty_label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._apply_palette()
        self._set_empty_text("")
        self._sync_empty_overlay()

    @property
    def image(self) -> QImage | None:
        """Return a detached image copy so callers cannot modify displayed pixels."""
        return None if self._image is None else self._image.copy()

    def set_image(
        self, image: QImage | None, *, empty_text: str = "", preserve_view: bool = False
    ) -> None:
        """Display a copy of *image*, or clear the viewport when it is absent."""
        if image is None or image.isNull():
            self._image = None
            self._scene.clear()
            self._pixmap_item = None
            self._scene.setSceneRect(QRectF(-1.0, -1.0, 2.0, 2.0))
            self.resetTransform()
            self._fit_mode = True
            self._set_empty_text(empty_text)
            self._empty_label.show()
            self._emit_zoom_changed()
            return

        retain_view = (
            preserve_view and self._image is not None and self._pixmap_item is not None
            and self._image.size() == image.size()
        )
        self._image = image.copy()
        pixmap = QPixmap.fromImage(self._image)
        # QGraphicsPixmapItem measures its pixmap in device-independent units.
        # The result contract uses QImage pixel coordinates, so retain one scene
        # unit per source pixel even when a captured image carries a high DPR.
        pixmap.setDevicePixelRatio(1.0)
        if retain_view:
            self._pixmap_item.setPixmap(pixmap)
            self._empty_label.hide()
            return
        self._scene.clear()
        self._pixmap_item = self._scene.addPixmap(pixmap)
        self._pixmap_item.setTransformationMode(Qt.TransformationMode.FastTransformation)
        self._scene.setSceneRect(self._pixmap_item.boundingRect())
        self._empty_label.hide()
        self.fit_image()

    def fit_image(self) -> None:
        """Fit the whole image to the viewport and keep fitting on future resizes."""
        if self._pixmap_item is None:
            return
        self.resetTransform()
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._fit_mode = True
        self._emit_zoom_changed()

    def actual_size(self) -> None:
        """Show image pixels at a 1:1 scene scale."""
        if self._pixmap_item is None:
            return
        self.resetTransform()
        self.centerOn(self._pixmap_item)
        self._fit_mode = False
        self._emit_zoom_changed()

    def zoom_by(self, factor: float) -> None:
        """Scale around the cursor, bounded by a stable absolute scale range."""
        if (
            self._pixmap_item is None
            or not math.isfinite(factor)
            or factor <= 0.0
        ):
            return
        current_scale = self.transform().m11()
        if not math.isfinite(current_scale) or current_scale <= 0.0:
            current_scale = 1.0
        target_scale = min(
            self._MAXIMUM_ZOOM,
            max(self._MINIMUM_ZOOM, current_scale * factor),
        )
        if math.isclose(target_scale, current_scale, rel_tol=1e-9, abs_tol=1e-12):
            return
        self.scale(target_scale / current_scale, target_scale / current_scale)
        self._fit_mode = False
        self._emit_zoom_changed()

    def sizeHint(self) -> QSize:
        image_size = self._image.size() if self._image is not None else QSize()
        return image_size.boundedTo(QSize(480, 360)).expandedTo(
            self._USABLE_THUMBNAIL_SIZE
        )

    def minimumSizeHint(self) -> QSize:
        usable_width = self._USABLE_THUMBNAIL_SIZE.width()
        wrapped_height = self._empty_label.heightForWidth(usable_width)
        return QSize(
            usable_width,
            max(self._USABLE_THUMBNAIL_SIZE.height(), wrapped_height),
        )

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._pixmap_item is None or event.angleDelta().y() == 0:
            super().wheelEvent(event)
            return
        self.zoom_by(1.2 if event.angleDelta().y() > 0 else 1.0 / 1.2)
        event.accept()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in {Qt.Key.Key_Plus, Qt.Key.Key_Equal}:
            self.zoom_by(1.2)
            event.accept()
            return
        if key == Qt.Key.Key_Minus:
            self.zoom_by(1.0 / 1.2)
            event.accept()
            return
        if key == Qt.Key.Key_0:
            self.fit_image()
            event.accept()
            return
        if key == Qt.Key.Key_1:
            self.actual_size()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        self._emit_hovered_pixel(event.position())
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.pixel_hovered.emit(None)
        super().leaveEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._sync_empty_overlay()
        if self._fit_mode and self._pixmap_item is not None:
            self.fit_image()

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in {
            QEvent.Type.PaletteChange,
            QEvent.Type.ApplicationPaletteChange,
        }:
            self._apply_palette()
        if event.type() == QEvent.Type.LanguageChange:
            self.setAccessibleName(self.tr("Просмотр результата обработки"))
            self.setAccessibleDescription(
                self.tr("Масштабируйте колесом мыши и перетаскивайте изображение для просмотра")
            )
            self._set_empty_text(self._empty_text_source)
        super().changeEvent(event)

    def _apply_palette(self) -> None:
        palette = self.palette()
        self.setBackgroundBrush(palette.color(QPalette.ColorRole.Base))
        label_palette = self._empty_label.palette()
        label_palette.setColor(
            QPalette.ColorRole.WindowText,
            palette.color(QPalette.ColorRole.PlaceholderText),
        )
        self._empty_label.setPalette(label_palette)

    def _set_empty_text(self, text: str) -> None:
        self._empty_text_source = text
        self._empty_label.setText(text or self.tr("Изображение результата отсутствует"))

    def _sync_empty_overlay(self) -> None:
        self._empty_label.setGeometry(self.viewport().rect())

    def _emit_hovered_pixel(self, position: QPointF) -> None:
        if self._image is None:
            self.pixel_hovered.emit(None)
            return
        point = self.mapToScene(position.toPoint())
        x, y = math.floor(point.x()), math.floor(point.y())
        if 0 <= x < self._image.width() and 0 <= y < self._image.height():
            color = self._image.pixelColor(x, y)
            self.pixel_hovered.emit((x, y, color.red(), color.green(), color.blue(), color.alpha()))
            return
        self.pixel_hovered.emit(None)

    def _emit_zoom_changed(self) -> None:
        self.zoom_changed.emit(self.transform().m11())
