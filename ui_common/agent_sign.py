"""The sign of what an agent does: beside the character above the Canvas and on the tab of its dialogue."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen

_RED = QColor("#d8434b")


def _glyph(painter, center, text, size, color):
    font = painter.font()
    font.setPixelSize(size)
    font.setBold(True)
    path = QPainterPath()
    path.addText(QPointF(), font, text)
    # By the drawn letter, not by its line: that is not in the middle of a circle.
    path.translate(center - path.boundingRect().center())
    painter.fillPath(path, color)


def draw_sign(painter: QPainter, center: QPointF, sign: str, palette: QPalette) -> None:
    """About 14 px. The outlines differ, not only the colors."""
    x, y = center.x(), center.y()
    text, accent = palette.color(QPalette.ColorRole.WindowText), palette.color(QPalette.ColorRole.Highlight)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    if sign == "asks":
        painter.setBrush(accent)
        painter.drawEllipse(center, 7.5, 7.5)
        _glyph(painter, center, "?", 12, palette.color(QPalette.ColorRole.HighlightedText))
    elif sign == "failed":
        triangle = QPainterPath(QPointF(x, y - 6))
        triangle.lineTo(x + 6.5, y + 5.5)
        triangle.lineTo(x - 6.5, y + 5.5)
        triangle.closeSubpath()
        painter.setBrush(_RED)
        painter.setPen(QPen(_RED, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPath(triangle)
        _glyph(painter, QPointF(x, y + 1.5), "!", 10, QColor("white"))
    elif sign == "works":
        painter.setBrush(text)
        for shift in (-5, 0, 5):
            painter.drawEllipse(QPointF(x + shift, y + 1), 1.6, 1.6)
    elif sign == "answered":
        painter.setBrush(accent)
        painter.drawEllipse(center, 4.5, 4.5)
    elif sign == "stopped":
        painter.setBrush(text)
        for shift in (-4.5, 1.5):
            painter.drawRoundedRect(QRectF(x + shift, y - 5, 3, 10), 1, 1)
    elif sign == "listens":
        painter.setBrush(_RED)
        painter.drawRoundedRect(QRectF(x - 2.5, y - 7, 5, 8.5), 2.5, 2.5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_RED, 1.4))
        painter.drawArc(QRectF(x - 4.8, y - 5.5, 9.6, 9.6), 180 * 16, 180 * 16)
        painter.drawLine(QPointF(x, y + 4), QPointF(x, y + 7))
    painter.restore()


__all__ = ["draw_sign"]
