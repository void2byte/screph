"""Text recognition by taste: the letters are eaten one by one and come back as a printed line."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF
from PySide6.QtGui import QColor

from .skit import INK, PAPER, RED, TEAL, Pose, Skit, box, bump, clip, path, pen, ramp, shape, spark, tag, tint, wobble

WORD = "SCREPH"
MEALS = tuple(1.2 + .46 * index for index in range(len(WORD)))
DOUBT = 4.3  # the question mark is swallowed
SPIT = 5.1
PRINT = 5.8
MOUTH = QPointF(0, -56)


class Letters(Skit):
    name = "letters"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Распознать текст на вкус")
    seconds = 9.

    def bites(self):
        return (*MEALS, DOUBT)

    def pose(self, t, place):
        pose = Pose(emotion="happy", watch=place.area.center())
        pose.turn = path(t, (0, 0.), (.5, .5), (DOUBT, .5), (SPIT - .3, .1), (SPIT - .05, -.4), (SPIT + .1, .7), (PRINT - .1, .7), (PRINT + .2, 0.))
        coming = next((bite for bite in self.bites() if t < bite), None)
        if coming is not None:
            index = self.bites().index(coming)
            pose.watch = self.letter(t, index, place)[0]
            wide = ramp(t, coming - .3, coming - .1) * (1 - ramp(t, coming - .03, coming + .03))
            chew = .3 * abs(math.sin(t * 24)) if 0 < index and t > .9 else 0.
            pose.mouth = max(1.15 * wide, chew)
            pose.lean, pose.pitch = 5 * wide, -5 * wide
            pose.squash = 1 - .05 * sum(abs(wobble(t, bite, 16, 9)) for bite in self.bites())
            pose.angles.update(la=128, lf=-70, ra=52, rf=70)
            pose.hands = {"l": "fist", "r": "fist"}
        elif t < SPIT:
            # Something is wrong with this one.
            pose.emotion, pose.watch = "sleepy", QPointF(0, -60)
            pose.mouth = .12 + .1 * abs(math.sin(t * 30))
            pose.yaw, pose.tilt = .16 * math.sin(t * 26), 4 * math.sin(t * 19)
            pose.reach("l", QPointF(-22, 22), "open")
            pose.lean = -9 * ramp(t, SPIT - .35, SPIT - .05)
        elif t < PRINT:
            pose.emotion, pose.watch = "surprised", QPointF(260, -40)
            pose.mouth = 1.1 * (1 - ramp(t, SPIT + .15, SPIT + .4))
            pose.lean = path(t, (SPIT, -9.), (SPIT + .1, 12.), (PRINT, 0.))
            pose.angles.update(la=150, lf=-20, ra=30, rf=20)
        else:
            pose.emotion = "focused" if t < 7. else "happy"
            pose.watch = QPointF(30, 0)
            pose.mouth = .28 if t < 7.1 else None
            pose.pitch = 1.2 * math.sin(t * 42) if t < 7. else 0.
            take = ramp(t, 6.9, 7.25)
            pose.reach("r", QPointF(62, 30) + (QPointF(58, -22) - QPointF(62, 30)) * take, "fist" if take > .5 else "relaxed")
            if t > 7.4:
                pose.angles.update(la=190, lf=-10)
                pose.hands["l"] = "thumbs_up"
        return pose

    def letter(self, t, index, place):
        """The point, the size and the turn of one letter on its way into the mouth."""
        area, bite = place.area, self.bites()[index]
        step = min(34., (area.width() - 10) / len(WORD))
        if index < len(WORD):
            start = QPointF(area.left() + 18 + step * index, max(area.top() + 24, min(area.center().y(), 10)))
        else:
            start = QPointF(area.left() + 18 + step * 2.5, min(area.bottom() - 20, start_low(area)))
        fly = ramp(t, bite - .55, bite)
        point = start + (MOUTH - start) * fly + QPointF(0, -58 * math.sin(math.pi * fly))
        return point, 1 - .55 * ramp(fly, .55, 1.), 200 * fly * (1 if index % 2 else -1)

    def front(self, painter, t, place):
        for index, sign in enumerate(WORD + "?"):
            bite = self.bites()[index]
            shown = ramp(t, .05 * index, .05 * index + .3)
            if t < bite and shown:
                point, size, turn = self.letter(t, index, place)
                self.tile(painter, place, point, size * (.6 + .4 * shown), turn, sign, shown, RED if sign == "?" else TEAL)
        if SPIT < t < PRINT + .9:
            age = t - SPIT
            point = MOUTH + QPointF(330 * age, -90 * age + 260 * age * age)
            self.tile(painter, place, point, .8 + .3 * age, 700 * age, "?", 1 - ramp(t, 6.2, 6.6), RED)
            tag(painter, place, point + QPointF(0, 34), "0,31", RED, 14, 1 - ramp(t, 6.2, 6.6))
            spark(painter, MOUTH, age, 6, 34, RED, .25)
        if t > PRINT:
            self.slip(painter, t, place)

    def tile(self, painter, place, point, size, turn, sign, opacity, color):
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(point)
        painter.scale(size, size)
        painter.rotate(turn)
        shape(painter, box(QRectF(-13, -16, 26, 32), 4), PAPER, 1.2)
        painter.setPen(pen(color, 2.4))
        painter.drawRoundedRect(QRectF(-13, -16, 26, 32), 4, 4)
        place.text(painter, QPointF(0, 0), sign, 21, INK)
        painter.restore()

    def slip(self, painter, t, place):
        """The printed line leaves the mouth, then goes to the hand."""
        out, taken = ramp(t, PRINT, 6.9), ramp(t, 6.95, 7.3)
        painter.save()
        painter.setOpacity(1 - ramp(t, 8.5, 8.9))
        corner = MOUTH + QPointF(-7, 1)
        corner += (place.hands["r"] + QPointF(-4, -44) - corner) * taken
        painter.translate(corner)
        painter.rotate(30 * (1 - taken) + 2 * math.sin(t * 5))
        length = 124 * out
        clip(painter, QRectF(0, -2, length + 3, 44))
        shape(painter, box(QRectF(-20, 0, 20 + length, 30), 2), PAPER, 1.4)
        place.text(painter, QPointF(66, 15), WORD, 22, INK)
        painter.setPen(pen(tint(QColor("#3fbf6b"), bump(t, 7.3, 9.6)), 3))
        painter.drawLine(QPointF(24, 27), QPointF(108, 27))
        painter.restore()


def start_low(area):
    return max(area.top() + 24, min(area.center().y(), 10)) + 42
