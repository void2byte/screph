"""Capture of a frame with a camera that is held the wrong way round."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QRadialGradient

from .skit import (AMBER, INK, PAPER, TEAL, Pose, Skit, box, frame_lines, path, pen, ramp, shape, spark, tag, tint,
                   wobble)

FLASHES = (1.5, 6.3)
SHEET = 2.2  # the picture leaves the camera
LOOK = 3.7
AWAY = 4.8
TURN = 5.1


class Photo(Skit):
    name = "photo"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Сфотографировать кадр")
    seconds = 8.6

    def pose(self, t, place):
        pose = Pose(emotion="friendly", watch=QPointF(90, -40), grip=True)
        raised = ramp(t, .2, .7) * (1 - ramp(t, SHEET + .3, 3.)) + ramp(t, AWAY, TURN) * (1 - ramp(t, 7.6, 8.))
        rest = QPointF(58, 34)
        pose.reach("r", rest + (QPointF(80, -28) - rest) * raised)
        pose.reach("l", QPointF(-58, 34) + (QPointF(46, -8) - QPointF(-58, 34)) * raised, "fist" if raised > .4 else "relaxed")
        # Blinded by the flash he turns on the spot until he sees again.
        pose.turn = path(t, (0, 0.), (.5, .6), (FLASHES[0], .6), (FLASHES[0] + .25, 0.), (2.85, 4.), (LOOK - .2, 4.4), (AWAY, 4.4),
                         (TURN, 4.75), (FLASHES[1], 4.75), (FLASHES[1] + .4, 4.4), (7.7, 4.))
        if FLASHES[0] < t < 2.9:
            # Nothing but white.
            pose.emotion, pose.watch = "surprised" if t < 1.75 else "sleepy", QPointF(0, -60)
            pose.lean = -11 * ramp(t, FLASHES[0], FLASHES[0] + .1) * (1 - ramp(t, 2.5, 2.9))
            pose.yaw = .22 * math.sin(t * 17) * (1 - ramp(t, 2.4, 2.8))
        elif 2.9 <= t < LOOK:
            pose.emotion, pose.watch = "curious", QPointF(70, -30)
            pose.reach("r", QPointF(66 + 5 * math.sin(t * 34), -12))
        elif LOOK <= t < AWAY:
            pose.emotion, pose.watch = "surprised" if t < 4.3 else "curious", QPointF(80, -36)
            pose.reach("r", QPointF(72, -10))
            pose.tilt = 9 * ramp(t, 4.2, 4.45)
        elif t < FLASHES[1]:
            pose.emotion = "focused"
            pose.lean = 4 * ramp(t, 5.7, 6.)
        else:
            pose.emotion, pose.watch = "happy", place.area.center()
            pose.lean = -5 * wobble(t, FLASHES[1], 14, 6)
            if t > 7.7:
                pose.reach("l", QPointF(-60, -46), "thumbs_up")
        return pose

    def behind(self, painter, t, place):
        shot = t - FLASHES[1]
        if shot < -.7:
            return
        spread = 60 * (1 - ramp(shot, -.7, 0.))
        rect = place.area.adjusted(-spread, -spread, spread, spread)
        frame_lines(painter, rect, TEAL, ramp(shot, -.7, -.3) * (1 - ramp(t, 8., 8.4)))
        if 0 < shot < .5:
            painter.fillRect(place.area, tint(QColor("white"), .85 * (1 - ramp(shot, .05, .5))))
        tag(painter, place, QPointF(rect.center().x(), rect.top() - 18), QCoreApplication.translate("CharacterSkit", "Кадр сохранён"),
            TEAL, 16, ramp(shot, .4, .65) * (1 - ramp(t, 8., 8.4)))

    def front(self, painter, t, place):
        for flash, center in ((FLASHES[0], QPointF(58, -52)), (FLASHES[1], QPointF(118, -46))):
            age = t - flash
            if 0 < age < .45:
                light = QRadialGradient(center, 190)
                light.setColorAt(0, tint(QColor("white"), 1 - ramp(age, .08, .45)))
                light.setColorAt(.35, tint(QColor("white"), .75 * (1 - ramp(age, .05, .4))))
                light.setColorAt(1, tint(QColor("white"), 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(light)
                painter.drawEllipse(center, 190, 190)
                painter.setBrush(Qt.BrushStyle.NoBrush)
        if 1.8 < t < 2.9:
            for index in range(5):  # stars around the head
                angle = t * 5 + math.tau * index / 5
                point = QPointF(-6 + 66 * math.cos(angle), -124 + 14 * math.sin(angle))
                spark(painter, point, .05, 5, 11, AMBER, .35)
        raised = ramp(t, .2, .5) * (1 - ramp(t, SHEET + .5, 3.)) if t < 3.2 else ramp(t, AWAY + .1, TURN) * (1 - ramp(t, 7.8, 8.1))
        if raised > 0:
            facing = -1 if t < 3.2 else path(t, (TURN + .1, -1.), (TURN + .5, 1.))
            self.camera(painter, place.hands["r"] + QPointF(-14, -14), facing, raised, t)
        if SHEET < t < AWAY + .35:
            self.sheet(painter, t, place)

    def camera(self, painter, at, facing, opacity, t):
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(at)
        painter.scale(facing if abs(facing) > .08 else .08, 1)
        shape(painter, box(QRectF(-24, -40, 20, 12), 3), QColor("#59636b"))
        shape(painter, box(QRectF(-28, -30, 52, 40), 6), QColor("#3a444b"), 1.6)
        painter.fillRect(QRectF(-27, -18, 50, 5), QColor("#e2534f"))
        shape(painter, box(QRectF(22, -24, 14, 28), 3), QColor("#59636b"))
        shape(painter, box(QRectF(35, -20, 5, 20), 2), QColor("#9fd8e6"))
        flash = QColor("white") if any(0 <= t - moment < .2 for moment in FLASHES) else QColor("#d9e3e8")
        shape(painter, box(QRectF(12, -40, 14, 11), 2), flash)
        painter.restore()

    def sheet(self, painter, t, place):
        """The picture develops while it is shaken. It shows the photographer."""
        out, held = ramp(t, SHEET, 2.7), ramp(t, 2.75, 3.)
        point = QPointF(66, -16 + 40 * out) + (place.hands["r"] + QPointF(16, -30) - QPointF(66, 24)) * held
        fly = max(0., t - AWAY)
        point += QPointF(-420 * fly, -260 * fly + 500 * fly * fly)
        painter.save()
        painter.setOpacity(ramp(t, SHEET, SHEET + .15) * (1 - ramp(t, AWAY + .15, AWAY + .33)))
        painter.translate(point)
        painter.rotate(6 + 13 * math.sin(t * 34) * ramp(t, 2.95, 3.1) * (1 - ramp(t, 3.5, LOOK)) - 700 * fly)
        painter.scale(1 + .35 * ramp(t, LOOK - .1, LOOK + .2), 1 + .35 * ramp(t, LOOK - .1, LOOK + .2))
        shape(painter, box(QRectF(-25, -28, 50, 60), 2), PAPER, 1.4)
        view = QRectF(-20, -23, 40, 40)
        painter.fillRect(view, QColor("#27313a"))
        ready = ramp(t, 3.1, LOOK)
        painter.setOpacity(painter.opacity() * ready)
        painter.fillRect(view, QColor("#7e97a3"))
        shape(painter, box(QRectF(-15, -16, 30, 24), 4), QColor("#d5d9dc"), 1.2)
        shape(painter, box(QRectF(-12, -13, 24, 18), 3), QColor("#171d22"), .8)
        painter.setPen(pen(PAPER, 1.6))
        painter.drawEllipse(QPointF(-5, -7), 2.8, 2.8)
        painter.drawEllipse(QPointF(5, -7), 2.8, 2.8)
        painter.drawEllipse(QPointF(0, 1), 2, 2.8)
        shoulders = QPainterPath(QPointF(-12, 17))
        shoulders.quadTo(QPointF(0, 4), QPointF(12, 17))
        shape(painter, shoulders, QColor("#aeb3b7"), 1.2)
        painter.restore()
        painter.setPen(INK)
