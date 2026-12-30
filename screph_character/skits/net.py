"""Tracking an object that does not want to be tracked."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath

from .skit import (INK, PAPER, RED, TEAL, WOOD, Pose, Skit, bump, frame_lines, path, pen, ramp, rod, shape, spark, tag,
                   tint, wobble)

SWINGS = (2.3, 3.7, 5.2)  # the last one is lucky
CAUGHT = SWINGS[-1]
HOME = 7.2
POLE = 74.


class Net(Skit):
    name = "net"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Поймать убегающую рамку")
    seconds = 9.

    def runner(self, t, place):
        """The centre of the running frame. It waits within the reach of the net and leaves in time."""
        area = place.area
        low, high = min(area.bottom() - 26, 74.), max(area.top() + 30, -70.)
        near, far = place.near + 44, place.near + min(210., max(130., area.width()))
        if t < CAUGHT:
            return path(t, (0., area.center()), (.9, area.center()), (1.5, QPointF(near, low)), (SWINGS[0] - .16, QPointF(near, low)),
                        (SWINGS[0] + .3, QPointF(far, low - 20)), (2.9, QPointF(far, high)),
                        (3.3, QPointF(near + 6, high + 34)), (SWINGS[1] - .16, QPointF(near + 6, high + 34)),
                        (SWINGS[1] + .3, QPointF(far - 20, low)), (4.6, QPointF(near + 26, low)), (CAUGHT, QPointF(near + 26, low)))
        struggle = (1 - ramp(t, 6.2, 6.7)) * ramp(t, CAUGHT + .2, CAUGHT + .4)
        held = QPointF(near + 26, low) + QPointF(13 * math.sin(t * 19), -26 * abs(math.sin(t * 13))) * struggle
        return held + (area.center() - held) * ramp(t, 6.7, HOME)

    def swing(self, t):
        """-100 is behind the head, 25 is on the ground in front."""
        for hit in reversed(SWINGS):
            if t > hit - .6:
                after = 25. if hit == CAUGHT else -55.
                return path(t, (hit - .6, -55.), (hit - .2, -112.), (hit, 25.), (hit + .35, 25.), (hit + .7, after))
        return -55.

    def ring(self, t, place):
        """The hoop of the net."""
        if t > CAUGHT:
            return self.runner(t, place) + QPointF(0, -4)
        angle = math.radians(self.swing(t))
        return place.hands["r"] + QPointF(math.cos(angle), math.sin(angle)) * POLE

    def pose(self, t, place):
        target = self.runner(t, place)
        pose = Pose(emotion="focused", watch=target, grip=True)
        pose.reach("r", QPointF(60, 8))
        pose.angles.update(la=140, lf=-60)
        pose.palms["r"] = self.swing(t) / 2
        pose.turn = path(t, (0, 0.), (.4, .35), (1.3, .35), (1.6, .9), (SWINGS[0], .55), (SWINGS[1] - .6, .95), (SWINGS[1], .55),
                         (CAUGHT - .6, .95), (CAUGHT, .7), (6.6, .7), (6.9, 0.))
        for hit in SWINGS:
            pose.lean += 13 * ramp(t, hit - .2, hit) * (1 - ramp(t, hit + .25, hit + .6)) - 9 * bump(t, hit - .5, hit)
        if t < 1.4:
            pose.emotion = "friendly" if t < .9 else "surprised"
        for hit in SWINGS[:-1]:
            if hit + .1 < t < hit + .7:
                pose.emotion = "surprised"
        if CAUGHT < t < 6.7:
            # The catch is stronger than it looked.
            pull = ramp(t, CAUGHT + .15, CAUGHT + .4) * (1 - ramp(t, 6.3, 6.7))
            pose.emotion = "surprised" if t < 6.2 else "focused"
            pose.x = (14 + 11 * math.sin(t * 19)) * pull
            pose.y = -17 * abs(math.sin(t * 13)) * pull
            pose.lean = 12 * math.sin(t * 15) * pull
            pose.reach("r", self.runner(t, place) + QPointF(-POLE * .8, -16))
            pose.reach("l", QPointF(pose.x + 34, 20 + pose.y))
            pose.angles.update(ll=96 + 22 * math.sin(t * 17) * pull, rl=84 + 22 * math.sin(t * 17) * pull)
        elif t >= 6.7:
            pose.reach("r", QPointF(62, 6) if t < 7.6 else QPointF(62, 30), "fist" if t < 7.6 else "relaxed")
            pose.emotion = "happy"
            if t > 7.7:
                pose.reach("l", QPointF(-60, -46), "peace")
                pose.watch = None
        return pose

    def behind(self, painter, t, place):
        area, at = place.area, self.runner(t, place)
        painter.setOpacity(1 - ramp(t, 8.5, 8.9))
        # On the object it is a frame of the markup, in flight it gets legs.
        loose = ramp(t, .7, 1.2) * (1 - ramp(t, 6.8, HOME))
        jump = 0. if t > CAUGHT else 9 * abs(math.sin(t * 16)) * loose
        for hit in SWINGS[:-1]:
            jump += 60 * bump(t, hit - .16, hit + .3)
        shiver = 2.5 * math.sin(t * 40) * bump(t, .4, 1.)
        width, height = area.width() * (1 - loose) + 66 * loose, area.height() * (1 - loose) + 50 * loose
        rect = QRectF(at.x() - width / 2 + shiver, at.y() - height / 2 - jump, width, height)
        color = TEAL if t > 6.8 else RED if loose > .5 else TEAL
        if loose > .3:
            for index, x in enumerate((-15, 15)):
                stride = 13 * math.sin(t * 22 + math.pi * index)
                foot = QPointF(rect.center().x() + x + stride, rect.bottom() + 15 * loose - max(0., stride * .4))
                rod(painter, QPointF(rect.center().x() + x, rect.bottom()), foot, 4, color)
                rod(painter, foot, foot + QPointF(6, 0), 4, color)
        frame_lines(painter, rect, color, handles=loose < .5)
        if loose > .5:
            scared = 1.35 if t < CAUGHT else .7
            for x in (-11, 11):
                painter.setPen(pen(INK, 1.4))
                painter.setBrush(PAPER)
                painter.drawEllipse(rect.center() + QPointF(x, -4), 7, 7 * scared)
                painter.setBrush(INK)
                painter.drawEllipse(rect.center() + QPointF(x - 2, -3), 2.6, 3)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if t > HOME:
            tag(painter, place, QPointF(rect.center().x(), rect.top() - 16), "0,97", TEAL, 16, ramp(t, HOME, HOME + .25))
        for hit in SWINGS[:-1]:
            tag(painter, place, rect.center() + QPointF(0, -46), "0,40", RED, 13, bump(t, hit + .2, hit + 1.))
        spark(painter, rect.center(), t - HOME, 8, 90, TEAL, .4)

    def front(self, painter, t, place):
        shown = ramp(t, .2, .6) * (1 - ramp(t, 7.4, 7.7))
        if shown <= 0:
            return
        painter.setOpacity(shown)
        hand, ring = place.hands["r"], self.ring(t, place)
        way = ring - hand
        length = max(1., math.hypot(way.x(), way.y()))
        rim = ring - way / length * (34 if t > CAUGHT else 22)
        rod(painter, hand - way / length * 16, rim, 6, WOOD)
        caught = ramp(t, CAUGHT - .06, CAUGHT)
        painter.save()
        painter.translate(ring)
        painter.rotate(math.degrees(math.atan2(way.y(), way.x())) * (1 - caught))
        bag = QPainterPath(QPointF(-24, 0) if not caught else QPointF(-46, 26))
        if caught:
            bag.cubicTo(QPointF(-40, -52), QPointF(40, -52), QPointF(46, 26))
        else:
            sway = 14 * wobble(t, SWINGS[0], 12, 3) + 14 * wobble(t, SWINGS[1], 12, 3)
            bag.cubicTo(QPointF(-20, 44 + sway), QPointF(20, 44 + sway), QPointF(24, 0))
        shape(painter, bag, tint(QColor("#e9f6f4"), .34), 1.4)
        painter.setPen(pen(tint(QColor("white"), .85), 1.3))
        for step in range(1, 6):
            share = step / 6
            left, right = bag.pointAtPercent(share / 2), bag.pointAtPercent(1 - share / 2)
            painter.drawLine(left, right)
            top = bag.pointAtPercent(share)
            painter.drawLine(QPointF(top.x(), bag.pointAtPercent(0).y()), top)
        rim_line = (QPointF(-46, 26), QPointF(46, 26)) if caught else (QPointF(-24, 0), QPointF(24, 0))
        rod(painter, *rim_line, 4, QColor("#8f9aa2"))
        painter.restore()
