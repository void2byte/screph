"""Capture one managed Qt window and its owned popups, never the desktop."""
from dataclasses import dataclass
from math import ceil

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid


@dataclass(frozen=True)
class WindowCapture:
    image: QImage
    bounds: QRect
    popups: tuple


def capture_window(host: QWidget, *, trace=None) -> WindowCapture:
    if not isValid(host) or not host.isVisible() or host.isMinimized():
        raise RuntimeError("No visible managed capture window")
    host_bounds = QRect(host.mapToGlobal(QPoint()), host.size())
    bounds = QRect(host_bounds)
    popups = []
    for window in QApplication.topLevelWidgets():
        if (window is host or not isValid(window) or not window.isVisible()
                or window.windowType() != Qt.WindowType.Popup):
            continue
        owner, depth = window.parentWidget(), 0
        while owner is not None and owner is not host:
            owner, depth = owner.parentWidget(), depth + 1
        if owner is host:
            rectangle = QRect(window.mapToGlobal(QPoint()), window.size())
            bounds = bounds.united(rectangle)
            popups.append((depth, window, rectangle))
    # Parents precede submenus. Only the calling window's owner tree is used;
    # another visible test window or the user's application is not captured.
    popups.sort(key=lambda item: item[0])
    dpr = host.devicePixelRatioF()
    image = QImage(ceil(bounds.width() * dpr), ceil(bounds.height() * dpr),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(host.palette().window().color())
    painter = QPainter(image)
    try:
        if trace:
            trace("host_grab_enter")
        grabbed = host.grab()
        if trace:
            trace("host_grab_exit")
        painter.drawPixmap(host_bounds.topLeft() - bounds.topLeft(), grabbed)
        for _depth, window, rectangle in popups:
            painter.drawPixmap(rectangle.topLeft() - bounds.topLeft(), window.grab())
    finally:
        painter.end()
    metadata = tuple({"class": type(window).__name__, "object_name": window.objectName(),
                      "geometry": list(rectangle.getRect())}
                     for _depth, window, rectangle in popups)
    return WindowCapture(image, bounds, metadata)
