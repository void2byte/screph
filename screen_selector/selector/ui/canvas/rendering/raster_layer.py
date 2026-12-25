"""A raster of Canvas markup kept while the pane resizes or scrolls.

The relation and frame passes draw into an image that covers the visible part
of the pane with a margin and copy the visible part while their content is
unchanged. A dock-width change or a scroll then moves pixels instead of drawing
every relation and frame again; a pane that leaves the margin draws a new layer.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

# Share of the visible side added around it, and its floor in pane pixels.
MARGIN_SHARE = 0.25
MARGIN_MIN = 96.0
MAX_PIXELS = 16_000_000


def device_aligned(rect: QRectF, ratio: float) -> QRectF:
    """``rect`` grown to whole device pixels, so strokes keep their phase."""
    device = QRectF(rect.x() * ratio, rect.y() * ratio,
                    rect.width() * ratio, rect.height() * ratio).toAlignedRect()
    return QRectF(device.x() / ratio, device.y() / ratio, device.width() / ratio, device.height() / ratio)


def device_pixels(rect: QRectF, ratio: float) -> int:
    return round(rect.width() * ratio) * round(rect.height() * ratio)


def layer_bounds(rect: QRectF, ratio: float) -> QRectF:
    """The visible rectangle with a margin, aligned to device pixels."""
    dx = max(MARGIN_MIN, rect.width() * MARGIN_SHARE)
    dy = max(MARGIN_MIN, rect.height() * MARGIN_SHARE)
    grown = device_aligned(rect.adjusted(-dx, -dy, dx, dy), ratio)
    return grown if device_pixels(grown, ratio) <= MAX_PIXELS else QRectF(rect)


def layer_painter(painter: QPainter, rect: QRectF, ratio: float, scale: float) -> tuple[QImage, QPainter]:
    """A transparent image for ``rect`` of the pane and a painter like ``painter``.

    The image has the device's pixel ratio and logical DPI, so text and
    cosmetic strokes get the size they would get on the pane.
    """
    device = painter.device()
    image = QImage(round(rect.width() * ratio), round(rect.height() * ratio),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.setDotsPerMeterX(round(device.logicalDpiX() / 0.0254))
    image.setDotsPerMeterY(round(device.logicalDpiY() / 0.0254))
    image.fill(Qt.GlobalColor.transparent)
    target = QPainter(image)
    target.setRenderHints(painter.renderHints())
    target.setFont(painter.font())
    target.translate(-rect.left(), -rect.top())
    target.scale(scale, scale)
    return image, target


def blit(painter: QPainter, image: QImage, layer_rect: QRectF, rect: QRectF, ratio: float, scale: float) -> None:
    """Draw the part of a layer under the visible ``rect`` of the pane.

    Both rectangles are device-pixel aligned, so the part starts on a whole
    device pixel; the painter carries the pane's image scale.
    """
    source = QRectF(round((rect.x() - layer_rect.x()) * ratio), round((rect.y() - layer_rect.y()) * ratio),
                    round(rect.width() * ratio), round(rect.height() * ratio))
    target = QRectF(rect.x() / scale, rect.y() / scale, rect.width() / scale, rect.height() / scale)
    painter.drawImage(target, image, source)


# A wheel spin shows a layer made at another zoom only within this ratio.
PREVIEW_RATIO = 2.0


def image_rect(rect: QRectF, scale: float) -> QRectF:
    return QRectF(rect.x() / scale, rect.y() / scale, rect.width() / scale, rect.height() / scale)


def can_preview(layer_rect: QRectF, layer_scale: float, rect: QRectF, scale: float,
                content: QRectF | None = None) -> bool:
    """A layer made at ``layer_scale`` still shows all markup visible in ``rect`` at ``scale``.

    ``content`` bounds the layer's markup in image coordinates: the visible
    part outside it (the pasteboard around a fitted image) needs no layer.
    """
    if not layer_scale or not 1.0 / PREVIEW_RATIO <= scale / layer_scale <= PREVIEW_RATIO:
        return False
    visible = image_rect(rect, scale)
    if content is not None:
        visible = visible.intersected(content)
        if visible.isEmpty():
            return True
    slack = 1.0 / scale  # one pane pixel of rounding
    return image_rect(layer_rect, layer_scale).adjusted(-slack, -slack, slack, slack).contains(visible)


def draw_rescaled(painter: QPainter, image: QImage, layer_rect: QRectF, layer_scale: float) -> None:
    """Draw a layer made at another zoom over the image area it shows.

    Positions stay exact (markup lives in image coordinates); strokes and
    labels are scaled with the zoom until the next sharp paint.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawImage(image_rect(layer_rect, layer_scale), image)
    painter.restore()

