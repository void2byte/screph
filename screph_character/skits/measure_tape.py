"""The object is measured with a tape. The tape has a strong spring."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QPointF, QRectF
from PySide6.QtGui import QColor

from .skit import AMBER, INK, STEEL, TEAL, Pose, Skit, box, bump, path, pen, ramp, shape, spark, tag, wobble

OUT = (1., 2.3)  # the end of the tape walks to the far edge
PRESS = 4.
WHIP = 4.75
STOP = 5.15
YELLOW = QColor("#ffd84a")


class MeasureTape(Skit):
    name = "measure_tape"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Измерить рулеткой")
    seconds = 9.

    def far(self, place):
        return min(place.area.right(), place.near + 260)

    def line(self, place):
        return max(-46., min(place.area.top() - 14, 10.))

    def end(self, t, place):
        near, far = place.near - 6, self.far(place)
        return QPointF(path(t, (OUT[0], near), (OUT[1], far + 8), (OUT[1] + .15, far)), self.line(place))

    def travel(self, t, place):
        """The spring wins: the figure is what goes to the end of the tape."""
        way = self.far(place) - 74
        if t < WHIP:
            return 0.
        if t < STOP:
            return way * ((t - WHIP) / (STOP - WHIP)) ** 2
        return way * (1 - ramp(t, 6.9, 7.9))

    def pose(self, t, place):
        line, end = self.line(place), self.end(t, place)
        pose = Pose(emotion="focused", watch=end, grip=True)
        hold = QPointF(66, max(-34., min(line + 10, 24.)))
        shown = ramp(t, .2, .6)
        pose.reach("r", QPointF(60, 38) + (hold - QPointF(60, 38)) * shown, "fist" if shown > .4 else "relaxed")
        pose.angles.update(la=128, lf=-70)
        pose.hands["l"] = "fist"
        pose.turn = path(t, (0, 0.), (.6, .55), (PRESS - .2, .55), (PRESS, .3), (WHIP - .1, .3), (WHIP + .1, .95), (STOP, .95), (STOP + .4, 0.))
        if OUT[1] + .2 < t < PRESS:
            pose.emotion = "happy"
            pose.pitch = 2.2 * bump(t, 2.8, 3.1) + 2.2 * bump(t, 3.2, 3.5)
        if PRESS <= t < WHIP:
            # It clicks, but nothing comes back.
            click = max(bump(t, PRESS, PRESS + .25), bump(t, PRESS + .3, PRESS + .55))
            pose.emotion = "curious"
            pose.watch = hold
            pose.reach("l", hold + QPointF(-8, -22 + 10 * click), "point")
            pose.squash = 1 - .1 * ramp(t, WHIP - .15, WHIP)
        elif WHIP <= t < STOP:
            fly = (t - WHIP) / (STOP - WHIP)
            pose.emotion, pose.mouth = "surprised", 1.
            pose.x = self.travel(t, place)
            pose.y = -26 * math.sin(math.pi * min(1., fly * 1.1))
            pose.lean = 34 * ramp(fly, 0, .4)
            pose.reach("r", QPointF(pose.x + 62, hold.y() + pose.y * .4))
            pose.reach("l", QPointF(pose.x - 66, -36 + pose.y), "open")
            pose.angles.update(ll=150, lk=-20, rl=138, rk=-10)
        elif t >= STOP:
            pose.x = self.travel(t, place)
            blow = 1 - ramp(t, STOP + .1, STOP + .7)
            pose.lean = 34 * math.exp(-6 * (t - STOP)) - 9 * wobble(t, STOP, 11, 3)
            pose.squash = 1 - .16 * bump(t, STOP, STOP + .3)
            if t < 6.7:
                pose.emotion = "surprised" if t < 5.6 else "sleepy"
                pose.yaw, pose.watch = .2 * math.sin(t * 14) * (1 - ramp(t, 6.2, 6.6)), None
                pose.reach("r", QPointF(pose.x + 60, hold.y() + (34 - hold.y()) * (1 - blow)))
                pose.angles.update(la=140, lf=-20)
                pose.hands["l"] = "open"
            else:
                # Walks home as if nothing had happened.
                walk = ramp(t, 6.8, 7.) * (1 - ramp(t, 7.8, 8.))
                pose.step((t - 6.8) * 13, walk)
                pose.turn = -walk
                pose.emotion = "friendly" if t < 7.9 else "happy"
                pose.mouth = .3 if t < 7.9 else None
                pose.watch = QPointF(-160, -130) if t < 7.9 else QPointF(place.area.center().x(), line - 24)
                pose.grip = False
                pose.angles.update(ra=70 - 14 * math.sin((t - 6.8) * 13) * walk, rf=14, la=110 + 14 * math.sin((t - 6.8) * 13) * walk, lf=-14)
                pose.reaches.clear()
                pose.hands = {"l": "relaxed", "r": "relaxed"}
        return pose

    def behind(self, painter, t, place):
        fade = 1 - ramp(t, 8.5, 8.9)
        line, far = self.line(place), self.far(place)
        size = QCoreApplication.translate("CharacterSkit", "{0} px").format(round(place.area.width()))
        middle = QPointF((place.near + far) / 2, line - 26)
        if t > STOP + .5:  # the size stays on the picture as a dimension line
            left, right = QPointF(place.near, line), QPointF(far, line)
            painter.setOpacity(fade * ramp(t, STOP + .5, STOP + .9))
            for color, width in ((INK, 5), (TEAL, 2.6)):
                painter.setPen(pen(color, width))
                painter.drawLine(left, right)
                for point, way in ((left, 1), (right, -1)):
                    painter.drawLine(point + QPointF(0, -9), point + QPointF(0, 9))
                    painter.drawLine(point, point + QPointF(8 * way, -5))
                    painter.drawLine(point, point + QPointF(8 * way, 5))
        shake = 5 * wobble(t, WHIP, 30, 6)
        painter.setOpacity(fade)
        tag(painter, place, middle + QPointF(0, shake), size, TEAL, 17, ramp(t, 2.5, 2.8))

    def front(self, painter, t, place):
        line, end, far = self.line(place), self.end(t, place), self.far(place)
        shown = ramp(t, .2, .5) * (1 - ramp(t, 6.3, 6.6))
        if shown <= 0:
            return
        painter.setOpacity(shown)
        case = place.hands["r"] + QPointF(6, -8)
        if OUT[0] - .1 < t < STOP:
            start = QPointF(case.x() + 10, case.y() + 4)
            sag = 3 * math.sin(t * 17) * (t < OUT[1]) + 6 * bump(t, PRESS, WHIP)
            self.blade(painter, start, end + QPointF(0, sag * .2))
        painter.save()
        painter.translate(case)
        shape(painter, box(QRectF(-14, -15, 30, 28), 9), QColor("#2f373d"), 1.6)
        painter.setPen(pen(INK, 1.2))
        painter.setBrush(YELLOW)
        painter.drawEllipse(QPointF(0, -1), 8, 8)
        shape(painter, box(QRectF(-5, -19 + 3 * bump(t, PRESS, PRESS + .25) + 3 * bump(t, PRESS + .3, PRESS + .55), 11, 6), 2), QColor("#e2534f"), 1.2)
        painter.restore()
        spark(painter, QPointF(far, line), t - STOP, 12, 70, AMBER, .45)
        if STOP + .1 < t < 6.5:
            for index in range(4):  # stars around the head
                angle = t * 6 + math.tau * index / 4
                star = QPointF(self.travel(t, place) + 64 * math.cos(angle), -124 + 13 * math.sin(angle))
                spark(painter, star, .05, 5, 11, AMBER, .35)

    def blade(self, painter, start, end):
        way = end - start
        length = math.hypot(way.x(), way.y())
        if length < 4:
            return
        painter.save()
        painter.translate(start)
        painter.rotate(math.degrees(math.atan2(way.y(), way.x())))
        shape(painter, box(QRectF(0, -6, length, 12), 1.5), YELLOW, 1.3)
        painter.setPen(pen(INK, 1.2))
        for index in range(1, int(length / 7)):
            x = length - index * 7  # the marks leave the case together with the tape
            painter.drawLine(QPointF(x, -6), QPointF(x, 1 if index % 5 == 0 else -2))
        shape(painter, box(QRectF(length - 3, -8, 5, 20), 1), STEEL, 1.2)
        painter.restore()
