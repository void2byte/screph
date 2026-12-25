"""Canonical source-image contract for the selector canvas."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from PySide6.QtGui import QImage, QPixmap

from .image_coordinates import CanvasImageContext


@dataclass(frozen=True)
class CanvasImageSource:
    """Immutable image used for display and exact pixel sampling.

    ``image`` always has devicePixelRatio 1.0. Capture/display scaling belongs
    to ``CanvasImageContext`` and the viewport, not to the QImage storage
    object.
    """

    image: QImage
    context: CanvasImageContext
    source_ref: str = ""
    frame_ref: str = ""
    raw_array: Any | None = None
    channel_order: str = "RGBA"

    @classmethod
    def from_pixmap(
        cls,
        pixmap: QPixmap,
        *,
        context: CanvasImageContext | None = None,
        source_ref: str = "",
        frame_ref: str = "",
    ) -> "CanvasImageSource":
        if pixmap is None or pixmap.isNull():
            raise ValueError("CanvasImageSource requires a non-null QPixmap.")
        return cls.from_qimage(
            pixmap.toImage(),
            context=context,
            source_ref=source_ref,
            frame_ref=frame_ref,
        )

    @classmethod
    def from_qimage(
        cls,
        image: QImage,
        *,
        context: CanvasImageContext | None = None,
        source_ref: str = "",
        frame_ref: str = "",
        raw_array: Any | None = None,
        channel_order: str = "RGBA",
    ) -> "CanvasImageSource":
        if image is None or image.isNull():
            raise ValueError("CanvasImageSource requires a non-null QImage.")
        if image.format() == QImage.Format.Format_RGBA8888:
            # Same format: convertToFormat would share the caller's buffer.
            normalized = image.copy()
        else:
            # A conversion already returns a detached image; no second copy.
            normalized = image.convertToFormat(QImage.Format.Format_RGBA8888)
        normalized.setDevicePixelRatio(1.0)
        resolved_context = context or CanvasImageContext.from_image_size(
            width=normalized.width(),
            height=normalized.height(),
        )
        return cls(
            image=normalized,
            context=resolved_context,
            source_ref=str(
                source_ref or resolved_context.source_image_ref or ""
            ),
            frame_ref=str(frame_ref or ""),
            raw_array=raw_array,
            channel_order=str(channel_order or "RGBA").upper(),
        )

    @property
    def width(self) -> int:
        return int(self.image.width())

    @property
    def height(self) -> int:
        return int(self.image.height())

    def to_pixmap(self) -> QPixmap:
        return QPixmap.fromImage(self.image)

    def with_context(self, context: CanvasImageContext) -> "CanvasImageSource":
        return replace(
            self,
            context=context,
            source_ref=str(context.source_image_ref or self.source_ref or ""),
        )
