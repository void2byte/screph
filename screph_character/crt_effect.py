"""Shared CRT light primitive and a destination light with no character body."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath
from PySide6.QtWidgets import QGraphicsObject

from .robot_power import OFF


def paint_crt_flare(painter, frame):
    if frame.flare_opacity <= 0 or frame.flare_width <= 0 or frame.flare_height <= 0:
        return
    painter.save()
    painter.setOpacity(painter.opacity() * frame.flare_opacity)
    width, height = frame.flare_width, frame.flare_height
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(185, 225, 244, 45))
    painter.drawRoundedRect(QRectF(-width/2-2, -height/2-2, width+4, height+4), 5, 5)
    painter.setBrush(QColor("#ffffff"))
    if height > 10:
        painter.drawRoundedRect(QRectF(-width/2, -height/2, width, height), 7, 7)
    else:
        spike = height * (.5 + 1.15 * frame.flare_spike)
        flare = QPainterPath()
        flare.moveTo(-width/2, 0)
        flare.cubicTo(-width*.18, -height*.25, -width*.09, -height/2, 0, -spike)
        flare.cubicTo(width*.09, -height/2, width*.18, -height*.25, width/2, 0)
        flare.cubicTo(width*.18, height*.25, width*.09, height/2, 0, spike)
        flare.cubicTo(-width*.09, height/2, -width*.18, height*.25, -width/2, 0)
        flare.closeSubpath()
        painter.drawPath(flare)
        painter.drawEllipse(QPointF(), min(2, width/2), min(2, height/2))
    painter.restore()


class DestinationFlare(QGraphicsObject):
    """Only phosphor light: never paints a shell, face, hands or limbs."""
    def __init__(self):
        super().__init__()
        self.frame = OFF
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self):
        return QRectF(-55, -40, 110, 80)

    def paint(self, painter, option, widget=None):
        paint_crt_flare(painter, self.frame)

    def set_frame(self, frame):
        self.frame = frame
        self.update()
