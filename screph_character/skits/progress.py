"""The calculation is stuck at 99 %. There is a proven remedy."""
import math

from PySide6.QtCore import QT_TRANSLATE_NOOP, QPointF, QRectF, Qt
from PySide6.QtGui import QColor

from .skit import AMBER, INK, PAPER, RED, TEAL, Pose, Skit, box, clip, path, pen, ramp, scatter, shape, spark, tint, wobble

STUCK = 2.1
KNOCKS = (4., 4.28, 4.56)
KICK = 5.6
GREEN = QColor("#3fbf6b")


class Progress(Skit):
    name = "progress"
    label = QT_TRANSLATE_NOOP("CharacterSkit", "Подтолкнуть застрявший расчёт")
    seconds = 9.

    def bar(self, t, place):
        shake = sum(3 * wobble(t, knock, 40, 10) for knock in KNOCKS) + 12 * wobble(t, KICK, 26, 5)
        return QRectF(place.near + shake, 36 - 7 * abs(wobble(t, KICK, 18, 5)), min(210., max(130., place.area.width())), 32)

    def percent(self, t):
        if t > KICK:
            return 100
        value = path(t, (0., 0.), (.7, 34.), (1., 38.), (1.5, 87.), (STUCK, 99.))
        return 98 if any(0 < t - knock < .1 for knock in KNOCKS) else round(value)

    def pose(self, t, place):
        bar = self.bar(0., place)
        pose = Pose(emotion="friendly", watch=QPointF(bar.left() + bar.width() * self.percent(t) / 100, bar.center().y()))
        pose.turn = path(t, (0, 0.), (.4, .45), (STUCK, .45), (STUCK + .4, 0.), (3.6, 0.), (3.9, .7), (4.7, .7), (4.95, 1.),
                         (KICK + .15, 1.), (KICK + .4, .5), (7., .5), (7.3, 0.))
        if t < 3.7:
            # Hands on the hips, the foot counts the seconds.
            waiting = ramp(t, STUCK, STUCK + .4)
            pose.angles.update(la=112 + 40 * waiting, lf=-18 - 82 * waiting, ra=68 - 40 * waiting, rf=18 + 82 * waiting)
            pose.hands = {"l": "fist", "r": "fist"} if waiting > .5 else pose.hands
            tap = max(0., math.sin(t * 15)) * waiting
            pose.angles.update(rl=84 - 10 * tap, rk=6 + 16 * tap)
            pose.tilt = -7 * waiting
            if t > 2.7:
                pose.emotion, pose.watch = "sleepy", QPointF(0, -78)
        elif t < 4.9:
            near = ramp(t, 3.7, 3.95) * (1 - ramp(t, 4.7, 4.9))
            hit = sum(max(0., 1 - abs(t - knock) / .1) for knock in KNOCKS)
            pose.emotion = "curious"
            pose.x, pose.lean = 10 * near, 9 * near
            pose.reach("r", QPointF(58, 26) + (QPointF(bar.left() - 22 + 14 * hit, 34) - QPointF(58, 26)) * near)
        elif t < KICK + .12:
            back = path(t, (4.9, 0.), (KICK - .16, 1.), (KICK, -1.))
            pose.emotion = "focused"
            pose.x = path(t, (4.9, 0.), (KICK - .16, -26.), (KICK, 20.))
            pose.lean = (11 if back < 0 else 6) * back
            pose.angles.update(rl=84 + 45 * back if back > 0 else 84 + 74 * back, rk=6 + 45 * max(0., back),
                               la=112 + 60 * abs(back), ra=68 - 60 * abs(back))
            pose.hands = {"l": "open", "r": "open"}
        elif t < 7.2:
            # Metal against metal: hop on one leg, hold the other.
            hop = abs(math.sin(4 * math.pi * (t - KICK - .12) / (7.2 - KICK - .12)))
            pose.emotion = "surprised" if t < 6.1 else "sleepy"
            pose.x, pose.y = 20 - 34 * ramp(t, KICK, 6.6), -20 * hop
            pose.angles.update(rl=20, rk=105)
            pose.reach("r", QPointF(pose.x + 42, 58 + pose.y))
            pose.reach("l", QPointF(pose.x + 22, 60 + pose.y))
            pose.lean, pose.tilt = -6, 5 * math.sin(t * 17)
            pose.watch = QPointF(40, 60)
        else:
            home = 1 - ramp(t, 7.2, 7.5)
            pose.emotion, pose.x = "happy", -14 * home
            pose.reach("r", QPointF(62, -44), "thumbs_up")
            pose.palms["r"] = 0
        return pose

    def front(self, painter, t, place):
        fade = ramp(t, 0, .3) * (1 - ramp(t, 8.5, 8.9))
        bar, percent, done = self.bar(t, place), self.percent(t), t > KICK
        painter.setOpacity(fade)
        shape(painter, box(bar, 9), QColor("#2f373d"), 2)
        inside = bar.adjusted(4, 4, -4, -4)
        filled = QRectF(inside.left(), inside.top(), max(8., inside.width() * percent / 100), inside.height())
        painter.save()
        clip(painter, filled, box(filled, 6))
        color = GREEN if done else (RED if t > 3. and math.sin(t * 9) > .4 else TEAL)
        painter.fillRect(filled, color)
        painter.setPen(pen(tint(QColor("white"), .28), 7))
        shift = (t * 34 if t < STUCK or done else STUCK * 34) % 24
        for index in range(-1, int(inside.width() / 24) + 2):
            x = inside.left() + index * 24 + shift
            painter.drawLine(QPointF(x, inside.bottom() + 4), QPointF(x + 14, inside.top() - 4))
        painter.restore()
        place.text(painter, bar.center(), f"{percent} %", 17, PAPER)
        for knock in KNOCKS:
            spark(painter, QPointF(bar.left(), bar.center().y()), t - knock, 5, 16, PAPER, .18)
        spark(painter, QPointF(bar.left(), bar.center().y()), t - KICK, 11, 52)
        self.confetti(painter, t - KICK - .05, bar)

    def confetti(self, painter, age, bar):
        if not 0 < age < 2.6:
            return
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(46):
            start = QPointF(bar.left() + bar.width() * scatter(index), bar.top())
            speed = QPointF(150 * (scatter(index, 1) - .5), -150 - 170 * scatter(index, 2))
            point = start + speed * age + QPointF(9 * math.sin(age * 7 + index), 150 * age * age)
            painter.save()
            painter.setOpacity(painter.opacity() * (1 - ramp(age, 1.7, 2.5)))
            painter.translate(point)
            painter.rotate(360 * scatter(index, 3) + 400 * age * (scatter(index, 4) - .5))
            painter.scale(1, abs(math.cos(age * 8 + index)) + .15)
            painter.fillRect(QRectF(-4, -2.6, 8, 5.2), (TEAL, RED, AMBER, GREEN, PAPER)[index % 5])
            painter.restore()
        painter.setBrush(INK)
