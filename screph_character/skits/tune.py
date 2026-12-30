"""A parameter gets a new value. The field works like a slot machine, but the result is known."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF
from PySide6.QtGui import QColor

from .skit import AMBER, INK, PAPER, STEEL, TEAL, Pose, Skit, box, bump, clip, path, pen, ramp, rod, scatter, shape, spark, tint, wobble

GRAB, PULL, DROP = .35, .5, .85
STOP = 1.75  # the last digit stands still
FIELD_HEIGHT = 125.  # a line of a form beside a figure of the working size, anything higher is a picture


class Tune(Skit):
    name = "tune"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Подобрать значение параметра")
    seconds = 2.8

    def field(self, place):
        """The field itself, or one in the middle of a big object."""
        area = place.area
        if area.height() <= FIELD_HEIGHT:
            return area
        width = min(170., area.width() * .9)
        return QRectF(area.center().x() - width / 2, area.center().y() - 24, width, 48)

    def lever(self, t, place):
        field = self.field(place)
        angle = path(t, (PULL, -62.), (DROP, 42.), (DROP + .3, -62.)) + 9 * wobble(t, DROP + .3, 24, 8)
        pivot = QPointF(field.left() - 9, field.center().y())
        turn = math.radians(180 - angle)
        return pivot, pivot + QPointF(math.cos(turn), -math.sin(turn)) * 40

    def pose(self, t, place):
        field = self.field(place)
        _, ball = self.lever(min(t, DROP + .05), place)
        pose = Pose(emotion="focused", watch=ball, turn=path(t, (0, 0.), (.3, .7), (STOP, .55), (STOP + .3, 0.)))
        # The lever is pulled with the whole weight.
        lift = ramp(t, .1, GRAB) * (1 - ramp(t, DROP + .1, DROP + .35))
        pose.y = (min(0., ball.y() + 30) - 6 * bump(t, PULL - .1, DROP)) * lift
        pose.thrust = min(.5, max(0., -pose.y / 60))
        pose.x = max(0., ball.x() - 78) * lift
        rest = QPointF(58, 30)
        pose.reach("r", rest + (ball - rest) * ramp(t, .1, GRAB) * (1 - ramp(t, DROP + .05, DROP + .25)), "fist" if lift > .5 else "relaxed")
        pose.lean = 12 * ramp(t, PULL, DROP) * (1 - ramp(t, DROP, DROP + .3))
        pose.squash = 1 - .1 * bump(t, DROP - .1, DROP + .25)
        if DROP + .2 < t < STOP:
            # Fingers crossed: both fists shake while the digits run.
            pose.emotion, pose.watch = "surprised", field.center()
            shake = 4 * math.sin(t * 40)
            pose.reach("l", QPointF(-26, -4 + shake), "fist")
            pose.reach("r", QPointF(34, -4 - shake), "fist")
        elif t >= STOP:
            pose.emotion, pose.watch = "happy", field.center() if t < STOP + .3 else None
            pose.y = -22 * abs(math.sin(math.pi * (t - STOP) / .4)) if t < STOP + .4 else 0.
            pose.reach("r", QPointF(58, pose.y - 46), "thumbs_up")
            pose.palms["r"] = 0
        return pose

    def behind(self, painter, t, place):
        field = self.field(place)
        painter.setOpacity(ramp(t, 0, .2) * (1 - ramp(t, 2.45, 2.7)))
        pivot, ball = self.lever(t, place)
        rod(painter, pivot, ball, 4, STEEL)
        painter.setPen(pen(INK, 2))
        painter.setBrush(TEAL)
        painter.drawEllipse(ball, 8, 8)
        shape(painter, box(QRectF(field.left() - 12, field.center().y() - 9, 10, 18), 3), STEEL)

        painter.setPen(pen(INK, 4.5))
        painter.setBrush(tint(QColor("#0e1317"), .96 if field is place.area else .78))
        painter.drawRoundedRect(field, 7, 7)
        won = ramp(t, STOP, STOP + .12)
        painter.setPen(pen(TEAL if won else AMBER if t > DROP else PAPER, 2.4))
        painter.drawRoundedRect(field, 7, 7)
        self.digits(painter, t, place, field)

    def digits(self, painter, t, place, field):
        old, new = place.sight.change
        size = field.height() * .54
        count = max(len(old), len(new))
        step = min(size * .8, field.width() * .9 / max(1, count))
        size = min(size, step * 1.7)  # the words of a long value stay apart
        painter.save()
        clip(painter, field.adjusted(2, 3, -2, -3))
        for index in range(count):
            # Every next digit stops a little later, the first one of a long value still runs a while.
            stop = STOP - min(.16, .6 / count) * (count - 1 - index if not place.mirrored else index)
            position = index if not place.mirrored else count - 1 - index
            x = field.center().x() + (index - (count - 1) / 2) * step
            before = old.rjust(count)[position]
            after = new.rjust(count)[position]
            if t < DROP:
                rows = ((before, 0.),)
            else:
                go = min(1., (t - DROP) / (stop - DROP))
                run = 11 * (1 - (1 - go) ** 2)
                number = int(run)
                sign = lambda row: before if row <= 0 else after if row >= 11 else str(int(10 * scatter(row, index)))  # noqa: E731
                slip = run - number - .16 * wobble(t, stop, 26, 9)
                rows = ((sign(number), slip), (sign(number + 1), slip - 1)) if go < 1 else ((after, slip),)
            for sign_, shift in rows:
                place.text(painter, QPointF(x, field.center().y() + shift * field.height()), sign_, size,
                           TEAL if t > STOP else PAPER)
        painter.restore()

    def front(self, painter, t, place):
        field = self.field(place)
        for corner in (field.topLeft(), field.topRight(), field.bottomRight(), field.bottomLeft()):
            spark(painter, corner, t - STOP, 5, 26, AMBER, .35)
