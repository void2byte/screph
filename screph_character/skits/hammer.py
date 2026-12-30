"""The frame of the markup hangs crooked, so it gets a nail."""
from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF

from .skit import INK, STEEL, TEAL, WOOD, Pose, Skit, box, frame_lines, path, ramp, rod, shape, spark, wobble

HITS = (1.9, 2.5, 3.1)
SLIP = 4.  # the nail holds, the other side of the frame does not
FIX = 5.3
HANDLE = 46.


class Hammer(Skit):
    name = "hammer"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Прибить рамку гвоздём")
    seconds = 7.6

    def nail(self, place):
        return QPointF(place.near + 14, place.area.top())

    def work(self, t):
        return ramp(t, .5, 1.3) * (1 - ramp(t, 3.4, 3.9))

    def swing(self, t):
        """Degrees of the handle: 0 lies on the nail, -75 is raised."""
        for hit in reversed(HITS):
            if t > hit - .42:
                return path(t, (hit - .42, -30.), (hit - .13, -78.), (hit, 0.), (hit + .15, -30.))
        return -30.

    def head_of_nail(self, t, place):
        depth = sum(ramp(t, hit - .02, hit + .03) for hit in HITS) / len(HITS)
        return self.nail(place) + QPointF(0, -17 + 14 * depth)

    def pose(self, t, place):
        nail, work, swing = self.head_of_nail(t, place), self.work(t), self.swing(t)
        pose = Pose(emotion="focused", grip=True, watch=nail)
        # After the last blow he steps back towards the viewer and admires the work from there.
        away = ramp(t, 3.25, 3.5) * (1 - ramp(t, SLIP + .05, SLIP + .2))
        pose.turn = path(t, (0, 0.), (.4, .55), (3.2, .55), (3.5, 1.7), (SLIP + .05, 1.7), (SLIP + .25, .5), (6.4, .6), (6.6, 0.))
        pose.size = 1 + .16 * away
        # The jetpack lifts the figure until its shoulder is level with the nail.
        pose.y = min(0., nail.y() + 14) * work
        pose.thrust = min(.6, -pose.y / 60)
        rest = QPointF(56, 34)
        pose.reach("r", rest + (nail + QPointF(-HANDLE, 5) - rest) * work)
        pose.palms["r"] = 60 + (swing - 60) * work
        pose.angles.update(la=150, lf=-70)
        pose.hands["l"] = "open"
        pose.lean = 4 * work - swing / 14 * work
        pose.y += sum(4 * abs(wobble(t, hit, 22, 9)) for hit in HITS)
        if t > 3.5:
            pose.emotion, pose.watch = "happy", place.area.center()
            pose.angles.update(la=128, lf=-95)
            pose.hands["l"] = "fist"
        if t > SLIP + .12:
            pose.emotion, pose.watch = "surprised", place.area.bottomRight()
            pose.angles.update(la=200, lf=-50)
            pose.hands["l"] = "open"
        if t > SLIP + .9:
            # A hand under the edge, one careful look from the side.
            lift = ramp(t, SLIP + .9, FIX) * (1 - ramp(t, 6.2, 6.6))
            pose.emotion = "focused" if t < 6. else "happy"
            pose.watch = place.area.center()
            pose.angles.update(la=128, lf=-95)
            pose.reach("r", rest + (QPointF(place.near + 6, 62) - rest) * lift, "open")
            pose.x, pose.lean = 12 * lift, 5 * lift
            pose.tilt = -10 * ramp(t, 5.3, 5.7) * (1 - ramp(t, 6., 6.4))
        if t > 6.5:
            pose.angles.update(la=190, lf=-10)
            pose.hands["l"] = "thumbs_up"
        return pose

    def tilt(self, t):
        crooked = -6 * (1 - ramp(t, 3.4, 3.7)) + sum(1.8 * wobble(t, hit) for hit in HITS)
        fallen = path(t, (SLIP, 0.), (SLIP + .3, 15.), (FIX, 15.), (6., 0.)) if t > SLIP else 0.
        return crooked + fallen + (5 * wobble(t, SLIP + .3, 14, 4) if t < FIX else 0.)

    def behind(self, painter, t, place):
        nail = self.nail(place)
        painter.translate(nail)
        painter.rotate(self.tilt(t))
        painter.translate(-nail)
        frame_lines(painter, place.area, TEAL, ramp(t, 0, .4) * (1 - ramp(t, 7.1, 7.5)))

    def front(self, painter, t, place):
        fade = ramp(t, .9, 1.2) * (1 - ramp(t, 7.1, 7.5))
        head = self.head_of_nail(t, place)
        painter.setOpacity(fade)
        rod(painter, head, self.nail(place) + QPointF(0, 2), 2.6, STEEL)
        rod(painter, head + QPointF(-5, 0), head + QPointF(5, 0), 2.6, STEEL)
        painter.setOpacity(1)
        for hit in HITS:
            spark(painter, self.nail(place), t - hit)
        painter.save()
        painter.setOpacity(ramp(t, .1, .4) * (1 - ramp(t, 4.3, 4.6)))
        painter.translate(place.hands["r"])
        painter.rotate(60 + (self.swing(t) - 60) * self.work(t))
        rod(painter, QPointF(-14, 0), QPointF(HANDLE, 0), 6, WOOD)
        shape(painter, box(QRectF(HANDLE - 8, -16, 17, 28), 3), STEEL)
        shape(painter, box(QRectF(HANDLE - 11, 9, 23, 6), 2), INK)
        painter.restore()
