"""Small, GUI-thread-only raster caches for repeated decorative drawing."""

from collections import OrderedDict
import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPixmap


def pixmap_for(size: QSize, dpr: float) -> QPixmap:
    pixmap = QPixmap(math.ceil(size.width() * dpr), math.ceil(size.height() * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


class RasterCache:
    MAX_BYTES = 16 * 1024 * 1024

    def __init__(self) -> None:
        self._items: OrderedDict[tuple, QPixmap] = OrderedDict()
        self.bytes = 0

    def clear(self) -> None:
        self._items.clear()
        self.bytes = 0

    def get(self, key: tuple, draw) -> QPixmap:
        image = self._items.get(key)
        if image is not None:
            self._items.move_to_end(key)
            return image
        image = draw()
        cost = image.width() * image.height() * 4
        if cost <= self.MAX_BYTES:
            while self._items and self.bytes + cost > self.MAX_BYTES:
                _, old = self._items.popitem(last=False)
                self.bytes -= old.width() * old.height() * 4
            self._items[key] = image
            self.bytes += cost
        return image

    def text(
        self, painter: QPainter, box: QRectF, text: str, size: float, bold: bool
    ) -> None:
        font = QFont(painter.font())
        font.setPointSizeF(size)
        font.setBold(bold)
        color = painter.pen().color()
        dpr = painter.device().devicePixelRatioF()
        dimensions = QSize(math.ceil(box.width()), math.ceil(box.height()))
        key = (
            "text",
            text,
            font.toString(),
            color.rgba(),
            dimensions.width(),
            dimensions.height(),
            dpr,
        )

        def render():
            width = QFontMetricsF(font).horizontalAdvance(text)
            if width > box.width():
                font.setPointSizeF(max(1, size * box.width() / width))
            metrics = QFontMetricsF(font)
            # Cache only the glyph area, not a full-width/full-height empty box.
            # In particular, the giant balance watermark must stay cheap at 2x DPI.
            text_size = QSize(
                min(dimensions.width(), math.ceil(metrics.horizontalAdvance(text) + 2)),
                min(dimensions.height(), math.ceil(metrics.height() + 2)),
            )
            image = pixmap_for(text_size, dpr)
            cache_painter = QPainter(image)
            cache_painter.setFont(font)
            cache_painter.setPen(color)
            cache_painter.drawText(
                QRectF(0, 0, text_size.width(), text_size.height()),
                Qt.AlignmentFlag.AlignCenter,
                text,
            )
            cache_painter.end()
            return image

        image = self.get(key, render)
        size = image.deviceIndependentSize()
        painter.drawPixmap(
            box.center() - QPointF(size.width() / 2, size.height() / 2), image
        )
