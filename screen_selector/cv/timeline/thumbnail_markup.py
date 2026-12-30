"""A snapshot of markup painted into timeline previews.

The timeline does not know markup. A host that does (Selector) registers a
source with ``thumbnail_markup(frame_index)``: plain boxes in pixels of the
frame image, taken from a snapshot the host refreshes on its own schedule.
The boxes are painted once into the cached preview image, on the worker that
decodes it or on the synchronous build path, so drawing a strip or a hover
popup never reads live markup.

Plain tuples keep the snapshot safe to hand to a decode worker.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen

from ui_common.agent_glow import draw_unreviewed_dot

# kind, left, top, right, bottom in pixels of the frame image
MarkupBox = tuple[str, float, float, float, float]

KINDS = ("element", "feature", "point", "unreviewed")
# A preview shows where markup is, not every object of a dense frame.
MAX_BOXES = 256

_COLORS = {
    "element": QColor(0, 190, 255),
    "feature": QColor(255, 176, 0),
    "point": QColor(255, 176, 0),
}
_HALO = QColor(0, 0, 0, 160)


def normalize_thumbnail_markup(value) -> tuple[MarkupBox, ...]:
    """Validate a provider answer; anything malformed is left out."""
    boxes: list[MarkupBox] = []
    for item in value or ():
        try:
            kind, left, top, right, bottom = item
            left, top, right, bottom = (float(number) for number in (left, top, right, bottom))
        except (TypeError, ValueError):
            continue
        if (kind not in KINDS or not all(math.isfinite(number) for number in (left, top, right, bottom))
                or right < left or bottom < top):
            continue
        boxes.append((kind, left, top, right, bottom))
        if len(boxes) >= MAX_BOXES:
            break
    return tuple(boxes)


def shown_area(source_size: QSize, region: QRect | None) -> QRect:
    """The part of the frame a preview shows, by the rule of the region crop."""
    full = QRect(0, 0, max(0, source_size.width()), max(0, source_size.height()))
    if region is None:
        return full
    clipped = QRect(region).intersected(full)
    return full if clipped.isEmpty() else clipped


def paint_thumbnail_markup(image: QImage, markup, source_size: QSize,
                           region: QRect | None = None) -> QImage:
    """Return ``image`` with the markup boxes drawn over it.

    ``image`` shows ``region`` of a frame of ``source_size`` pixels (the
    whole frame without a region), scaled to the image size. The input is
    not modified; an image without markup is returned as is.
    """
    boxes = normalize_thumbnail_markup(markup)
    if not boxes or image is None or image.isNull():
        return image
    area = shown_area(source_size, region)
    if area.isEmpty():
        return image
    scale_x = image.width() / area.width()
    scale_y = image.height() / area.height()
    result = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    # One crisp pixel on a strip cell, still readable on a large popup.
    width = max(1, round(min(result.width(), result.height()) / 160.0))
    painter = QPainter(result)
    try:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for kind, left, top, right, bottom in boxes:
            rect = QRectF((left - area.x()) * scale_x, (top - area.y()) * scale_y,
                          (right - left) * scale_x, (bottom - top) * scale_y)
            if (rect.right() < 0 or rect.bottom() < 0
                    or rect.left() > result.width() or rect.top() > result.height()):
                continue  # Outside the cropped part of the frame.
            if kind == "unreviewed":
                draw_unreviewed_dot(painter, rect.topLeft(), width * 1.8)
                continue
            color = _COLORS[kind]
            if kind == "point" or (rect.width() < 2 and rect.height() < 2):
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                radius = width * 2.0
                center = QPointF(rect.center())
                painter.setPen(QPen(_HALO, width + 2))
                painter.drawEllipse(center, radius, radius)
                painter.setPen(QPen(color, width))
                painter.drawEllipse(center, radius, radius)
                continue
            # Snapped to whole pixels: an antialiased hairline on a small
            # preview blurs into the image.
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            box = QRect(round(rect.left()), round(rect.top()),
                        max(1, round(rect.width())), max(1, round(rect.height())))
            painter.setPen(QPen(_HALO, width + 2))
            painter.drawRect(box)
            painter.setPen(QPen(color, width))
            painter.drawRect(box)
    finally:
        painter.end()
    return result


__all__ = ["KINDS", "MAX_BOXES", "MarkupBox", "normalize_thumbnail_markup",
           "paint_thumbnail_markup", "shown_area"]
