"""Back-mounted metallic jetpack. Its exhaust is a living graph instead of a flame."""
import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen

from .robot_projection import YawProjection

# The jet of a real engine is squeezed by the nozzle, swells, and is squeezed again into a candle.
# Shares of the length and of the greatest half width.
JET = ((0., .34), (.17, 1.), (.37, .3), (.55, .78), (.74, .1), (.86, .34), (1., .12))
PINCHES = (.3, .5, .72)  # here pieces are torn off
# From the hottest to the cold smoke.
HEAT = ((0., (255, 250, 214)), (.18, (255, 214, 84)), (.4, (255, 140, 30)), (.66, (240, 70, 24)), (.8, (156, 116, 108)), (1., (140, 158, 168)))
SHADES = 9
INK = QColor("#242a2f")


def _exhaust_dimensions(thrust, boost):
    """Length of the jet and its greatest half width."""
    return (26+34*min(1.5, thrust)+boost*(112+25*thrust),
            9+3*min(1.5, thrust)+11*boost)


def boost_exhaust_radius(boost):
    """Conservative swept bounds for both nozzles, the jet and its smoke.

    The actor can change yaw and local exhaust direction freely. The maximum
    nozzle radius is below 56; the jet and the smoke share these dimensions.
    """
    extent, width = _exhaust_dimensions(2.4, max(0., min(1., boost)))
    return 56+math.hypot(extent*1.16, width*3.1)+8


def _between(points, share):
    for (start, first), (end, last) in zip(points, points[1:]):
        if share <= end:
            go = (share-start)/(end-start)
            if isinstance(first, tuple):
                return tuple(a+(b-a)*go for a, b in zip(first, last))
            return first+(last-first)*go*go*(3-2*go)
    return points[-1][1]


def _noise(*key):
    value = math.sin(sum(part*factor for part, factor in zip(key, (12.9898, 78.233, 37.719))))*43758.5453
    return value-math.floor(value)


def exhaust_graph(extent, width, time, index, small=False):
    """Nodes ``(x, y, heat, opacity)`` and links ``(node, node, opacity, gap)`` of one nozzle.

    A pure function of the moment. The middle of the jet overtakes its edges, so the links are
    built anew all the time. ``gap`` is the torn part in the middle of a link.
    """
    nodes, links = [], []
    count = 7 if small else 9 if extent < 60 else 14  # hovering needs only a short jet
    for number in range(count):
        lane = (-.9, .12, .9, -.4, .5)[number % 5]
        share = (time*(2.5-.8*abs(lane))+number/count+index*.43) % 1.
        breath = 1+.13*math.sin(time*23+number+index*2.1)
        x = lane*width*_between(JET, share)*breath+.1*width*math.sin(time*17+number*2.3)*share
        nodes.append((x, share*extent, .66*share, min(1., share/.05, (1-share)/.2)))
    high, wide = extent*(.34 if small else .22), width*1.5
    for first in range(count):
        a = nodes[first]
        for second in range(first):
            b = nodes[second]
            near = 1-math.hypot((a[1]-b[1])/high, (a[0]-b[0])/wide)
            if near > 0:
                links.append((first, second, min(1., 2.2*near, a[3], b[3]), 0.))
    for piece in range(2 if small else 6):  # smoke: torn pieces of the graph
        turn, age = divmod(time*(1.25+.3*_noise(piece, index))+piece*.37+index*.21, 1.)
        side = 1 if (piece+int(turn)) % 2 else -1
        luck = _noise(piece, turn, index)
        start = PINCHES[int(turn+piece) % 3]
        away = 1-(1-age)**2
        x = side*width*(.3+(1.05+.75*luck)*away)
        y = extent*(start+(.96-start)*(.35+.65*luck)*away)
        size = width*(.3+.42*away)*(.8+.4*luck)
        spin = math.tau*luck+side*2.6*age
        opacity = min(1., age/.08)*(1-age)
        base = len(nodes)
        for corner in (0., 2.4, 4.3):
            nodes.append((x+size*math.cos(spin+corner), y+.8*size*math.sin(spin+corner), min(1., .4+1.3*age), opacity))
        for link in range(3):
            torn = max(0., (age-.22-.2*link)/.22)
            if torn < 1:
                links.append((base+link, base+(link+1) % 3, opacity, torn))
    return nodes, links


def _bulbs(reach, spread):
    """The outline of the jet with its swellings, in shares of the width and of the length."""
    outline = [(_between(JET, step/24)*spread, step/24*reach) for step in range(25)]
    path = QPainterPath(QPointF(-outline[0][0], 0))
    for x, y in outline[1:]:
        path.lineTo(-x, y)
    for x, y in reversed(outline):
        path.lineTo(x, y)
    return path


def _fade(color, reach):
    gradient = QLinearGradient(0, 0, 0, reach)
    gradient.setColorAt(0, QColor(*color))
    gradient.setColorAt(1, QColor(*color[:3], 0))
    return gradient


# A faint glow holds the jet together, above all where the nodes are smaller than a pixel.
GLOW = {small: tuple((_bulbs(reach, spread), _fade((*color, alpha[small]), reach)) for reach, spread, color, alpha in (
    (.86, 1.15, (255, 112, 20), (84, 150)), (.4, .6, (255, 236, 150), (130, 200)))) for small in (False, True)}


PALETTE = tuple(tuple(QColor(*map(int, _between(HEAT, shade/(SHADES-1))), 255*(level+1)//3)
                      for level in range(3)) for shade in range(SHADES))


def _paint_exhaust(painter, extent, width, time, index, small):
    painter.save()
    painter.scale(width, extent)
    for outline, light in GLOW[small]:
        painter.fillPath(outline, light)
    painter.restore()
    nodes, links = exhaust_graph(extent, width, time, index, small)
    # Links and nodes of about the same heat share one stroke: a change of the pen costs more than a line.
    lines, dots = {}, {}
    for first, second, opacity, gap in links:
        ax, ay, heat, _ = nodes[first]
        bx, by, other, _ = nodes[second]
        parts = lines.setdefault((int((heat+other)/2*(SHADES-1)+.5), int(opacity*2.99)), [])
        if gap:
            dx, dy = (bx-ax)*(1-gap)/2, (by-ay)*(1-gap)/2
            parts.append(QLineF(ax, ay, ax+dx, ay+dy))
            parts.append(QLineF(bx, by, bx-dx, by-dy))
        else:
            parts.append(QLineF(ax, ay, bx, by))
    for x, y, heat, opacity in nodes:
        dots.setdefault((int(heat*(SHADES-1)+.5), int(opacity*2.99)), []).append(QPointF(x, y))
    weight = .86+width*.016
    pen = QPen(Qt.PenStyle.SolidLine)
    pen.setWidthF((1.5 if small else 1.1)*weight)
    for (shade, level), parts in lines.items():
        pen.setColor(PALETTE[shade][level])
        painter.setPen(pen)
        painter.drawLines(parts)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    for (shade, level), points in dots.items():
        pen.setColor(PALETTE[shade][level])
        pen.setWidthF((5.4 if small else 4.6)*weight*(1.1-.4*shade/SHADES))
        painter.setPen(pen)
        painter.drawPoints(points)


def paint_jetpack(painter, *, yaw, shell, thrust, direction, time, boost=0., small=False, behind=False):
    side = 1 if behind else -1  # the depth of the pack: seen from behind it is the nearest part
    projection = YawProjection(yaw, 84)
    thrust = max(0.0, min(2.4, float(thrust)))
    boost = max(0.0, min(1.0, float(boost)))
    length = math.hypot(direction.x(), direction.y())
    vector = direction / length if length > .001 else QPointF(0, 1)
    # Draw exhaust first so tanks, limbs and the body occlude its attachment.
    if thrust:
        for index, x in enumerate((-31, 31)):
            nozzle = projection.point(x, 36, 27*side)
            pulse = .92+.08*math.sin(time*31+index*1.7)
            extent, width = _exhaust_dimensions(thrust, boost)
            extent *= pulse
            painter.save()
            painter.translate(nozzle)
            painter.rotate(math.degrees(math.atan2(vector.y(), vector.x()))-90)
            _paint_exhaust(painter, extent, width, time, index, small)
            painter.restore()
    painter.save()
    painter.setTransform(projection.plane(24*side), True)
    gradient = QLinearGradient(-37, -31, 37, 34)
    gradient.setColorAt(0, QColor("#dce1e4"))
    gradient.setColorAt(.5, shell.darker(118))
    gradient.setColorAt(1, QColor("#66727c"))
    painter.setBrush(gradient)
    painter.setPen(QPen(INK, 1.3))
    painter.drawRoundedRect(QRectF(-35, -30, 70, 59), 9, 9)
    if not small:
        painter.setPen(QPen(QColor("#76848e"), 2))
        for y in (-18, -10, -2):
            painter.drawLine(QPointF(-22, y), QPointF(22, y))
    painter.restore()
    # Cylinders retain physical depth in side view instead of vanishing.
    tank_width = 15*projection.cosine+9*abs(projection.sine)
    for x in (-31, 31):
        center = projection.point(x, 0, 27*side)
        gradient = QLinearGradient(center.x()-tank_width/2, 0, center.x()+tank_width/2, 0)
        gradient.setColorAt(0, QColor("#75828b"))
        gradient.setColorAt(.36, QColor("#e8edef"))
        gradient.setColorAt(1, shell.darker(120))
        painter.setBrush(gradient)
        painter.setPen(QPen(INK, 1.3))
        painter.drawRoundedRect(QRectF(center.x()-tank_width/2, -27, tank_width, 59), 7, 7)
        if small:
            continue
        painter.setBrush(QColor("#535f68"))
        painter.drawRoundedRect(QRectF(center.x()-tank_width/2-1, 19, tank_width+2, 6), 2, 2)
        painter.setBrush(QColor("#303c45"))
        painter.drawRoundedRect(QRectF(center.x()-tank_width*.4, 29, tank_width*.8, 9), 2, 2)
        painter.setPen(QPen(QColor("#dbe8ee"), 1))
        painter.drawLine(QPointF(center.x()-tank_width*.25, -19), QPointF(center.x()-tank_width*.25, 12))
