"""Back-mounted metallic jetpack and deterministic vector exhaust."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen

from .robot_projection import YawProjection


def _exhaust_dimensions(thrust, boost):
    return (24+39*min(1.5, thrust)+boost*(112+25*thrust),
            6+3*min(1.5, thrust)+8*boost)


def boost_exhaust_radius(boost):
    """Conservative swept bounds for both nozzles, flame halo and sparks.

    The actor can change yaw and local exhaust direction freely. The maximum
    nozzle radius is below 56; the plume and sparks share these dimensions.
    """
    extent, width = _exhaust_dimensions(2.4, max(0., min(1., boost)))
    return 56+math.hypot(extent*1.16, width*2.1)+8


def _paint_boost_flame(painter, extent, width, boost, time, index):
    painter.setPen(Qt.PenStyle.NoPen)
    # Broad translucent red fringe gives way to visible orange tongues and a
    # white/yellow core. Geometry and flicker depend only on the current frame.
    fringe = QPainterPath()
    fringe.moveTo(-width, 0)
    fringe.cubicTo(-width*1.8, extent*.23, -width*.9, extent*.62, 0, extent)
    fringe.cubicTo(width*.8, extent*.67, width*1.8, extent*.25, width, 0)
    fringe.closeSubpath()
    gradient = QLinearGradient(0, 0, 0, extent)
    gradient.setColorAt(0, QColor(255, 221, 110, 200))
    gradient.setColorAt(.23, QColor(255, 123, 25, 205))
    gradient.setColorAt(.65, QColor(240, 49, 13, 165))
    gradient.setColorAt(1, QColor(191, 28, 8, 0))
    painter.setBrush(gradient)
    painter.drawPath(fringe)

    flame = QPainterPath()
    flame.moveTo(-width*.75, 0)
    flame.cubicTo(-width*.93, extent*.20, -width*.48, extent*.38,
                  -width*.28, extent*.57)
    flame.lineTo(-width*.40, extent*.75)
    flame.lineTo(-width*.13, extent*.68)
    flame.lineTo(0, extent*.96)
    flame.lineTo(width*.22, extent*.70)
    flame.lineTo(width*.48, extent*.78)
    flame.cubicTo(width*.32, extent*.43, width*.97, extent*.28, width*.75, 0)
    flame.closeSubpath()
    gradient = QLinearGradient(0, 0, 0, extent)
    gradient.setColorAt(0, QColor(255, 253, 214, 255))
    gradient.setColorAt(.24, QColor(255, 216, 59, 255))
    gradient.setColorAt(.52, QColor(255, 116, 14, 245))
    gradient.setColorAt(.82, QColor(239, 52, 11, 210))
    gradient.setColorAt(1, QColor(205, 34, 9, 20))
    painter.setBrush(gradient)
    painter.drawPath(flame)

    core = QPainterPath()
    core.moveTo(-width*.43, 0)
    core.cubicTo(-width*.40, extent*.22, -width*.15, extent*.40, 0, extent*.60)
    core.cubicTo(width*.15, extent*.40, width*.40, extent*.22, width*.43, 0)
    core.closeSubpath()
    gradient = QLinearGradient(0, 0, 0, extent*.60)
    gradient.setColorAt(0, QColor(255, 255, 255, 255))
    gradient.setColorAt(.45, QColor(255, 251, 190, 255))
    gradient.setColorAt(1, QColor(255, 218, 45, 90))
    painter.setBrush(gradient)
    painter.drawPath(core)

    for spark in range(7):
        phase = (time*(1.6+.07*spark)+spark*.147+index*.37) % 1.
        spread = math.sin(spark*2.4+index*1.3)*width*(.6+1.2*phase)
        position = QPointF(spread, extent*(.73+.43*phase))
        radius = (1.1+boost*1.7)*(1.-.72*phase)
        painter.setBrush(QColor(255, int(215-110*phase), 28, int(220*(1.-phase))))
        painter.drawEllipse(position, radius*.6, radius*1.7)


def paint_jetpack(painter, *, yaw, shell, thrust, direction, time, boost=0.):
    projection = YawProjection(yaw, 84)
    ink = QColor("#242a2f")
    thrust = max(0.0, min(2.4, float(thrust)))
    boost = max(0.0, min(1.0, float(boost)))
    length = math.hypot(direction.x(), direction.y())
    vector = direction / length if length > .001 else QPointF(0, 1)
    # Draw exhaust first so tanks, limbs and the body occlude its attachment.
    if thrust:
        for index, x in enumerate((-31, 31)):
            nozzle = projection.point(x, 36, -27)
            pulse = .92+.08*math.sin(time*31+index*1.7)
            extent, width = _exhaust_dimensions(thrust, boost)
            extent *= pulse
            painter.save()
            painter.translate(nozzle)
            painter.rotate(math.degrees(math.atan2(vector.y(), vector.x()))-90)
            if boost:
                painter.save()
                painter.setOpacity(painter.opacity()*boost)
                _paint_boost_flame(painter, extent, width, boost, time, index)
                painter.restore()
                if boost >= 1.:
                    painter.restore()
                    continue
            painter.setOpacity(painter.opacity()*(1.-boost))
            extent, width = _exhaust_dimensions(thrust, 0.)
            extent *= pulse
            plume = QPainterPath()
            plume.moveTo(-width, 0)
            plume.cubicTo(-width*1.4, extent*.26, -width*.35, extent*.46,
                          -width*.25, extent*.58)
            plume.lineTo(-width*.42, extent*.72)
            plume.lineTo(-width*.14, extent*.65)
            plume.lineTo(0, extent)
            plume.lineTo(width*.28, extent*.70)
            plume.cubicTo(width*.4, extent*.51, width*1.4, extent*.29, width, 0)
            plume.closeSubpath()
            gradient = QLinearGradient(0, 0, 0, extent)
            # Low hover thrust keeps a short, visible flame at the usual small
            # character scale. Reuse the frame pulse and existing paint bounds.
            gradient.setColorAt(0, QColor(255, 245, 156, 245))
            gradient.setColorAt(.32, QColor(255, 178, 54, 245))
            gradient.setColorAt(.75, QColor(248, 86, 15, 220))
            gradient.setColorAt(1, QColor(221, 47, 3, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawPath(plume)
            core = QPainterPath()
            core.moveTo(-width*.42, 0)
            core.quadTo(-width*.32, extent*.45, 0, extent*.67)
            core.quadTo(width*.32, extent*.45, width*.42, 0)
            core.closeSubpath()
            painter.setBrush(QColor(255, 253, 221, 245))
            painter.drawPath(core)
            painter.restore()
    painter.save()
    painter.setTransform(projection.plane(-24), True)
    gradient = QLinearGradient(-37, -31, 37, 34)
    gradient.setColorAt(0, QColor("#dce1e4"))
    gradient.setColorAt(.5, shell.darker(118))
    gradient.setColorAt(1, QColor("#66727c"))
    painter.setBrush(gradient)
    painter.setPen(QPen(ink, 1.3))
    painter.drawRoundedRect(QRectF(-35, -30, 70, 59), 9, 9)
    painter.setPen(QPen(QColor("#76848e"), 2))
    for y in (-18, -10, -2):
        painter.drawLine(QPointF(-22, y), QPointF(22, y))
    painter.restore()
    # Cylinders retain physical depth in side view instead of vanishing.
    tank_width = 15*projection.cosine+9*abs(projection.sine)
    for x in (-31, 31):
        center = projection.point(x, 0, -27)
        gradient = QLinearGradient(center.x()-tank_width/2, 0, center.x()+tank_width/2, 0)
        gradient.setColorAt(0, QColor("#75828b"))
        gradient.setColorAt(.36, QColor("#e8edef"))
        gradient.setColorAt(1, shell.darker(120))
        painter.setBrush(gradient)
        painter.setPen(QPen(ink, 1.3))
        painter.drawRoundedRect(QRectF(center.x()-tank_width/2, -27, tank_width, 59), 7, 7)
        painter.setBrush(QColor("#535f68"))
        painter.drawRoundedRect(QRectF(center.x()-tank_width/2-1, 19, tank_width+2, 6), 2, 2)
        painter.setBrush(QColor("#303c45"))
        painter.drawRoundedRect(QRectF(center.x()-tank_width*.4, 29, tank_width*.8, 9), 2, 2)
        painter.setPen(QPen(QColor("#dbe8ee"), 1))
        painter.drawLine(QPointF(center.x()-tank_width*.25, -19), QPointF(center.x()-tank_width*.25, 12))
