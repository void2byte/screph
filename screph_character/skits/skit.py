"""A skit is a finite comic performance beside an object of the picture, a pure function of time.

Coordinates are rig units measured from the place where the figure stands: x grows towards the
object, y grows down. The feet are at 100, the middle of the face at -78. A figure standing on the
other side of the object plays the same skit mirrored, so a skit never asks for its side.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath, QPen, QTransform

from ..presentation.recovery import NEUTRAL_ANGLES
from ..scripted_motion import smooth
from .sight import Sight

FLOOR = 100.
FACE = QPointF(0., -78.)
INK = QColor("#242a2f")
STEEL = QColor("#aeb3b7")
WOOD = QColor("#b98a55")
TEAL = QColor("#00c8b0")
RED = QColor("#f6394e")
AMBER = QColor("#ffc27a")
PAPER = QColor("#fbfbf7")


# Time -------------------------------------------------------------------------------------------

def ramp(t, start, end):
    """0 before start, 1 after end, eased between."""
    return smooth((t - start) / (end - start))


def between(t, start, end, edge=.2):
    """1 inside the interval with soft edges, 0 outside."""
    return ramp(t, start, start + edge) * (1 - ramp(t, end - edge, end))


def bump(t, start, end):
    """0, up to 1 in the middle of the interval, and back to 0."""
    return math.sin(math.pi * (t - start) / (end - start)) ** 2 if start < t < end else 0.


def path(t, *keys):
    """Ease through (time, value) keys. A value is a number or a point."""
    for (at, first), (until, second) in zip(keys, keys[1:]):
        if t < until:
            return first + (second - first) * smooth((t - at) / (until - at))
    return keys[-1][1]


def wobble(t, start, frequency=18., decay=5.):
    """A blow at start that dies away, 0 before it."""
    age = t - start
    return math.exp(-decay * age) * math.sin(frequency * age) if age > 0 else 0.


def scatter(index, salt=0):
    """A repeatable random number from 0 to 1. Frames must not depend on earlier frames."""
    return math.sin(index * 127.1 + salt * 311.7 + 1.3) * 43758.5453 % 1.


# The figure and its place -------------------------------------------------------------------------

@dataclass
class Pose:
    angles: dict = field(default_factory=lambda: dict(NEUTRAL_ANGLES))
    hands: dict = field(default_factory=lambda: {"l": "relaxed", "r": "relaxed"})
    palms: dict = field(default_factory=dict)
    x: float = 0.  # the way from the place of the figure
    y: float = 0.
    lean: float = 0.
    squash: float = 1.
    spin: float = 0.  # a somersault around the middle of the body, in degrees
    size: float = 1.  # smaller is deeper in the picture; the feet stay where x and y put them
    turn: float = 0.  # quarter turns: 0 faces the viewer, 1 is a profile towards the object, 2 the back
    yaw: float = 0.  # the head, added to the gaze
    tilt: float = 0.
    pitch: float = 0.
    thrust: float = 0.
    emotion: str = "friendly"
    watch: QPointF | None = None  # the point the eyes follow
    mouth: float | None = None  # how wide it is open, None leaves it to the emotion
    grip: bool = False  # the hands are drawn over the held object
    shown: QPainterPath | None = None  # the figure is visible only inside, None shows all of it
    reaches: dict = field(default_factory=dict)

    def reach(self, side, point, hand="fist"):
        """Bring the wrist (for "point" the finger tip) to a point, whatever the body does."""
        self.reaches[side] = QPointF(point)
        self.hands[side] = hand

    def middle(self, point):
        """Put the middle of the body to a point, for flights and somersaults of any size."""
        self.x, self.y = point.x(), point.y() - FLOOR * (1 - self.size)

    def step(self, phase, stride=1.):
        """Legs of a walk. The phase grows by two pi in one full cycle."""
        s = math.sin(phase) * stride
        self.angles.update(ll=96 + 24 * s, lk=-8 - 14 * max(0., s), rl=84 - 24 * s, rk=8 + 14 * max(0., -s))


class Place:
    """What a skit knows about the world in this frame."""

    def __init__(self, area, mirrored=False, sight=None, room=None):
        self.area = area
        self.mirrored = mirrored
        self.sight = sight or Sight()
        self.room = room or area.adjusted(-400, -300, 400, 300)  # the visible part of the scene
        self.head = QTransform()  # from the head of the rig, for what is worn on it
        self.hands = {"l": QPointF(-60., 40.), "r": QPointF(60., 40.)}  # wrists of the posed figure

    @property
    def near(self):
        """The edge of the object beside the figure."""
        return self.area.left()

    def spot(self, share):
        """A finding of the sight in the coordinates of the skit."""
        x = 1 - share.x() if self.mirrored else share.x()
        return QPointF(self.area.x() + x * self.area.width(), self.area.y() + share.y() * self.area.height())

    def patch(self, part):
        return QRectF(self.spot(part.topLeft()), self.spot(part.bottomRight())).normalized()

    def picture(self, painter, rect, pixmap):
        """A cut-out is not mirrored together with the skit."""
        painter.save()
        painter.translate(rect.center())
        if self.mirrored:
            painter.scale(-1, 1)
        painter.drawPixmap(QRectF(-rect.width() / 2, -rect.height() / 2, rect.width(), rect.height()), pixmap, QRectF(pixmap.rect()))
        painter.restore()

    def text(self, painter, center, words, size=16., color=INK, bold=True, angle=0.):
        """Letters stay readable in a mirrored skit."""
        font = QFont("Segoe UI")
        font.setPixelSize(max(1, round(size)))
        font.setBold(bold)
        width = QFontMetricsF(font).horizontalAdvance(words) + size
        painter.save()
        painter.translate(center)
        if self.mirrored:
            painter.scale(-1, 1)
            angle = -angle
        painter.rotate(angle)
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QRectF(-width / 2, -size, width, 2 * size), Qt.AlignmentFlag.AlignCenter, words)
        painter.restore()
        return width


class Skit:
    """Describe one performance. Every method depends only on its arguments."""

    name = ""
    label = ""
    seconds = 6.
    likes = ""  # the kind of the sight this skit is made for

    def arrival(self, place):
        """Where the figure stays after the skit, None brings it back."""
        return None

    def pose(self, t, place) -> Pose:
        return Pose()

    def behind(self, painter, t, place):
        """Draw what the figure covers."""

    def front(self, painter, t, place):
        """Draw what covers the figure. place.hands holds the wrists of this frame."""


class SeeingSkit(Skit):
    """Begins with the work itself: a frame, the edges the Canny detector finds in it, then the joke."""

    OPENED = 1.

    def opening(self, t, place):
        corner = path(t, (.08, place.area.topLeft()), (.45, place.area.bottomRight()))
        pose = Pose(emotion="focused", watch=corner, turn=.5 * ramp(t, 0, .25))
        pose.reach("r", QPointF(62, 34) + (corner - QPointF(62, 34)) * ramp(t, 0, .12), "point")
        pose.lean = 4 * bump(t, .1, .9)
        return pose

    def paper(self, painter, t, place, opacity=1., shift=None, color=PAPER, shade=.62):
        """The dark sheet with the edges. ``shift(x, y)`` lifts every point of a line."""
        if opacity <= 0:
            return
        area = place.area
        drawn = path(t, (.08, QPointF(0, 0)), (.45, QPointF(area.width(), area.height())))
        rect = QRectF(area.topLeft(), QPointF(area.x() + drawn.x(), area.y() + drawn.y()))
        painter.save()
        painter.setOpacity(painter.opacity() * opacity)
        painter.fillRect(rect, QColor(14, 19, 23, round(255 * shade * ramp(t, .35, .6))))
        frame_lines(painter, rect)
        scan = ramp(t, .45, .95)
        if scan > 0:
            painter.save()
            if scan < 1:
                clip(painter, QRectF(area.x(), area.y() - 60, area.width() * scan, area.height() + 120))
            # Round joints of a thousand points cost more than all the rest of the figure.
            painter.setPen(QPen(color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.BevelJoin))
            width = -area.width() if place.mirrored else area.width()
            shares = QTransform(width, 0, 0, area.height(), area.right() if place.mirrored else area.left(), area.top())
            for line in place.sight.edges:
                points = shares.map(line)
                if shift:
                    points = _waved(points.toList(), shift)
                painter.drawPolyline(points)
            painter.restore()
            if scan < 1:
                x = area.x() + area.width() * scan
                painter.setPen(pen(tint(TEAL, .3), 9))
                painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
                painter.setPen(pen(TEAL, 2))
                painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
        painter.restore()


def _waved(points, shift, step=13.):
    """A long straight part needs points of its own to become a wave."""
    result = []
    for a, b in zip(points, points[1:]):
        x, y, count = a.x(), a.y(), int(abs(b.x() - a.x()) / step) + 1
        dx, dy = (b.x() - x) / count, (b.y() - y) / count
        for index in range(count):
            result.append(QPointF(x + dx * index, y + dy * index + shift(x + dx * index, y + dy * index)))
    result.append(QPointF(points[-1].x(), points[-1].y() + shift(points[-1].x(), points[-1].y())))
    return result


# Drawing ------------------------------------------------------------------------------------------

def tint(color, alpha):
    result = QColor(color)
    result.setAlphaF(max(0., min(1., alpha)))
    return result


def pen(color, width, style=Qt.PenStyle.SolidLine):
    return QPen(color, width, style, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def rod(painter, start, end, width, color):
    """A stick with the dark outline of the figure's own limbs."""
    painter.setPen(pen(INK, width + 2))
    painter.drawLine(start, end)
    painter.setPen(pen(color, width))
    painter.drawLine(start, end)


def shape(painter, outline, color, width=1.4):
    painter.setPen(pen(INK, width))
    painter.setBrush(color)
    painter.drawPath(outline)
    painter.setBrush(Qt.BrushStyle.NoBrush)


def clip(painter, rect, outline=None):
    """Clip through this function only: QPicture loses its bounds under a plain clip in moved coordinates."""
    painter.fillRect(rect, QColor(0, 0, 0, 0))  # an invisible stroke that keeps the bounds
    painter.setClipRect(rect) if outline is None else painter.setClipPath(outline)


def box(rect, radius=4.):
    result = QPainterPath()
    result.addRoundedRect(rect, radius, radius)
    return result


def frame_lines(painter, rect, color=TEAL, opacity=1., handles=True):
    """A frame of the markup, as the program draws it over a picture."""
    painter.setBrush(tint(color, .12 * opacity))
    painter.setPen(pen(QColor(0, 0, 0, round(110 * opacity)), 5))
    painter.drawRect(rect)
    painter.setPen(pen(tint(color, opacity), 2.6))
    painter.drawRect(rect)
    painter.setBrush(tint(PAPER, opacity))
    if handles:
        for corner in (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()):
            painter.drawRect(QRectF(corner.x() - 4, corner.y() - 4, 8, 8))
    painter.setBrush(Qt.BrushStyle.NoBrush)


def tag(painter, place, center, words, color=TEAL, size=15., opacity=1.):
    """A small plate with a class name or a score."""
    font = QFont("Segoe UI")
    font.setPixelSize(round(size))
    font.setBold(True)
    width = QFontMetricsF(font).horizontalAdvance(words) + size
    painter.save()
    painter.setOpacity(painter.opacity() * opacity)
    shape(painter, box(QRectF(center.x() - width / 2, center.y() - size * .8, width, size * 1.6), 5), color, 1.2)
    place.text(painter, center, words, size, QColor("white") if color.lightnessF() < .55 else INK)
    painter.restore()


def spark(painter, center, age, count=7, reach=26., color=AMBER, seconds=.35):
    """Short rays that leave a blow."""
    if not 0 <= age < seconds:
        return
    done = age / seconds
    painter.setPen(pen(tint(color, 1 - done), 3))
    for index in range(count):
        angle = math.tau * (index + scatter(index)) / count
        ray = QPointF(math.cos(angle), math.sin(angle))
        painter.drawLine(center + ray * reach * (.35 + .5 * done), center + ray * reach * (.5 + .9 * done))
