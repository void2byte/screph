"""Nothing was found. The desert of an empty mask has its own inhabitant."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF
from PySide6.QtGui import QColor

from .skit import AMBER, INK, TEAL, Pose, SeeingSkit, pen, ramp, scatter, tag, tint, wobble

ROLL = (1.35, 3.2)
DUST = QColor("#c9a469")


class Tumbleweed(SeeingSkit):
    name = "tumbleweed"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Ничего не найдено")
    seconds = 4.7
    likes = "nothing"

    def ball(self, t, place):
        area = place.area
        radius = min(34., area.height() * .22)
        go = (t - ROLL[0]) / (ROLL[1] - ROLL[0])
        ground = area.bottom() - radius
        jump = abs(math.sin(go * math.pi * 3.5)) * area.height() * .22 * (1 - .4 * go)
        return QPointF(area.right() + radius - (area.width() + 2 * radius) * go, ground - jump), radius, go

    def pose(self, t, place):
        if t < self.OPENED:
            return self.opening(t, place)
        pose = Pose(emotion="focused", watch=place.area.center(), turn=.5)
        if t < ROLL[1]:
            # He leans into the frame and looks for anything at all.
            pose.watch = self.ball(t, place)[0] if t > ROLL[0] else place.area.center()
            pose.turn = .5 + .35 * ramp(t, 1.05, 1.3)
            pose.lean = 9 * ramp(t, 1.05, 1.35) * (1 - ramp(t, 2.7, 3.1))
            pose.reach("r", QPointF(40, -96), "open")  # a hand over the eyes
            pose.palms["r"] = 0
        else:
            shrug = ramp(t, 3.25, 3.45) * (1 - ramp(t, 4.2, 4.45))
            pose.turn = .85 * (1 - ramp(t, 3.2, 3.4))
            pose.emotion, pose.watch = "curious", None
            pose.tilt = 9 * shrug + 3 * wobble(t, 3.45, 9, 4)
            pose.y = -5 * shrug
            pose.reach("l", QPointF(-66, 8 - 16 * shrug), "open")
            pose.reach("r", QPointF(66, 8 - 16 * shrug), "open")
        return pose

    def behind(self, painter, t, place):
        area = place.area
        shown = 1 - ramp(t, 4.1, 4.4)
        self.paper(painter, t, place, shown)
        if t < 1 or shown <= 0:
            return
        painter.save()
        painter.setOpacity(shown)
        painter.setClipRect(area)
        for index in range(6):  # wind
            phase = (t * (.9 + .5 * scatter(index)) + scatter(index, 2)) % 1
            y = area.y() + area.height() * (.2 + .7 * scatter(index, 1))
            x = area.right() - (area.width() + 60) * phase
            painter.setPen(pen(tint(DUST, .5 * ramp(t, 1.1, 1.4)), 1.6))
            painter.drawLine(QPointF(x, y), QPointF(x + 34, y))
        point, radius, go = self.ball(t, place)
        if 0 < go < 1:
            painter.translate(point)
            painter.rotate(-math.degrees(area.width() * go / radius))
            # The weed is a graph that nobody has filled in.
            nodes = [QPointF(math.cos(a := index * math.tau / 9) * radius * (.62 + .38 * scatter(index)), math.sin(a) * radius * (.62 + .38 * scatter(index)))
                     for index in range(9)]
            for color, width in ((INK, 3.6), (DUST, 1.8)):
                painter.setPen(pen(color, width))
                for index in range(9):
                    for step in (1, 2, 4):
                        painter.drawLine(nodes[index], nodes[(index + step) % 9])
            painter.setPen(pen(INK, 1))
            painter.setBrush(AMBER)
            for node in nodes:
                painter.drawEllipse(node, 3, 3)
        painter.restore()

    def front(self, painter, t, place):
        shown = ramp(t, 3.3, 3.45) * (1 - ramp(t, 4.25, 4.5))
        if shown > 0:
            painter.save()
            painter.setOpacity(shown)
            tag(painter, place, place.area.center() + QPointF(0, -4 * wobble(t, 3.3, 12, 5)), "0", TEAL, 26)
            painter.restore()
