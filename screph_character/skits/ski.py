"""The upper outline of what stands in the frame is a slope. He rides it into the depth of the picture."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF
from PySide6.QtGui import QColor, QPainterPath

from .skit import AMBER, FLOOR, INK, PAPER, RED, TEAL, Pose, SeeingSkit, bump, pen, ramp, scatter, shape, tint

HOP, TOP = 1.15, 1.7
OFF, DOWN = 3.7, 4.35
SMALL = .42
SNOW = QColor("#e8f7ff")


class Ski(SeeingSkit):
    name = "ski"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Прокатиться по контуру")
    seconds = 5.3
    likes = "skyline"

    def slope(self, place):
        """The outline from the left to the right, smoothed as skis would do it."""
        line = [place.spot(point) for point in place.sight.skyline]
        if len(line) < 8:
            area = place.area
            line = [QPointF(area.x() + area.width() * step / 24, area.center().y() - area.height() * .3 * math.sin(step / 24 * 7)) for step in range(25)]
        if line[0].x() > line[-1].x():
            line.reverse()
        rows = [point.y() for point in line]
        return [QPointF(point.x(), sum(rows[max(0, i - 2):i + 3]) / len(rows[max(0, i - 2):i + 3])) for i, point in enumerate(line)]

    def ride(self, line, share):
        """A point of the slope and its angle."""
        spot = max(0., min(len(line) - 1.001, share * (len(line) - 1)))
        index = int(spot)
        first, second = line[index], line[index + 1]
        point = first + (second - first) * (spot - index)
        back, ahead = line[max(0, index - 1)], line[min(len(line) - 1, index + 2)]
        return point, math.degrees(math.atan2(ahead.y() - back.y(), max(1., ahead.x() - back.x())))

    def feet(self, pose, point, angle):
        """The soles, and not the middle of the body, stay on the slope."""
        pose.x, pose.y, pose.lean = point.x(), point.y() - FLOOR, angle

    def run(self, t):
        """Slow at first, fast in the end."""
        go = (t - TOP) / (OFF - TOP)
        return max(0., min(1., .55 * go + .45 * go * go))

    def pose(self, t, place):
        if t < self.OPENED:
            return self.opening(t, place)
        line = self.slope(place)
        pose = Pose(emotion="happy", watch=None, turn=.6)
        if t < HOP:
            pose.squash = 1 - .13 * ramp(t, 1., HOP)
            pose.watch = line[0]
        elif t < TOP:
            go = (t - HOP) / (TOP - HOP)
            pose.size = 1 - (1 - SMALL) * ramp(go, 0, .9)
            start = QPointF(0, FLOOR)
            point, angle = self.ride(line, 0)
            self.feet(pose, start + (point - start) * go + QPointF(0, -110 * math.sin(math.pi * go)), angle * go)
            pose.turn = .6 + .4 * go
        elif t < OFF:
            point, angle = self.ride(line, self.run(t))
            pose.size, pose.turn = SMALL, .95
            self.feet(pose, point, angle)
            pose.squash = .88 + .05 * math.sin(t * 19)
            pose.pitch = -angle * .15
            pose.emotion = "surprised" if angle > 24 else "happy"
        elif t < DOWN:
            # Off the edge with a turn in the air, bigger and bigger: he flies out of the picture.
            go = (t - OFF) / (DOWN - OFF)
            pose.size = SMALL + (1 - SMALL) * ramp(go, .1, 1)
            point, angle = self.ride(line, 1)
            goal = QPointF(0, FLOOR)
            center = point + (goal - point) * go + QPointF(0, -190 * math.sin(math.pi * go) - 100 * pose.size)
            pose.middle(center)
            pose.spin = angle * (1 - go) - 360 * ramp(go, .05, .95)
            pose.turn = .95 + 3.05 * ramp(go, .1, .95)
            pose.angles.update(la=205, lf=-10, ra=-25, rf=10)
            pose.hands = {"l": "open", "r": "open"}
        else:
            pose.squash = 1 - .2 * bump(t, DOWN, DOWN + .3)
            pose.turn = 0
            pose.angles.update(la=215, lf=-30, ra=-35, rf=30)
            pose.hands = {"l": "peace", "r": "peace"}
        if HOP < t < OFF:
            tuck = ramp(t, TOP, TOP + .3)
            pose.angles.update(la=60 - 25 * tuck, lf=-60, ra=60 - 25 * tuck, rf=-60, ll=100, lk=-34 * tuck, rl=100, rk=-34 * tuck)
            pose.hands = {"l": "fist", "r": "fist"}
        return pose

    def behind(self, painter, t, place):
        self.paper(painter, t, place, 1 - ramp(t, 4.7, 5.05))
        line = self.slope(place)
        shown = ramp(t, .9, 1.15) * (1 - ramp(t, 4.7, 5.05))
        track = QPainterPath(line[0])
        for point in line[1:]:
            track.lineTo(point)
        painter.setPen(pen(tint(TEAL, shown), 2.6))
        painter.drawPath(track)
        if TOP < t < OFF + .8:
            for index in range(26):  # snow behind the skis
                born = TOP + (OFF - TOP) * index / 26
                age = t - born
                if 0 < age < .5:
                    point, _ = self.ride(line, self.run(born))
                    point += QPointF(-40 * age * scatter(index), -90 * age * (.4 + scatter(index, 1)) + 200 * age * age)
                    painter.setPen(pen(tint(SNOW, 1 - 2 * age), 3))
                    painter.drawPoint(point)
        for number, share in enumerate((.3, .55, .8)):  # gates of the slalom are the nodes of the outline
            point, _ = self.ride(line, share)
            passed = TOP < t and self.run(t) > share
            up = ramp(t, 1. + .1 * number, 1.2 + .1 * number) * (1 - ramp(t, 4.7, 5.))
            if up > 0:
                top = point + QPointF(0, -46 * up)
                painter.setPen(pen(tint(INK, up), 4))
                painter.drawLine(point, top)
                painter.setPen(pen(tint(PAPER, up), 2))
                painter.drawLine(point, top)
                flag = QPainterPath(top)
                wave = 3 * math.sin(t * 15 + number)
                flag.lineTo(top + QPointF(17, 5 + wave))
                flag.lineTo(top + QPointF(0, 12))
                flag.closeSubpath()
                shape(painter, flag, TEAL if passed else (RED, AMBER, RED)[number], 1.4)

    def front(self, painter, t, place):
        if not HOP < t < DOWN + .35 or not place.hands:
            return
        painter.save()
        painter.setOpacity(1 - ramp(t, DOWN + .1, DOWN + .35))
        pose = self.pose(t, place)
        painter.translate(pose.x, pose.y + FLOOR)
        if pose.spin:
            middle = FLOOR * pose.size
            angle = math.radians(pose.spin)
            painter.translate(-middle * math.sin(angle), -middle * (1 - math.cos(angle)))
        painter.rotate(pose.lean + pose.spin)
        painter.scale(pose.size, pose.size)
        for shift, color in ((-5, INK), (3, RED)):
            ski = QPainterPath(QPointF(-48, shift))
            ski.lineTo(40, shift)
            ski.quadTo(56, shift, 60, shift - 13)
            painter.setPen(pen(INK, 8))
            painter.drawPath(ski)
            painter.setPen(pen(color if color is RED else AMBER, 4.4))
            painter.drawPath(ski)
        painter.restore()
