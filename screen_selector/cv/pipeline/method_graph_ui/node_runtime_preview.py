from __future__ import annotations

"""Raster preview painting for method-graph nodes."""

from typing import Mapping

from PySide6.QtCore import QRectF
from PySide6.QtGui import QBrush, QColor, QPainter, QPen

from ..runtime_preview import runtime_preview_image


NODE_RUNTIME_PREVIEW_HEIGHT = 92.0


def has_node_runtime_preview(entry: Mapping[str, object], *, enabled: bool) -> bool:
    return bool(enabled and runtime_preview_image(entry) is not None)


def paint_node_runtime_preview(
    painter: QPainter,
    entry: Mapping[str, object],
    *,
    width: float,
    header_height: float,
    badges_visible: bool,
) -> None:
    preview = runtime_preview_image(entry)
    if preview is None:
        return
    top = header_height + 26.0 + (18.0 if badges_visible else 0.0)
    rect = QRectF(12.0, top, max(width - 24.0, 56.0), NODE_RUNTIME_PREVIEW_HEIGHT)
    painter.setPen(QPen(QColor(111, 132, 158, 170), 1.0))
    painter.setBrush(QBrush(QColor(10, 14, 19, 220)))
    painter.drawRoundedRect(rect, 5, 5)
    scale = min(
        rect.width() / max(preview.width(), 1),
        rect.height() / max(preview.height(), 1),
    )
    image_rect = QRectF(
        rect.center().x() - float(preview.width()) * scale / 2.0,
        rect.center().y() - float(preview.height()) * scale / 2.0,
        float(preview.width()) * scale,
        float(preview.height()) * scale,
    )
    painter.save()
    painter.setClipRect(rect)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawImage(image_rect, preview)
    painter.restore()


__all__ = [
    "NODE_RUNTIME_PREVIEW_HEIGHT",
    "has_node_runtime_preview",
    "paint_node_runtime_preview",
]
