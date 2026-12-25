"""Single raster/context owner independent of the Canvas host widget."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QImage, QPixmap

from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.ui.canvas.coordinates import ImageCoordinateMapper


@dataclass(frozen=True, slots=True)
class CanvasRasterSurfaceSnapshot:
    """Borrowed GUI-thread raster identity without exposing mutable ownership."""

    has_source: bool
    width: int
    height: int
    display_transform_active: bool
    image_context: CanvasImageContext


class CanvasRasterSurface:
    """Own canonical and pane-local display rasters for exactly one view."""

    def __init__(self) -> None:
        self._base_pixmap: QPixmap | None = None
        self._base_image: QImage | None = None
        self._display_pixmap: QPixmap | None = None
        self._display_image: QImage | None = None
        self._display_transform_active = False
        self._inspection_image: QImage | None = None
        self._inspection_pixmap: QPixmap | None = None
        self._image_context = CanvasImageContext.empty()

    @property
    def base_pixmap(self) -> QPixmap | None:
        return self._base_pixmap

    @property
    def base_image(self) -> QImage | None:
        return self._base_image

    @property
    def display_pixmap(self) -> QPixmap | None:
        return self._display_pixmap

    @property
    def display_image(self) -> QImage | None:
        return self._display_image

    @property
    def display_transform_active(self) -> bool:
        return self._display_transform_active

    @property
    def image_context(self) -> CanvasImageContext:
        return self._image_context

    @property
    def has_source(self) -> bool:
        return bool(self._base_pixmap is not None and not self._base_pixmap.isNull())

    @property
    def width(self) -> int:
        return int(self._base_pixmap.width()) if self.has_source else 0

    @property
    def height(self) -> int:
        return int(self._base_pixmap.height()) if self.has_source else 0

    def snapshot(self) -> CanvasRasterSurfaceSnapshot:
        return CanvasRasterSurfaceSnapshot(
            has_source=self.has_source,
            width=self.width,
            height=self.height,
            display_transform_active=self._display_transform_active,
            image_context=self._image_context,
        )

    def clear_source(self) -> None:
        self._base_pixmap = None
        self._base_image = None
        self._clear_display()

    def set_base_pixmap(self, pixmap: QPixmap | None) -> None:
        if pixmap is None or pixmap.isNull():
            self.clear_source()
            return
        self._base_pixmap = pixmap.copy()
        self._base_image = self._normalized_image(self._base_pixmap.toImage())
        self._clear_display()

    def set_image_source(self, source: object | None) -> None:
        if source is None:
            self.clear_source()
            return
        image = getattr(source, "image", None)
        to_pixmap = getattr(source, "to_pixmap", None)
        if not isinstance(image, QImage) or image.isNull() or not callable(to_pixmap):
            raise TypeError("Canvas raster source must expose image and to_pixmap().")
        pixmap = to_pixmap()
        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            raise ValueError("Canvas raster source produced a null QPixmap.")
        self._base_image = image
        self._base_pixmap = pixmap
        self._clear_display()

    def set_image_context(self, context: CanvasImageContext | dict | None) -> None:
        if isinstance(context, CanvasImageContext):
            self._image_context = context
            return
        size = {"w": self.width, "h": self.height} if self.has_source else {}
        self._image_context = CanvasImageContext.from_capture_context(
            context,
            image_size_px=size,
        )

    def set_display_image(
        self,
        image: QImage | None,
        *,
        active: bool,
    ) -> None:
        if image is None:
            self._clear_display()
            return
        if self._base_image is None:
            raise RuntimeError(
                "Cannot set a display image without a canvas source image."
            )
        if image.size() != self._base_image.size():
            raise ValueError("Display image size must match the canvas source image.")
        self._display_image = self._normalized_image(image)
        self._display_pixmap = QPixmap.fromImage(self._display_image)
        self._display_transform_active = bool(active)

    def visible_display_image(self) -> QImage | None:
        if self._inspection_image is not None:
            return self._inspection_image
        if self._display_transform_active and self._display_image is not None:
            return self._display_image
        return self._base_image

    def paint_pixmap(self) -> QPixmap | None:
        if self._inspection_pixmap is not None:
            return self._inspection_pixmap
        if self._display_transform_active and self._display_pixmap is not None:
            return self._display_pixmap
        return self._base_pixmap

    @property
    def inspection_active(self) -> bool:
        return self._inspection_image is not None

    def set_inspection_image(self, image: QImage | None) -> None:
        """Mount independent read-only evidence without replacing Source."""
        if image is None:
            self._inspection_image = None
            self._inspection_pixmap = None
            return
        if image.isNull():
            raise ValueError("Inspection image is empty.")
        self._inspection_image = self._normalized_image(image)
        self._inspection_pixmap = QPixmap.fromImage(self._inspection_image)

    def coordinate_mapper(self, *, scale_factor: float) -> ImageCoordinateMapper:
        return ImageCoordinateMapper(
            self._image_context,
            scale_factor=scale_factor,
        )

    def _clear_display(self) -> None:
        self.set_inspection_image(None)
        self._display_pixmap = None
        self._display_image = None
        self._display_transform_active = False

    @staticmethod
    def _normalized_image(image: QImage) -> QImage:
        normalized = image.convertToFormat(QImage.Format.Format_RGBA8888)
        normalized.setDevicePixelRatio(1.0)
        return normalized.copy()
