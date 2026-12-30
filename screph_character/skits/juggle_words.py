"""The words were really read from the picture. Their cut-outs leave it and fly from hand to hand."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF, Qt
from PySide6.QtGui import QColor

from .skit import INK, TEAL, Pose, SeeingSkit, bump, pen, ramp, spark, tag, tint, wobble

PIECES = 3
BEAT = .27
FROM, UNTIL = 2.1, 4.35
HOME = .5  # the flight of a word back to its line
LEFT, RIGHT = QPointF(-60, 6), QPointF(60, 6)


class JuggleWords(SeeingSkit):
    name = "juggle_words"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Жонглировать словами с картинки")
    seconds = 5.9
    likes = "words"

    def pieces(self, place):
        """The three longest words, from the top. A frame without any gets strips of its own area."""
        words = sorted(place.sight.words, key=lambda word: -len(word.text))[:PIECES]
        return sorted(words, key=lambda word: (word.area.y(), word.area.x()))

    def home(self, index, place, words):
        if index < len(words):
            return place.patch(words[index].area)
        area = place.area
        return QRectF(area.x() + area.width() * .2, area.y() + area.height() * (.2 + .22 * index), area.width() * .5, area.height() * .13)

    def start(self, index):
        return 1.05 + .24 * index

    def cascade(self, t, index):
        beats = (t - FROM) / BEAT - index
        turn, share = divmod(beats, PIECES)
        source, goal = (LEFT, RIGHT) if (index + int(turn)) % 2 == 0 else (RIGHT, LEFT)
        carry = .8
        if share < carry:
            return source + QPointF(math.copysign(12, -source.x()), 8) * math.sin(math.pi * share / carry) + QPointF(0, -8)
        fly = (share - carry) / (PIECES - carry)
        return source + (goal - source) * fly + QPointF(0, -8 - 4 * 196 * fly * (1 - fly))

    def flight(self, t, index, home):
        """The place, the angle and how much of the way from the picture to the hands is done.

        In the hands the words only sway, so that they can be read.
        """
        start = self.start(index)
        if t < FROM:
            go = ramp(t, start, start + .6)
            goal = self.cascade(FROM, index)
            return home + (goal - home) * go + QPointF(0, -90 * math.sin(math.pi * go)), 360 * go, go
        leave = UNTIL + BEAT * index * .8
        if t < leave:
            return self.cascade(t, index), self.sway(t, index), 1.
        go = ramp(t, leave, leave + HOME)
        first = self.cascade(leave, index)
        angle = self.sway(leave, index)
        return first + (home - first) * go + QPointF(0, -110 * math.sin(math.pi * go)), angle + (360 - angle) * go, 1 - go

    def sway(self, t, index):
        return 16 * math.sin((t - FROM) * 8 + 2 * index) * ramp(t, FROM, FROM + .2)

    def pose(self, t, place):
        if t < self.OPENED:
            return self.opening(t, place)
        words = self.pieces(place)
        balls = [self.flight(t, index, self.home(index, place, words).center())[0] for index in range(PIECES)]
        pose = Pose(emotion="curious", watch=balls[0], turn=.5 * (1 - ramp(t, 1.5, 1.9)))
        if t < FROM:
            index = min(PIECES - 1, max(0, int((t - 1.05) / .24)))
            pose.watch = balls[index]
            beckon = 12 * math.sin(t * 26)
            pose.reach("r", QPointF(62, -20 + beckon) + (RIGHT - QPointF(62, -20)) * ramp(t, 1.75, FROM), "open")
            pose.reach("l", QPointF(-52, 30) + (LEFT - QPointF(-52, 30)) * ramp(t, 1.3, 1.8), "open")
        elif t < UNTIL:
            beats = (t - FROM) / BEAT
            pose.emotion = "happy" if t > 2.7 else "focused"
            for side, point, shift in (("l", LEFT, 0), ("r", RIGHT, 1)):
                phase = (beats - shift) / 2 % 1
                pose.reach(side, point + QPointF(9 * math.sin(math.tau * phase) * (1 if side == "l" else -1), 9 * math.cos(math.tau * phase)), "open")
            pose.watch = max(balls, key=lambda point: -point.y())
            pose.y = -4 * abs(math.sin(math.pi * beats / 2))
            pose.tilt = 4 * math.sin(math.pi * beats / 2)
            # A full turn on the heel while all the words are in the air.
            spin = ramp(t, 3.2, 3.75)
            if 0 < spin < 1:
                pose.turn, pose.watch = 4 * spin, None
        else:
            throws = [UNTIL + BEAT * index * .8 for index in range(PIECES)]
            swing = max(bump(t, at - .1, at + .2) for at in throws)
            pose.turn, pose.emotion = .45 * ramp(t, UNTIL - .1, UNTIL + .1) * (1 - ramp(t, 5.3, 5.5)), "happy"
            pose.watch = next((ball for ball, at in zip(balls, throws) if t < at + HOME), place.area.center())
            pose.reach("r", QPointF(48 + 20 * swing, 14 - 40 * swing), "open")
            pose.reach("l", QPointF(-50, 20), "open")
            pose.lean = 5 * swing
            if t > 5.25:
                bow = ramp(t, 5.25, 5.42) * (1 - ramp(t, 5.6, 5.75))
                pose.lean, pose.pitch, pose.watch = 13 * bow, 5 * bow, None
                pose.reach("r", QPointF(26, 24), "open")
                pose.reach("l", QPointF(-64, 4), "open")
        return pose

    def behind(self, painter, t, place):
        words = self.pieces(place)
        fade = 1 - ramp(t, 1.9, 2.2)
        self.paper(painter, t, place, fade)
        painter.save()
        painter.setOpacity(ramp(t, .85, 1.) * (1 - ramp(t, 5.5, 5.8)))
        for index in range(PIECES):
            home = self.home(index, place, words)
            _, _, away = self.flight(t, index, home.center())
            if away > 0:  # the empty place of the word on its line
                painter.fillRect(home, tint(QColor("#10161a"), .8 * min(1., away * 6)))
            back = t > UNTIL + BEAT * index * .8 + HOME
            painter.setPen(pen(tint(TEAL, 1. if back else .75), 2, Qt.PenStyle.SolidLine if back else Qt.PenStyle.DashLine))
            painter.drawRect(home)
        painter.restore()

    def front(self, painter, t, place):
        words = self.pieces(place)
        for index in range(PIECES):
            home = self.home(index, place, words)
            point, angle, away = self.flight(t, index, home.center())
            if 0 < away:
                # In the air every word has the size of a ball, whatever its size on the picture is.
                grown = min(108 / home.width(), 32 / home.height()) if home.width() else 1.
                size = 1 + (grown - 1) * away
                card = QRectF(-home.width() / 2 * size, -home.height() / 2 * size, home.width() * size, home.height() * size)
                painter.save()
                painter.translate(point)
                painter.rotate(angle)
                edge = card.adjusted(-3, -3, 3, 3)
                painter.fillRect(edge.translated(2, 3), tint(INK, .35 * away))
                painter.fillRect(edge, QColor("#f5f1e6"))
                if index < len(words):
                    place.picture(painter, card, words[index].picture)
                painter.setPen(pen(TEAL, 2.4))
                painter.drawRect(edge)
                painter.restore()
            back = UNTIL + BEAT * index * .8 + HOME
            spark(painter, home.center(), t - back + .04, 6, 34, TEAL, .3)
            if index < len(words) and t > back:
                painter.save()
                painter.setOpacity(ramp(t, back, back + .12) * (1 - ramp(t, 5.55, 5.8)))
                painter.translate(0, -5 * wobble(t, back, 14, 6))
                tag(painter, place, QPointF(home.center().x(), home.top() - 11), "%d %%" % round(100 * words[index].score), TEAL, 12)
                painter.restore()
