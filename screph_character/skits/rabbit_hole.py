"""A circle was found. Everything round may turn out to be a hole that leads somewhere else."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QRadialGradient

from .skit import (AMBER, FLOOR, INK, PAPER, TEAL, Pose, SeeingSkit, bump, clip, path, pen, ramp, shape, spark, tag, tint)

OPEN = (1.1, 1.5)
RUN, JUMP, FALL, GONE = 1.65, 2.05, 2.5, 2.8
EXIT, OUT, LANDED = 2.95, 3.15, 3.7
VOID = QColor("#05070a")


class RabbitHole(SeeingSkit):
    name = "rabbit_hole"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Прыгнуть в кроличью нору")
    seconds = 5.
    likes = "circle"

    def hole(self, place):
        circle = place.sight.circle
        if circle is None:  # a skit started by hand digs in the middle
            side = .4 * min(place.area.width(), place.area.height())
            return place.area.center(), side
        rect = place.patch(circle)
        return rect.center(), min(rect.width(), rect.height()) / 2

    def exit(self, place):
        """The free corner farthest from the hole. The feet land here, beside the second hole."""
        room, (center, _) = place.room.adjusted(75, 150, -75, -118), self.hole(place)
        if room.width() < 1 or room.height() < 1:
            return QPointF(0, 0)
        return max((room.topLeft(), room.topRight(), room.bottomLeft(), room.bottomRight()),
                   key=lambda point: math.hypot(point.x() - center.x(), point.y() - center.y()))

    def arrival(self, place):
        return self.exit(place)

    def pose(self, t, place):
        if t < self.OPENED:
            return self.opening(t, place)
        center, radius = self.hole(place)
        pose = Pose(emotion="curious", watch=center, turn=.5)
        rim = QPointF(max(0., center.x() - radius - 46), 0)
        if t < RUN:
            pose.emotion = "curious" if t < 1.35 else "surprised"
            pose.lean = 5 * ramp(t, 1.1, 1.4)
            pose.reach("l", QPointF(-38, 4), "open")
        elif t < JUMP:
            go = (t - RUN) / (JUMP - RUN)
            pose.turn, pose.emotion = .5 + .5 * ramp(go, 0, .3), "happy"
            pose.x, pose.lean = rim.x() * go, 9
            pose.step(t * 30, 1.7)
            swing = 40 * math.sin(t * 30)
            pose.angles.update(la=90 + swing, lf=-70, ra=90 - swing, rf=-70)
        elif t < FALL:
            # Seen from behind and smaller: he leaves into the depth of the picture.
            go = (t - JUMP) / (FALL - JUMP)
            pose.size = 1 - .55 * ramp(go, 0, 1)
            pose.middle(rim * (1 - go) + (center + QPointF(0, -34)) * go + QPointF(0, -120 * math.sin(math.pi * go)))
            pose.turn = 1 + ramp(go, .1, .7)
            pose.angles.update(la=200, lf=-20, ra=-20, rf=20, ll=120, lk=-50, rl=60, rk=50)
            pose.hands = {"l": "open", "r": "open"}
        elif t < OUT:
            go = min(1., (t - FALL) / (GONE - FALL))
            pose.size = .45 * (1 - go) + .02
            pose.middle(center + QPointF(0, -34 + 34 * go))
            pose.turn, pose.spin = 2., 420 * go * go
            pose.angles.update(la=230, lf=-10, ra=-50, rf=10)
        else:
            pose = self.elsewhere(t, place)
        if FALL - .12 < t < OUT:
            throat = QPainterPath()
            throat.addEllipse(center, radius, radius)
            above = QPainterPath()
            above.addRect(QRectF(center.x() - radius, center.y() - 600, 2 * radius, 600))
            pose.shown = throat.united(above)
        return pose

    def elsewhere(self, t, place):
        goal = self.exit(place)
        side = -1 if goal.x() > 0 else 1
        pose = Pose(emotion="surprised", watch=None)
        if t < LANDED:
            go = (t - OUT) / (LANDED - OUT)
            mouth = QPointF(goal.x() + 62 * side, goal.y())
            pose.x = mouth.x() + (goal.x() - mouth.x()) * ramp(go, .35, 1)
            pose.y = goal.y() + 235 * (1 - go) - 330 * math.sin(math.pi * go * .97)
            pose.turn = 4 * ramp(go, .1, .9)
            pose.angles.update(la=225, lf=-15, ra=-45, rf=15)
            pose.hands = {"l": "open", "r": "open"}
            if go < .5:
                pose.shown = QPainterPath()
                pose.shown.addRect(QRectF(mouth.x() - 200, goal.y() - 900, 400, 900 + FLOOR + 6))
            return pose
        pose.x, pose.y = goal.x(), goal.y()
        pose.squash = 1 - .16 * bump(t, LANDED, LANDED + .25)
        back = -.6 if goal.x() > self.hole(place)[0].x() else .6
        pose.turn = path(t, (3.9, 0.), (4.1, back), (4.45, back), (4.65, 0.))
        if t < 4.5:
            pose.emotion = "curious"
            pose.watch = self.hole(place)[0] if t > 4. else None
            pose.reach("l", QPointF(goal.x() - 40, goal.y() - 66 + 4 * math.sin(t * 26)), "open")
        else:
            pose.emotion = "happy"
            pose.reach("r", QPointF(goal.x() + 60, goal.y() - 46), "peace")
        return pose

    def behind(self, painter, t, place):
        center, radius = self.hole(place)
        self.paper(painter, t, place, 1 - ramp(t, 2.9, 3.2))
        ring = ramp(t, .95, 1.15) * (1 - ramp(t, 2.75, 2.95))
        painter.save()
        painter.setOpacity(ring)
        painter.setPen(pen(AMBER, 3.2))
        painter.drawEllipse(center, radius, radius)
        tag(painter, place, QPointF(center.x(), place.area.top() - 16), QCoreApplication.translate("CharacterSkit", "круг"), AMBER, 15)
        painter.restore()
        width = path(t, (OPEN[0], 0.), (OPEN[1], 1.), (2.7, 1.), (GONE + .1, 0.))
        if width > 0:
            self.void(painter, center, radius * width, radius * width, t)
            self.ears(painter, t, center, radius)
        goal = self.exit(place)
        side = -1 if goal.x() > 0 else 1
        width = path(t, (EXIT, 0.), (OUT, 1.), (LANDED, 1.), (LANDED + .25, 0.)) if t > EXIT else 0.
        if width > 0:
            self.void(painter, QPointF(goal.x() + 62 * side, goal.y() + FLOOR), 58 * width, 15 * width, t)

    def void(self, painter, center, width, height, t):
        depth = QRadialGradient(center, max(1., width))
        depth.setColorAt(0, VOID)
        depth.setColorAt(.8, VOID)
        depth.setColorAt(1, QColor("#1d2a33"))
        painter.setPen(pen(INK, 3))
        painter.setBrush(depth)
        painter.drawEllipse(center, width, height)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for arm in range(3):  # the edges run down the hole
            turn = QPainterPath()
            for step in range(18):
                share = 1 - step / 18
                angle = t * 5 + arm * math.tau / 3 + step * .28
                point = center + QPointF(math.cos(angle) * width * share, math.sin(angle) * height * share)
                turn.lineTo(point) if step else turn.moveTo(point)
            painter.setPen(pen(tint(TEAL, .55), 1.5))
            painter.drawPath(turn)

    def ears(self, painter, t, center, radius):
        """Somebody was here first."""
        up = ramp(t, 1.3, 1.45) * (1 - ramp(t, 1.72, 1.85))
        if up <= 0:
            return
        painter.save()
        clip(painter, QRectF(center.x() - radius, center.y() - 3 * radius, 2 * radius, 3.35 * radius))
        size = max(.5, radius / 70)
        painter.translate(center.x(), center.y() + radius * .35 + 62 * size * (1 - up))
        painter.scale(size, size)
        for side in (-1, 1):
            painter.save()
            painter.translate(13 * side, 0)
            painter.rotate(side * 8 + 5 * math.sin(t * 22 + side))
            ear = QPainterPath()
            ear.addEllipse(QPointF(0, -30), 9, 32)
            shape(painter, ear, PAPER, 1.6)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#f2a7b4"))
            painter.drawEllipse(QPointF(0, -28), 4, 22)
            painter.restore()
        painter.restore()

    def front(self, painter, t, place):
        center, radius = self.hole(place)
        spark(painter, center, t - GONE - .02, 10, radius * 1.3, TEAL, .3)
        goal = self.exit(place)
        side = -1 if goal.x() > 0 else 1
        spark(painter, QPointF(goal.x() + 62 * side, goal.y() + FLOOR), t - OUT, 10, 70, TEAL, .35)
