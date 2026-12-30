"""Edges that look like ripples are good enough to swim in."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF
from PySide6.QtGui import QColor, QPainterPath

from .skit import INK, PAPER, TEAL, Pose, SeeingSkit, bump, clip, pen, ramp, scatter, tint

LEAP, UNDER = 1.35, 1.95
UP, DOWN = 2.45, 3.75
OUT, LANDED = 3.95, 4.6
SMALL = .7
AQUA = QColor("#7fe3ff")


class Swim(SeeingSkit):
    name = "swim"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Искупаться в границах")
    seconds = 5.6
    likes = "ripples"

    def level(self, place):
        return place.area.top() + place.area.height() * .45

    def across(self, place, share):
        return place.area.left() + place.area.width() * share

    def pose(self, t, place):
        if t < self.OPENED:
            return self.opening(t, place)
        level = self.level(place)
        pose = Pose(emotion="happy", watch=place.area.center(), turn=.5)
        if t < LEAP:
            ready = ramp(t, 1., 1.25)
            pose.squash = 1 - .16 * ramp(t, 1.1, LEAP)
            pose.turn = .5 + .4 * ready
            pose.angles.update(la=150 + 40 * ready, lf=-20, ra=60 + 90 * ready, rf=20)
        elif t < UNDER:
            # Head first, and smaller: the water is inside the picture.
            go = (t - LEAP) / (UNDER - LEAP)
            pose.size = 1 - (1 - SMALL) * ramp(go, 0, .8)
            goal = QPointF(self.across(place, .38), level + 118 * SMALL)
            pose.middle(QPointF(goal.x() * ramp(go, 0, .75), goal.y() * go * go - 150 * math.sin(math.pi * min(1., go * 1.05))))
            pose.spin = 170 * ramp(go, .12, .7)
            pose.turn, pose.emotion = .9, "focused"
            pose.angles.update(la=-100, lf=6, ra=-80, rf=-6, ll=94, lk=0, rl=86, rk=0)
            pose.hands = {"l": "open", "r": "open"}
        elif t < UP:
            pose.size = SMALL
            pose.middle(QPointF(self.across(place, .3), level + 200))
        elif t < DOWN:
            # On the back, one arm after the other.
            go = (t - UP) / (DOWN - UP)
            pose.size = SMALL
            rise = 26 * (1 - ramp(t, UP, UP + .2)) + 60 * ramp(t, DOWN - .15, DOWN)
            pose.middle(QPointF(self.across(place, .24 + .52 * go), level - 9 + rise + 3 * math.sin(t * 7)))
            pose.spin = 72
            pose.turn = -.35
            stroke = t * 540
            pose.angles.update(la=stroke % 360, lf=-8, ra=(stroke + 180) % 360, rf=8)
            kick = 13 * math.sin(t * 26)
            pose.angles.update(ll=96 + kick, lk=-4, rl=84 - kick, rk=4)
            pose.hands = {"l": "open", "r": "open"}
            pose.watch = None
        elif t < OUT:
            pose.size = SMALL
            pose.middle(QPointF(self.across(place, .7), level + 200))
        elif t < LANDED:
            go = (t - OUT) / (LANDED - OUT)
            start = QPointF(self.across(place, .6), level + 110)
            pose.size = SMALL + (1 - SMALL) * ramp(go, .2, 1)
            point = start * (1 - go) + QPointF(0, -230 * math.sin(math.pi * go))
            pose.middle(point)
            pose.spin = -360 * ramp(go, .1, .95)
            pose.turn = 4 * (1 - ramp(go, 0, .9)) if go < .9 else 0.
            pose.angles.update(la=215, lf=-20, ra=-35, rf=20)
            pose.hands = {"l": "open", "r": "open"}
        else:
            # Shakes the last edges off like a dog.
            shake = 1 - ramp(t, 4.95, 5.15)
            pose.turn = .45 * math.sin(t * 34) * shake
            pose.tilt = 7 * math.sin(t * 34 + 1) * shake
            pose.squash = 1 - .14 * bump(t, LANDED, LANDED + .25)
            pose.watch = None
            if t > 5.05:
                pose.reach("r", QPointF(60, -46), "thumbs_up")
                pose.palms["r"] = 0
        if LEAP < t < LANDED:
            pose.shown = self.dry(t, place)
        return pose

    def dry(self, t, place):
        """Everything but the water. Its surface is a wave too."""
        area, level, lift = place.area, self.level(place), self.waves(t, place)
        result = QPainterPath(QPointF(-3000, -3000))
        for corner in (QPointF(3000, -3000), QPointF(3000, 3000), QPointF(area.right(), 3000)):
            result.lineTo(corner)
        steps = 24
        for index in range(steps + 1):
            x = area.right() - area.width() * index / steps
            result.lineTo(QPointF(x, level + lift(x, level)))
        result.lineTo(QPointF(area.left(), 3000))
        result.lineTo(QPointF(-3000, 3000))
        result.closeSubpath()
        return result

    def splashes(self, place):
        return ((UNDER - .13, self.across(place, .38), 1.), (UP, self.across(place, .24), .5),
                (DOWN - .1, self.across(place, .76), .5), (OUT + .05, self.across(place, .6), 1.))

    def waves(self, t, place):
        """The height of the water at this moment as a function of a point."""
        calm = 3.4 * ramp(t, .95, 1.5) * (1 - ramp(t, 4.9, 5.3))
        rings = [(center, 190 * (t - start), 15 * force * math.exp(-3 * (t - start)))
                 for start, center, force in self.splashes(place) if 0 < t - start < 1.2]

        def lift(x, y):
            height = calm * math.sin(x / 15 + t * 6 + y * .03)
            for center, radius, force in rings:
                far = abs(x - center) - radius
                if abs(far) < 60:
                    height += force * math.exp(-(far / 26) ** 2) * math.cos(far / 9)
            return height

        return lift

    def behind(self, painter, t, place):
        self.paper(painter, t, place, 1 - ramp(t, 5.1, 5.45), self.waves(t, place) if t > .95 else None,
                   AQUA if t > 1.1 else PAPER)

    def front(self, painter, t, place):
        level = self.level(place)
        for start, center, force in self.splashes(place):
            age = t - start
            for index in range(18):  # drops are pieces of the edges
                life = .55 + .35 * scatter(index, 3)
                if 0 < age < life:
                    speed = QPointF(230 * (scatter(index) - .5), -(150 + 190 * scatter(index, 1)) * (.5 + .5 * force))
                    point = QPointF(center, level) + speed * age + QPointF(0, 420 * age * age)
                    painter.setPen(pen(tint(AQUA, 1 - age / life), 2.4))
                    painter.drawLine(point, point + (speed + QPointF(0, 840 * age)) * .035)
        if UNDER + .1 < t < UP or DOWN < t < OUT:
            first = self.across(place, .38) if t < UP else self.across(place, .72)
            for index in range(7):  # where he is now
                phase = (t * 2.4 + index / 7) % 1
                painter.setPen(pen(tint(AQUA, .9 * (1 - phase)), 1.6))
                painter.drawEllipse(QPointF(first - 60 * ramp(t, UNDER, UP) + 26 * (scatter(index) - .5), level + 44 - 40 * phase), 3 + 3 * phase, 3 + 3 * phase)
        if LANDED < t < 5.1:
            for index in range(14):
                age = (t - LANDED) * 1.6 % .5
                way = QPointF(math.cos(index * 2.4), math.sin(index * 2.4))
                start = QPointF(0, -60) + way * (60 + 150 * age)
                painter.setPen(pen(tint(AQUA, 1 - 2 * age), 2.2))
                painter.drawLine(start, start + way * 7)
        if 1.05 < t < 5.05 and not (UNDER < t < UP or DOWN < t < OUT):
            self.goggles(painter, t, place)

    def goggles(self, painter, t, place):
        painter.save()
        if LEAP < t < LANDED:
            clip(painter, place.head.mapRect(QRectF(-60, -130, 120, 80)), self.dry(t, place))
        painter.setTransform(place.head, True)
        painter.setOpacity(ramp(t, 1.05, 1.2) * (1 - ramp(t, 4.9, 5.05)))
        painter.translate(0, -26 * (1 - ramp(t, 1.05, 1.25)))
        painter.setPen(pen(INK, 7))
        painter.drawLine(QPointF(-55, -88), QPointF(55, -88))
        for x in (-22, 22):
            lens = QRectF(x - 17, -103, 34, 31)
            painter.setPen(pen(INK, 7))
            painter.setBrush(tint(AQUA, .3))
            painter.drawRoundedRect(lens, 11, 11)
            painter.setPen(pen(TEAL, 3.4))
            painter.drawRoundedRect(lens, 11, 11)
        painter.restore()
