"""Copy and mask an explicit Qt region, without reading field values or the screen."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from uuid import uuid4

from PySide6.QtCore import QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit, QWidget

from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import Rect


MAX_WIDGETS = 4096
MAX_SIDE = 4096
MAX_PIXELS = 16_777_216


@dataclass(frozen=True)
class RegionCapture:
    id: str
    surface_id: str
    captured_at: str
    rect: Rect
    image: QImage
    device_pixel_ratio: float
    mask_count: int


def _visible_descendants(window):
    pending = [window]
    seen = 0
    while pending:
        widget = pending.pop()
        seen += 1
        if seen > MAX_WIDGETS:
            raise ValueError("Window is too complex for verified masking")
        if not alive(widget) or not widget.isVisibleTo(window):
            continue
        yield widget
        pending.extend(child for child in widget.children() if isinstance(child, QWidget))


def _mask_plan(window, bounds):
    masks = []
    for widget in _visible_descendants(window):
        local = QRect(widget.mapTo(window, QPoint()), widget.size()).intersected(bounds)
        if local.isEmpty():
            continue
        if (widget.inherits("QWebEngineView") or widget.inherits("QOpenGLWidget") or widget.inherits("QQuickWidget")
                or widget.inherits("QWindowContainer")):
            raise ValueError("This native surface cannot be captured with verified masking")
        if (isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox))
                or isinstance(widget, QComboBox) and widget.isEditable()):
            masks.append((id(widget), local.translated(-bounds.topLeft())))
    return tuple(masks)


def capture_region(window, bounds, surface_id):
    if not alive(window) or not window.isVisible() or not isinstance(bounds, QRect):
        raise ValueError("Capture window is unavailable")
    bounds = bounds.intersected(window.rect())
    dpr = window.devicePixelRatioF()
    if bounds.isEmpty() or not math.isfinite(dpr) or not 0 < dpr <= 8:
        raise ValueError("Invalid capture geometry")
    width, height = math.ceil(bounds.width() * dpr), math.ceil(bounds.height() * dpr)
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise ValueError("Capture region exceeds the pixel budget")
    origin, size = window.mapToGlobal(bounds.topLeft()), window.size()
    masks = _mask_plan(window, bounds)
    # QWidget.grab is a repeat render of this window only, never a desktop shot.
    rendered = window.grab(bounds).toImage()
    if (rendered.isNull() or abs(rendered.width() - bounds.width() * dpr) >= 1
            or abs(rendered.height() - bounds.height() * dpr) >= 1
            or window.size() != size or window.devicePixelRatioF() != dpr
            or window.mapToGlobal(bounds.topLeft()) != origin
            or _mask_plan(window, bounds) != masks):
        raise ValueError("Capture geometry changed during rendering")
    # A fresh opaque bitmap carries no source text/EXIF or hidden alpha pixels.
    rendered.setDevicePixelRatio(1)
    image = QImage(rendered.size(), QImage.Format.Format_RGB888)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.drawImage(QPoint(), rendered)
    for _, rect in masks:
        pixel_rect = QRectF(rect.x() * dpr, rect.y() * dpr,
                            rect.width() * dpr, rect.height() * dpr).toAlignedRect()
        painter.fillRect(pixel_rect, Qt.GlobalColor.black)
    painter.end()
    return RegionCapture(uuid4().hex, surface_id, datetime.now(timezone.utc).isoformat(),
                         Rect(origin.x(), origin.y(), bounds.width(), bounds.height()),
                         image, dpr, len(masks))
