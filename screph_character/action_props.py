"""Original vector props; retained as part of the rig's bounded paint damage."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen


def paint_props(painter, robot):
    for prop in robot.action_props:
        painter.save()
        painter.setOpacity(painter.opacity()*max(0., min(1., prop.opacity)))
        if prop.kind == "smoke":
            # Finite puffs, never particles with independent timers/owners.
            for index in range(4):
                phase = min(1., prop.phase + index*.12)
                painter.setOpacity(prop.opacity*(1-phase)*.3)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#b9c7ce"))
                painter.drawEllipse(QPointF(12+20*phase+5*math.sin(index+phase*4), -60-48*phase),
                                    5+8*phase, 3+5*phase)
            painter.restore()
            continue
        wrist = robot.wrist(prop.side)
        painter.translate(wrist)
        painter.setPen(QPen(QColor("#242a2f"), 1.4))
        if prop.kind == "cigarette":
            painter.setPen(QPen(QColor("#edece4"), 4., Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(4,0), QPointF(-23,0))
            painter.setPen(QPen(QColor("#c09c6e"), 4.))
            painter.drawLine(QPointF(4,0), QPointF(-4,0))
            if .3 <= prop.phase <= .84:
                painter.setPen(QPen(QColor("#ef7756"), 3.))
                painter.drawPoint(QPointF(-24,0))
        elif prop.kind == "lighter":
            painter.setBrush(QColor("#5a9da5"))
            painter.drawRoundedRect(QRectF(-7,-14,12,23), 3,3)
            painter.setBrush(QColor("#c2c8cd"))
            painter.drawRoundedRect(QRectF(-7,-19,12,7), 1,1)
            flame = QPainterPath(QPointF(-4,-20))
            flame.quadTo(-10,-27,-1,-34)
            flame.quadTo(7,-26,2,-20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#f5ba5a"))
            painter.drawPath(flame)
        elif prop.kind == "mug":
            painter.rotate(-16*prop.phase)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#b9dde0"),4.))
            painter.drawEllipse(QRectF(10,-13,14,16))
            painter.setBrush(QColor("#70b4b8"))
            painter.setPen(QPen(QColor("#24434b"),1.4))
            painter.drawRoundedRect(QRectF(-12,-21,27,30), 4,4)
            painter.setBrush(QColor("#453328"))
            painter.drawEllipse(QRectF(-11,-23,25,6))
            painter.setPen(QPen(QColor("#d2edef"),1.3))
            painter.drawLine(QPointF(-7,-15),QPointF(-7,1))
        elif prop.kind == "watch":
            painter.setPen(QPen(QColor("#597a88"), 8.))
            painter.drawLine(QPointF(-4,-9),QPointF(-4,9))
            painter.setPen(QPen(QColor("#334b5b"),2.))
            painter.setBrush(QColor("#d8f1ee"))
            painter.drawEllipse(QPointF(-4,0),8,8)
            painter.drawLine(QPointF(-4,0),QPointF(-4,-5))
            painter.drawLine(QPointF(-4,0),QPointF(0,2))
        elif prop.kind == "magnifier":
            painter.setPen(QPen(QColor("#526b7b"), 5., Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(0,0),QPointF(-13,-19))
            painter.setPen(QPen(QColor("#6bb7c7"),3.))
            painter.setBrush(QColor(179,229,239,45))
            painter.drawEllipse(QPointF(-19,-31),17,17)
            painter.setPen(QPen(QColor("#d6f5fc"),2.))
            painter.drawArc(QRectF(-32,-44,26,26),45*16,80*16)
        painter.restore()
