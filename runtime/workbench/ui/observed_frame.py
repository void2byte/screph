"""Only show owner-supplied pixels which match the exact observation."""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter, QPalette, QPen
from PySide6.QtWidgets import QWidget

from runtime.sources import frame_checksum


def verified_image(provider, frame):
    fmt = {"bgr8": QImage.Format.Format_BGR888, "bgra8": QImage.Format.Format_ARGB32,
           "rgb8": QImage.Format.Format_RGB888, "gray8": QImage.Format.Format_Grayscale8}[frame["pixel_format"]]
    w, h, stride = frame["width"], frame["height"], frame["stride"]
    if min(w, h, stride) <= 0 or stride * h > 128 * 1024**2:
        raise ValueError("map.invalid_frame")
    if isinstance(provider, Path):
        reader = QImageReader(str(provider), b"png")
        if (reader.size().width(), reader.size().height()) != (w, h):
            raise ValueError("map.image_geometry")
        decoded = reader.read().convertToFormat(fmt)
        if decoded.isNull() or stride != w * decoded.depth() // 8:
            raise ValueError("map.invalid_png")
        pixels = b"".join(decoded.constScanLine(y)[:stride] for y in range(h))
    else:
        pixels = provider(dict(frame))
    if len(pixels) != stride * h or frame_checksum(pixels) != frame["xxh3_128"]:
        raise ValueError("map.wrong_frame")
    image = QImage(pixels, w, h, stride, fmt)
    if image.isNull():
        raise ValueError("map.invalid_frame")
    return image.copy()


class ObservedFrame(QWidget):
    """Regions are measured on this frame. Authored boxes belong to a different coordinate space."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("programObservedFrame")
        self.setMinimumHeight(7 * self.fontMetrics().height())
        self.image = QImage()
        self.regions = {}
        self.focus_id = None
        self.zoom = False

    def present(self, image, regions, focus_id, zoom):
        self.image, self.regions = image, regions
        self.focus_id, self.zoom = focus_id, zoom
        self.update()

    def paintEvent(self, event):
        if self.image.isNull():
            return
        painter = QPainter(self)
        try:
            bounds = QRectF(self.image.rect())
            crop = bounds
            if self.zoom and self.focus_id in self.regions:
                box = QRectF(*self.regions[self.focus_id])
                margin = max(36, box.height(), box.width() / 4)
                spread = max(margin, ((box.height() + 2 * margin) * self.width() /
                                      max(1, self.height()) - box.width()) / 2)
                crop = box.adjusted(-spread, -margin, spread, margin).intersected(bounds)
                if crop.isEmpty():
                    crop = bounds
            scale = min(self.width() / crop.width(), self.height() / crop.height())
            painter.translate(self.width() / 2, self.height() / 2)
            painter.scale(scale, scale)
            painter.translate(-crop.center())
            painter.setClipRect(crop)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, scale < 1)
            painter.drawImage(0, 0, self.image)
            for key in sorted(self.regions, key=lambda k: k == self.focus_id):
                selected = key == self.focus_id
                box = QRectF(*self.regions[key])
                for role, width in ((QPalette.ColorRole.Shadow, 4 if selected else 2),
                                    (QPalette.ColorRole.Highlight if selected else QPalette.ColorRole.Light,
                                     3 if selected else 1)):
                    pen = QPen(self.palette().color(role), width)
                    pen.setCosmetic(True)
                    if not selected:
                        pen.setStyle(Qt.PenStyle.DashLine)
                    painter.setPen(pen)
                    painter.drawRect(box)
        finally:
            painter.end()
