"""Small overlays derived from Capture state; no recording state of their own."""

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QIcon, QPainter, QPen


def status_icon(base: QIcon, state: str, enabled: bool) -> QIcon:
    if not enabled or state not in {"recording", "paused", "starting", "stopping", "error"}:
        return base
    icon = QIcon()
    color = {"recording": "#d93025", "paused": "#e69b00", "starting": "#2879c5",
             "stopping": "#2879c5", "error": "#d93025"}[state]
    for size in (16, 20, 24, 32, 48, 64):
        pixmap = base.pixmap(size, size)
        if pixmap.isNull():
            continue
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("white"), max(1, size / 16)))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(size * .53, size * .53, size * .43, size * .43))
        if state == "paused":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("white"))
            for x in (.65, .78):
                painter.drawRect(QRectF(size * x, size * .64, size * .055, size * .2))
        painter.end()
        icon.addPixmap(pixmap)
    return icon
