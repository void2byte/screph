"""The key points of the object make good juggling balls."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, Qt
from PySide6.QtGui import QColor, QPainterPath

from .skit import AMBER, INK, PAPER, RED, TEAL, Pose, Skit, bump, path, pen, ramp, shape, spark, tint, wobble

BALLS = 5
BEAT = .32  # one hand after the other
FROM, UNTIL = 1.5, 5.3
LOST = 6.3  # the one that went too high comes back
THROW = 7.1
COLORS = (RED, AMBER, TEAL, QColor("#6aa8ff"), QColor("#c38bff"))
LEFT, RIGHT = QPointF(-44, 14), QPointF(44, 14)


class Juggle(Skit):
    name = "juggle"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Жонглировать ключевыми точками")
    seconds = 9.8

    def corner(self, index, place):
        """The key points of the object, a star of five around its middle."""
        area = place.area
        angle = math.tau * index / BALLS - math.pi / 2
        return area.center() + QPointF(math.cos(angle) * min(area.width() * .47, 130), math.sin(angle) * min(area.height() * .47, 100))

    def cascade(self, t, index):
        """The usual three ball pattern widened to five: up from one hand, down into the other."""
        beats = (t - FROM) / BEAT - index
        turn, share = divmod(beats, BALLS)
        source, goal = (LEFT, RIGHT) if (index + int(turn)) % 2 == 0 else (RIGHT, LEFT)
        carry = .9  # the ball rests in the hand for this part of the turn
        if share < carry:
            inside = source + QPointF((source.x() > 0) * -14 + (source.x() < 0) * 14, 8) * math.sin(math.pi * share / carry)
            return inside + QPointF(0, -6)
        fly = (share - carry) / (BALLS - carry)
        return source + (goal - source) * fly + QPointF(0, -6 - 4 * 192 * fly * (1 - fly))

    def ball(self, t, index, place):
        home, start = self.corner(index, place), FROM - .05
        if t < start:
            go = ramp(t, .4 + .12 * index, .95 + .12 * index)
            goal = self.cascade(start, index)
            return home + (goal - home) * go + QPointF(0, -70 * math.sin(math.pi * go))
        if index == 0 and t > UNTIL - .9:
            # Thrown with too much feeling.
            if t < LOST:
                age = (t - (UNTIL - .9)) / (LOST - UNTIL + .9)
                first = self.cascade(UNTIL - .9, 0)
                return first + (QPointF(8, -132) - first) * age + QPointF(0, -4 * 330 * age * (1 - age))
            if t < THROW:
                age = (t - LOST) / (THROW - LOST)
                return QPointF(8 + 54 * age, -132) + (QPointF(56, 8) - QPointF(62, -132)) * age + QPointF(0, -70 * math.sin(math.pi * age))
        elif UNTIL < t < THROW:
            held = QPointF(-52, 6) if index % 2 else QPointF(52, 6)
            held += QPointF(7 * (index - 2), -9 * (index > 2))
            last = self.cascade(UNTIL, index)
            return last + (held - last) * ramp(t, UNTIL, UNTIL + .3)
        if t < THROW:
            return self.cascade(t, index)
        at = THROW + .16 * index
        go = ramp(t, at, at + .5)
        start_point = QPointF(56, 6)
        return start_point + (home - start_point) * go + QPointF(0, -110 * math.sin(math.pi * go))

    def pose(self, t, place):
        pose = Pose(emotion="friendly", watch=self.ball(t, 1, place))
        # A turn on the heel while the points are in the air, then half-side to throw them back.
        pose.turn = path(t, (0, 0.), (.3, .45), (1.1, .45), (FROM, 0.), (3.5, 0.), (4.15, 4.), (THROW - .1, 4.), (THROW + .15, 4.45), (8.3, 4.45), (8.6, 4.))
        if t < FROM:
            pose.emotion = "curious"
            up = ramp(t, .4, 1.)
            pose.reach("l", QPointF(-58, 36) + (LEFT - QPointF(-58, 36)) * up, "open")
            pose.reach("r", QPointF(58, 36) + (RIGHT - QPointF(58, 36)) * up, "open")
        elif t < UNTIL:
            beats = (t - FROM) / BEAT
            pose.emotion = "focused" if t < 2.6 else "happy"
            for side, point, shift in (("l", LEFT, 0), ("r", RIGHT, 1)):
                phase = (beats - shift) / 2 % 1
                pose.reach(side, point + QPointF(10 * math.sin(math.tau * phase) * (1 if side == "l" else -1), 9 * math.cos(math.tau * phase)), "open")
            pose.watch = QPointF(24 * math.sin(math.pi * beats), -190)
            pose.y = -3 * abs(math.sin(math.pi * beats / 2))
            pose.tilt = 4 * math.sin(math.pi * beats / 2)
            if 3.5 < t < 4.15:
                pose.watch = None
        elif t < THROW:
            pose.emotion = "curious" if t < LOST else "sleepy"
            pose.watch = self.ball(t, 0, place) if t > 5.7 or t < 5.55 else QPointF(0, -260)
            pose.reach("l", QPointF(-52, 16), "open")
            pose.reach("r", QPointF(52, 16), "open")
            pose.squash = 1 - .2 * bump(t, LOST - .01, LOST + .3)
            pose.lean = 5 * wobble(t, LOST, 13, 4)
            pose.pitch = 4 * bump(t, LOST, LOST + .35)
        else:
            swing = max(bump(t, THROW + .16 * index - .1, THROW + .16 * index + .14) for index in range(BALLS))
            pose.emotion = "happy"
            pose.watch = place.area.center()
            pose.reach("r", QPointF(54 + 14 * swing, 10 - 34 * swing), "open")
            pose.reach("l", QPointF(-54, 26))
            pose.lean = 4 * swing
            if t > 8.6:
                # The bow of an artist.
                bow = ramp(t, 8.6, 8.9) * (1 - ramp(t, 9.3, 9.6))
                pose.lean, pose.pitch, pose.squash = 13 * bow, 4 * bow, 1 - .05 * bow
                pose.reach("l", QPointF(-62, 4 + 14 * bow), "open")
                pose.reach("r", QPointF(26, 24), "open")
        return pose

    def behind(self, painter, t, place):
        done = [ramp(t, THROW + .16 * index + .45, THROW + .16 * index + .6) for index in range(BALLS)]
        fade = 1 - ramp(t, 9.3, 9.7)
        painter.setOpacity(fade)
        for index in range(BALLS):
            home = self.corner(index, place)
            painter.setPen(pen(tint(QColor("white"), .75 * (1 - done[index]) * ramp(t, .2, .5)), 1.8, Qt.PenStyle.DotLine))
            painter.drawEllipse(home, 9, 9)
        links = QPainterPath(self.corner(0, place))
        for index in range(1, BALLS + 1):  # the skeleton closes when every point is back
            links.lineTo(self.corner(index % BALLS, place))
        closed = ramp(t, 8.35, 8.6)
        painter.setBrush(tint(TEAL, .18 * closed))
        for color, width in ((INK, 5.), (TEAL, 2.8)):
            painter.setPen(pen(tint(color, closed), width))
            painter.drawPath(links)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def front(self, painter, t, place):
        painter.setOpacity(ramp(t, 0, .25) * (1 - ramp(t, 9.3, 9.7)))
        for index, color in enumerate(COLORS):
            point = self.ball(t, index, place)
            ball = QPainterPath()
            ball.addEllipse(point, 9.5, 9.5)
            shape(painter, ball, color, 1.8)
            painter.setPen(pen(PAPER, 2))
            painter.drawLine(point + QPointF(-4, 0), point + QPointF(4, 0))
            painter.drawLine(point + QPointF(0, -4), point + QPointF(0, 4))
            spark(painter, self.corner(index, place), t - THROW - .16 * index - .48, 6, 26, color, .3)
        spark(painter, QPointF(8, -122), t - LOST, 9, 46, AMBER, .35)
