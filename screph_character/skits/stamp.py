"""The markup is accepted with a stamp. Which side of the stamp is up is a separate question."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor

from .skit import PAPER, RED, WOOD, Pose, Skit, box, path, pen, ramp, rod, scatter, shape, spark, tint, wobble

SLAM = 1.95
BACK = 2.6
FLICK = 5.1
SOLE = 132.  # the rubber below the middle of the figure that rides on the stamp


class Stamp(Skit):
    name = "stamp"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Поставить печать «Готово»")
    seconds = 8.

    def mark(self, place):
        area = place.area
        return QPointF(min(area.center().x(), place.near + 110), area.center().y())

    def ride(self, t, place):
        """Where the figure is while it rides."""
        mark = self.mark(place)
        above = QPointF(mark.x(), mark.y() - SOLE - 74)
        down = QPointF(mark.x(), mark.y() - SOLE + 4)
        lift = QPointF(0, -46)
        if t < SLAM - .22:
            return path(t, (.35, QPointF(0, 0)), (.8, lift), (1.45, above), (SLAM - .2, above + QPointF(0, -10)))
        if t < BACK:
            return path(t, (SLAM - .22, above + QPointF(0, -10)), (SLAM, down)) if t < SLAM else down
        go = ramp(t, BACK, 3.2)
        return down * (1 - go) + QPointF(0, -90 * math.sin(math.pi * go))

    def pose(self, t, place):
        mark = self.mark(place)
        pose = Pose(emotion="focused", watch=mark)
        # Nearer to the viewer at the top of the jump, a full turn on the way back.
        pose.turn = path(t, (0, 0.), (.4, .5), (SLAM, .5), (BACK, .3), (3.2, 4.), (3.4, 4.45), (FLICK + .4, 4.45), (FLICK + .7, 4.))
        pose.size = 1 + .2 * ramp(t, .5, 1.4) * (1 - ramp(t, SLAM - .16, SLAM))
        if t < 3.3:
            at = self.ride(t, place)
            pose.x, pose.y = at.x(), at.y()
            hold = ramp(t, .1, .4) * (1 - ramp(t, BACK, BACK + .25))
            if hold > .02:
                pose.grip = True
                pose.reach("l", at + QPointF(-14, 36))
                pose.reach("r", at + QPointF(14, 36))
                pose.angles.update(ll=96 + 26 * hold, lk=-6 - 40 * hold, rl=84 - 26 * hold, rk=6 + 40 * hold)
            pose.thrust = .8 * (ramp(t, .3, .5) * (1 - ramp(t, SLAM - .3, SLAM - .2)) + ramp(t, BACK, BACK + .1) * (1 - ramp(t, 3.05, 3.25)))
            pose.squash = 1 - .2 * ramp(t, SLAM - .02, SLAM + .06) * (1 - ramp(t, SLAM + .1, BACK)) + .05 * wobble(t, SLAM + .1, 22, 6)
            pose.lean = 10 * ramp(t, .8, 1.1) * (1 - ramp(t, 1.2, 1.5)) - 14 * ramp(t, BACK, BACK + .2) * (1 - ramp(t, 2.95, 3.2))
            pose.emotion = "happy" if t > SLAM else "focused"
        elif t < FLICK + .5:
            # The head turns after the letters until it finds their top.
            doubt = ramp(t, 3.4, 3.7) * (1 - ramp(t, 4.5, 4.8))
            pose.emotion = "surprised" if t < 3.9 else "curious"
            pose.tilt = 24 * doubt * (1 if t > 4.05 else ramp(t, 3.7, 4.05) * 2 - 1 if t > 3.7 else -1)
            pose.reach("l", QPointF(-38, 0) + QPointF(4 * math.sin(t * 20), 0), "open")
            near = ramp(t, 4.6, FLICK - .12) * (1 - ramp(t, FLICK + .1, FLICK + .4))
            pose.x, pose.lean = 14 * near, 5 * near
            touch = QPointF(place.near + 14, mark.y() + 8)
            up = -22 * ramp(t, FLICK - .08, FLICK + .05)
            pose.reach("r", QPointF(66, 26) + (touch - QPointF(66, 26)) * near + QPointF(0, up), "point")
        else:
            pose.emotion = "happy"
            pose.watch = mark if t < 6.2 else None
            pose.yaw = .32 * math.sin((t - FLICK) * 8) * (1 - ramp(t, 5.9, 6.2))
            pose.reach("r", QPointF(60, -46), "thumbs_up")
            pose.palms["r"] = 0
        return pose

    def turn(self, t):
        """Upside down at first, then two and a half turns after the flick."""
        return 170 + 900 * (1 - (1 - min(1., max(0., t - FLICK) / 1.1)) ** 3)

    def behind(self, painter, t, place):
        if t < SLAM:
            return
        mark = self.mark(place)
        painter.save()
        painter.setOpacity(1 - ramp(t, 7.4, 7.9))
        painter.translate(mark)
        painter.rotate(self.turn(t))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint(PAPER, .62))  # the stamp must read on a red object too
        painter.drawRoundedRect(QRectF(-74, -31, 148, 62), 10, 10)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        ink = tint(RED, .95)
        painter.setPen(pen(ink, 5))
        painter.drawRoundedRect(QRectF(-72, -29, 144, 58), 9, 9)
        painter.setPen(pen(ink, 1.6))
        painter.drawRoundedRect(QRectF(-65, -22, 130, 44), 5, 5)
        place.text(painter, QPointF(0, -1), done_word(), 30, ink)
        painter.setPen(pen(tint(QColor("white"), .3), 1.6))
        for index in range(16):  # the rubber never prints evenly
            x, y = 132 * (scatter(index) - .5), 50 * (scatter(index, 1) - .5)
            painter.drawLine(QPointF(x, y), QPointF(x + 5 * scatter(index, 2), y + 2))
        painter.restore()

    def front(self, painter, t, place):
        mark = self.mark(place)
        for delay in (0., .1):
            age = (t - SLAM - delay) / .5
            if 0 < age < 1:
                painter.setPen(pen(tint(QColor("white"), 1 - age), 5 * (1 - age) + 1))
                painter.drawEllipse(mark, 80 + 90 * age, 34 + 46 * age)
        spark(painter, mark, t - SLAM, 12, 120, QColor("#ffe2b0"), .4)
        shown = ramp(t, .05, .3) * (1 - ramp(t, BACK, BACK + .25))
        if shown <= 0:
            return
        at = self.ride(t, place)
        painter.save()
        painter.setOpacity(shown)
        painter.translate(at)
        rod(painter, QPointF(0, 40), QPointF(0, 108), 11, WOOD)
        rod(painter, QPointF(-22, 38), QPointF(22, 38), 11, WOOD)
        shape(painter, box(QRectF(-34, 100, 68, 14), 6), WOOD.darker(115))
        shape(painter, box(QRectF(-72, 112, 144, 13), 4), QColor("#59636b"))
        shape(painter, box(QRectF(-70, 124, 140, 8), 2), RED)
        painter.restore()


def done_word():
    return QCoreApplication.translate("CharacterSkit", "ГОТОВО")
