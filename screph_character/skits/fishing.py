"""Features are fished out of the picture. The first bite is not worth keeping."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, Qt
from PySide6.QtGui import QColor, QPainterPath

from .skit import (AMBER, INK, PAPER, RED, TEAL, WOOD, Pose, Skit, bump, path, pen, ramp, shape, spark, tag,
                   tint, wobble)

CASTS = (.9, 4.7)  # the rod whips forward
BITES = (2.4, 6.1)
OUT = (2.9, 7.)  # the catch leaves the picture
TOSS = 3.9
ROD = 118.


def boot():
    outline = QPainterPath(QPointF(-10, -22))
    outline.lineTo(8, -22)
    outline.lineTo(8, 2)
    outline.quadTo(26, 4, 27, 14)
    outline.lineTo(27, 19)
    outline.lineTo(-10, 19)
    outline.closeSubpath()
    return outline


def star(radius):
    outline = QPainterPath()
    for index in range(10):
        angle, reach = math.tau * index / 10 - math.pi / 2, radius if index % 2 == 0 else radius * .46
        corner = QPointF(math.cos(angle) * reach, math.sin(angle) * reach)
        outline.lineTo(corner) if index else outline.moveTo(corner)
    outline.closeSubpath()
    return outline


class Fishing(Skit):
    name = "fishing"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Порыбачить признаки")
    seconds = 9.2

    def pool(self, place):
        area = place.area
        return QPointF(min(area.center().x(), place.near + 120), min(area.center().y(), 60))

    def angle(self, t):
        """The rod in degrees, 0 points at the object, -90 up."""
        for cast, bite, out in reversed(list(zip(CASTS, BITES, OUT))):
            if t > cast - .5:
                strain = 5 * math.sin(t * 21) if bite + .3 < t < out else 0.
                return strain + path(t, (cast - .5, -65.), (cast - .12, -128.), (cast + .1, -34.), (bite, -40.),
                                     (bite + .12, -30.), (out - .1, -66.), (out + .15, -84.), (out + .6, -58.))
        return -65.

    def tip(self, t, place):
        angle = math.radians(self.angle(t))
        return place.hands["r"] + QPointF(math.cos(angle), math.sin(angle)) * ROD

    def pose(self, t, place):
        pool = self.pool(place)
        pose = Pose(emotion="friendly", watch=pool, grip=True)
        pull = max(bump(t, BITES[0], OUT[0] + .2), 1.6 * ramp(t, BITES[1], BITES[1] + .3) * (1 - ramp(t, OUT[1], OUT[1] + .15)))
        pose.reach("r", QPointF(62 - 14 * pull, 12 + 4 * pull))
        pose.reach("l", QPointF(40 - 14 * pull, 30 + 4 * pull))
        pose.palms["r"] = self.angle(t) / 2
        pose.turn = path(t, (0, 0.), (.5, .6), (OUT[0], .6), (OUT[0] + .3, .2), (TOSS + .4, .2), (CASTS[1] - .1, .6),
                         (BITES[1] + .3, .6), (BITES[1] + .5, 1.), (OUT[1], 1.), (OUT[1] + .45, 4.), (9., 4.))
        pose.lean = -7 * pull + 5 * max(wobble(t, cast, 14, 6) for cast in CASTS)
        for bite in BITES:
            if bite < t < bite + .45:
                pose.emotion = "surprised"
        if OUT[0] - .3 < t < TOSS + .6:
            pose.emotion = "curious" if t < 3.5 else "sleepy"
            pose.watch = QPointF(90, -80) if t < TOSS else QPointF(-200, -150)
            pose.tilt = 6 * ramp(t, 3.3, 3.6)
        if BITES[1] + .4 < t <= OUT[1]:
            # The big one pulls the figure along, the jetpack holds against it.
            drag = ramp(t, BITES[1] + .4, 6.8)
            pose.emotion = "focused"
            pose.x, pose.thrust = 16 * drag + 2 * math.sin(t * 31), .7 * drag
            pose.angles.update(ll=70, lk=20, rl=60, rk=20)
        if t > OUT[1]:
            pose.emotion = "happy"
            pose.x = 16 * (1 - ramp(t, OUT[1], OUT[1] + .3))
            pose.y = -16 * abs(math.sin((t - OUT[1]) * 7)) * (1 - ramp(t, 8.1, 8.5))
            pose.watch = QPointF(100, -110)
            pose.reach("l", QPointF(-60, -48), "open")
        return pose

    def hook(self, t, place):
        """The end of the line: in the air, in the picture, or carrying the catch."""
        tip, pool = self.tip(t, place), self.pool(place)
        hanging = tip + QPointF(3 * math.sin(t * 5), 46)
        for cast, bite, out in reversed(list(zip(CASTS, BITES, OUT))):
            if t > cast:
                fly = ramp(t, cast, cast + .45)
                point = hanging + (pool - hanging) * fly + QPointF(0, -70 * math.sin(math.pi * fly))
                point += QPointF(0, 2.5 * math.sin(t * 4) + 13 * bump(t, bite, bite + .35)) * fly
                if t > out - .1:
                    lift = ramp(t, out - .1, out + .45)
                    point = pool + (hanging - pool) * lift + QPointF(0, -46 * math.sin(math.pi * lift))
                return point
        return hanging

    def behind(self, painter, t, place):
        pool = self.pool(place)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for start in (CASTS[0] + .42, BITES[0], OUT[0] - .1, CASTS[1] + .42, BITES[1], 6.35, 6.6, OUT[1] - .1):
            for delay in (0., .16, .32):
                age = (t - start - delay) / .8
                if 0 < age < 1:
                    painter.setPen(pen(tint(QColor("white"), .85 * (1 - age)), 2.4))
                    painter.drawEllipse(pool, 9 + 46 * age, 4 + 19 * age)

    def front(self, painter, t, place):
        fade = ramp(t, 0, .3) * (1 - ramp(t, 8.8, 9.15))
        painter.setOpacity(fade)
        hand, tip, hook = place.hands["r"], self.tip(t, place), self.hook(t, place)
        middle = (hand + tip) / 2
        strain = max(bump(t, BITES[0], OUT[0]), 1.4 * bump(t, BITES[1], OUT[1] + .3))
        bend = QPainterPath(hand - (tip - hand) * .16)
        bend.lineTo(hand)
        across = (tip - hand) / ROD
        bend.quadTo(middle + QPointF(across.y(), -across.x()) * 16 * strain, tip)
        for color, width in ((INK, 6.4), (WOOD, 4.2)):
            painter.setPen(pen(color, width))
            painter.drawPath(bend)
        line = QPainterPath(tip)
        slack = 0. if strain > .2 or t > OUT[1] else 14.
        line.quadTo((tip + hook) / 2 + QPointF(0, slack), hook)
        painter.setPen(pen(QColor(20, 24, 28, 200), 2.6))
        painter.drawPath(line)
        painter.setPen(pen(QColor("#eef3f5"), 1.2))
        painter.drawPath(line)
        first, second = OUT
        if t < first - .1 or TOSS < t < second - .1:
            painter.setPen(pen(INK, 1.4))
            for color, top in ((RED, True), (PAPER, False)):
                painter.setBrush(color)
                painter.drawChord(int(hook.x()) - 7, int(hook.y()) - 7, 14, 14, 0 if top else 180 * 16, 180 * 16)
        elif t < TOSS:
            self.catch(painter, place, hook, boot(), QColor("#8a6a52"), "0,12", RED, ramp(t, first + .4, first + .6))
        else:
            glow = 1 + .08 * math.sin(t * 9)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tint(AMBER, .35))
            painter.drawEllipse(hook + QPointF(0, 20), 34 * glow, 34 * glow)
            self.catch(painter, place, hook, star(23), QColor("#ffd257"), "0,98", TEAL, ramp(t, second + .4, second + .6))
            spark(painter, hook + QPointF(0, 20), t - second - .1, 9, 60, AMBER, .6)
        if TOSS <= t < TOSS + .8:
            away = (t - TOSS) / .8
            painter.save()
            painter.setOpacity(1 - ramp(away, .7, 1.))
            painter.translate(hook + QPointF(-330 * away, 20 - 150 * math.sin(math.pi * away * .8)))
            painter.rotate(-500 * away)
            shape(painter, boot(), QColor("#8a6a52"))
            painter.restore()

    def catch(self, painter, place, hook, outline, color, score, ink, shown):
        painter.save()
        painter.translate(hook + QPointF(0, 20))
        shape(painter, outline, color, 2)
        painter.restore()
        tag(painter, place, hook + QPointF(0, 58), score, ink, 15, shown)
