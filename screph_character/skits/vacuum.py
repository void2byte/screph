"""Noise reduction with a vacuum cleaner that does not know where the noise ends."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath

from .skit import (AMBER, INK, PAPER, RED, STEEL, TEAL, Pose, Skit, box, bump, frame_lines, path, pen, ramp, rod,
                   scatter, shape, spark, wobble)

START, END = 1.1, 4.1  # the nozzle walks over the picture
GULP = 4.5  # the frame of the markup goes the same way as the noise
KICK = 6.7
LANDED = 7.6
SPECKS = 90
TANK = QPointF(-92., 74.)


class Vacuum(Skit):
    name = "vacuum"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Пропылесосить шум")
    seconds = 9.6

    def sweep(self, share, place):
        """Three rows from the top to the bottom, there and back."""
        area = place.area
        left, right = place.near + 14, min(area.right() - 8, place.near + 200)
        top, low = max(area.top() + 16, -90.), min(area.bottom() - 10, 88.)
        row = min(2, int(share * 3))
        along = .5 - .5 * math.cos(math.pi * (share * 3 - row))
        if row % 2:
            along = 1 - along
        return QPointF(left + (right - left) * along, top + (low - top) * min(1., (row + ramp(share * 3 - row, .8, 1.)) / 2))

    def nozzle(self, t, place):
        rest = QPointF(place.near - 6, 88)
        if t < START:
            return rest + (self.sweep(0., place) - rest) * ramp(t, .5, START)
        if t < END:
            return self.sweep((t - START) / (END - START), place)
        corner = QPointF(place.near + 4, min(place.area.bottom(), 88.) - 6)
        point = self.sweep(1., place)
        point += (corner - point) * ramp(t, END, GULP - .1)
        return point + (rest - point) * ramp(t, 5.4, 5.9)

    def eaten(self, index):
        """When a speck reaches the nozzle. Specks lie along its way, so no search is needed."""
        return (index + .5 * scatter(index, 5)) / SPECKS

    def shaking(self, t):
        return ramp(t, 5.1, 5.6) * (1 - ramp(t, KICK - .1, KICK))

    def tank(self, t):
        return TANK + QPointF(4 * math.sin(t * 47), -9 * abs(math.sin(t * 23))) * self.shaking(t) + QPointF(-22 * bump(t, KICK, KICK + .4), 0)

    def pose(self, t, place):
        nozzle = self.nozzle(t, place)
        pose = Pose(emotion="focused", watch=nozzle, grip=True)
        held = ramp(t, .2, .6) * (1 - ramp(t, 5.6, 6.))
        low = max(0., min(1., (nozzle.y() + 60) / 140))
        rear = QPointF(34, 22 + 14 * low)
        front = rear + (nozzle - rear) * min(1., 26 / max(1., math.hypot(nozzle.x() - rear.x(), nozzle.y() - rear.y())))
        pose.reach("r", QPointF(60, 34) + (front - QPointF(60, 34)) * held, "fist" if held > .5 else "relaxed")
        pose.reach("l", QPointF(-60, 40) + (rear - QPointF(-60, 40)) * held, "fist" if held > .5 else "relaxed")
        pose.turn = path(t, (0, 0.), (.5, .6), (START, .6), (END, .6), (5.4, .6), (5.8, -.45), (6.4, -.9), (KICK + .1, -.9), (KICK + .35, .4),
                         (LANDED, .4), (LANDED + .4, 0.))
        if START < t < END:
            pose.turn += .4 * math.sin((t - START) * math.tau / 2)
            # Housework goes better with a tune.
            pose.emotion = "happy"
            pose.lean = 5 * math.sin((t - START) * math.tau)
            pose.y = -3 * abs(math.sin(t * 9))
            pose.tilt = 5 * math.sin(t * 9)
        if GULP - .1 < t < 5.4:
            pose.emotion = "surprised"
            pose.lean = -8 * ramp(t, GULP, GULP + .2)
            pose.x = 2 * math.sin(t * 40)
        elif 5.4 <= t < KICK + .25:
            pose.emotion = "surprised" if t < 5.9 else "focused"
            pose.watch = self.tank(t)
            back = ramp(t, 6.2, 6.5) * (1 - ramp(t, KICK - .1, KICK))
            hit = ramp(t, KICK - .12, KICK) * (1 - ramp(t, KICK + .1, KICK + .25))
            pose.x = -14 * hit + 8 * back
            pose.lean = 8 * back - 6 * hit
            pose.angles.update(ll=96 - 34 * back + 52 * hit, lk=-8 - 30 * back)
        elif t >= KICK + .25:
            fly = self.flight(t, place)[0]
            pose.emotion, pose.watch = "surprised" if t < LANDED else "happy", fly
            if t < LANDED:
                pose.reach("l", QPointF(-44, -70), "open")
                pose.reach("r", QPointF(44, -70), "open")
                pose.lean = -5
            elif t > LANDED + .35:
                pose.reach("r", QPointF(60, -46), "thumbs_up")
                pose.palms["r"] = 0
        return pose

    def flight(self, t, place):
        """The frame on its way back: the centre, the size and the turn."""
        go = ramp(t, KICK, LANDED)
        start, goal = TANK + QPointF(0, -20), place.area.center()
        point = start + (goal - start) * go + QPointF(0, -190 * math.sin(math.pi * go))
        return point, .15 + .85 * go, -360 * (1 - go)

    def behind(self, painter, t, place):
        fade = ramp(t, 0, .4) * (1 - ramp(t, 9.1, 9.5))
        area = place.area
        if t < GULP + .5:
            # The frame is pulled in by the corner it was touched at.
            gone = ramp(t, GULP, GULP + .45)
            mouth = self.nozzle(t, place)
            corners = [area.topLeft(), area.topRight(), area.bottomRight(), area.bottomLeft()]
            outline = QPainterPath()
            for index, corner in enumerate(corners):
                own = min(1., gone * (1.9 if index == 3 else 1.35 if index in (0, 2) else 1.))
                point = corner + (mouth - corner) * own
                outline.lineTo(point) if index else outline.moveTo(point)
            outline.closeSubpath()
            painter.setOpacity(fade)
            painter.setPen(pen(QColor(0, 0, 0, 110), 5))
            painter.drawPath(outline)
            painter.setPen(pen(TEAL, 2.6))
            painter.drawPath(outline)
        self.canister(painter, t, place)
        painter.setPen(Qt.PenStyle.NoPen)
        share = (t - START) / (END - START)
        for index in range(SPECKS):
            due = self.eaten(index)
            shown = ramp(t, .5 * scatter(index, 6), .5 * scatter(index, 6) + .15)
            if share >= due or not shown:
                continue
            lies = self.sweep(due, place) + QPointF(52 * (scatter(index) - .5), 60 * (scatter(index, 1) - .5))
            pull = ramp(share, due - .045, due)
            point = lies + (self.nozzle(t, place) - lies) * pull
            size = (3 + 4 * scatter(index, 2)) * (1 - .6 * pull)
            blink = .55 + .45 * scatter(index, int(t * 12))
            color = QColor(PAPER if scatter(index, 3) > .45 else INK)
            color.setAlphaF(shown * blink)
            painter.fillRect(QRectF(point.x() - size / 2, point.y() - size / 2, size, size), color)

    def canister(self, painter, t, place):
        shown = ramp(t, 0, .3) * (1 - ramp(t, 8.6, 9.))
        full = .16 * ramp(t, START, END) + .34 * ramp(t, GULP + .2, GULP + .6) * (1 - ramp(t, KICK, KICK + .1)) - .16 * ramp(t, KICK, KICK + .1)
        at = self.tank(t)
        painter.save()
        painter.setOpacity(shown)
        hose = QPainterPath(at + QPointF(16, -18))
        hand = place.hands["l"]
        hose.cubicTo(at + QPointF(60, -60), hand + QPointF(-60, 30), hand)
        for color, width in ((INK, 9), (QColor("#59636b"), 6)):
            painter.setPen(pen(color, width))
            painter.drawPath(hose)
        painter.translate(at)
        painter.rotate(5 * math.sin(t * 31) * self.shaking(t) - 26 * bump(t, KICK, KICK + .4))
        for x in (-19, 19):
            painter.setPen(pen(INK, 1.4))
            painter.setBrush(QColor("#59636b"))
            painter.drawEllipse(QPointF(x, 20), 7, 7)
        painter.scale(1 + full * .7, 1 + full)
        shape(painter, box(QRectF(-31, -26, 62, 42), 15), RED, 1.6)
        shape(painter, box(QRectF(-31, -8, 62, 6), 2), PAPER, 1)
        painter.setPen(pen(INK, 1.4))
        painter.setBrush(STEEL)
        painter.drawEllipse(QPointF(-14, -16), 4, 4)
        painter.restore()
        spark(painter, at + QPointF(20, 0), t - KICK, 9, 44, AMBER, .35)
        for index in range(7):  # dust leaves with the frame
            age = t - KICK - .03 * index
            if 0 < age < .9:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(200, 205, 208, round(150 * (1 - age / .9))))
                puff = at + QPointF(50 * (scatter(index) - .5) * (1 + 2 * age), -26 - 70 * age * (.5 + scatter(index, 1)))
                painter.drawEllipse(puff, 7 + 20 * age, 7 + 20 * age)
                painter.setBrush(Qt.BrushStyle.NoBrush)

    def front(self, painter, t, place):
        shown = ramp(t, .1, .4) * (1 - ramp(t, 5.7, 6.))
        if shown > 0:
            painter.save()
            painter.setOpacity(shown)
            nozzle = self.nozzle(t, place)
            rod(painter, place.hands["l"], nozzle, 6, STEEL)
            way = nozzle - place.hands["l"]
            painter.translate(nozzle)
            painter.rotate(math.degrees(math.atan2(way.y(), way.x())) - 90)
            shape(painter, box(QRectF(-20, -4, 40, 12), 4), QColor("#59636b"))
            painter.restore()
        if t > KICK + .02:
            point, size, turn = self.flight(t, place)
            area = place.area
            painter.save()
            painter.setOpacity(1 - ramp(t, 9.1, 9.5))
            painter.translate(point)
            painter.rotate(turn)
            painter.scale(size * (1 + .1 * wobble(t, LANDED, 20, 5)), size * (1 - .1 * wobble(t, LANDED, 20, 5)))
            frame_lines(painter, QRectF(-area.width() / 2, -area.height() / 2, area.width(), area.height()))
            painter.restore()
            spark(painter, area.center(), t - LANDED, 12, .7 * max(area.width(), area.height()), PAPER, .45)
