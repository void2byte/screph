"""Short, pose-synchronous light effects for work visible beside the character."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
import math
from typing import ClassVar

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath, QPainterPathStroker, QPolygonF, QRegion


@dataclass(frozen=True, slots=True)
class AgentEffectTarget:
    """Scene coordinates. Resolve afresh on zoom, scroll and source changes."""

    TRACE_LIMIT: ClassVar[int] = 6
    kind: str
    area: QRectF
    paths: tuple[QPainterPath, ...] = ()
    proposed: bool = False
    board: QRectF | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class AgentEffectFrame:
    kind: str
    eyes: tuple[QPointF, QPointF]
    target: QRectF
    tip: QPointF
    trace: QPainterPath
    progress: float
    elapsed: float
    proposed: bool
    opacity: float = 1.0
    board: QRectF | None = None
    label: str = ""

    def damage(self, transform):
        """Track the light itself, including its halo, even on a long diagonal."""
        path = QPainterPath(self.trace)
        region = QRegion()
        if self.board is not None:
            region |= QRegion(transform.mapRect(self.board.adjusted(-14, -14, 14, 14)).toAlignedRect())
        if self.kind == "pulse":
            # The expanding brackets have square corners outside the rounded stroke of a path.
            return region | QRegion(transform.mapRect(self.target.adjusted(-14, -14, 14, 14)).toAlignedRect())
        if self.kind == "laser":
            for eye in self.eyes:
                path.moveTo(eye)
                path.lineTo(self.tip)
        else:
            corners = [self.target.topLeft(), self.target.topRight(), self.target.bottomRight(),
                       self.target.bottomLeft()]
            path.addRect(self.target)
            region |= QRegion(transform.mapRect(self.target).toAlignedRect())
            for eye in self.eyes:
                for a, b in zip(corners, corners[1:] + corners[:1]):
                    region |= QRegion(transform.map(QPolygonF((eye, a, b))).toPolygon())
                    path.moveTo(eye)
                    path.lineTo(a)
        halo = QPainterPathStroker()
        halo.setWidth(32)
        for polygon in transform.map(halo.createStroke(path)).toFillPolygons():
            region |= QRegion(polygon.toPolygon(), Qt.FillRule.WindingFill)
        return region


def _ease(value):
    t = max(0., min(1., value))
    return t * t * (3 - 2 * t)


def preview_board(position, bounds, avoid):
    """Reserve a little projection beside the actor, entirely inside its own viewport."""
    for sign in ((1, -1) if position.x() < bounds.center().x() else (-1, 1)):
        room = (bounds.right() - position.x()) if sign == 1 else (position.x() - bounds.left())
        width = min(164., room - 74.)
        if width < 104.:
            continue
        left = position.x() + 64. if sign == 1 else position.x() - 64. - width
        for dy in (-82., -10., -136.):
            board = QRectF(left, position.y() + dy, width, 120.)
            board.moveTop(max(bounds.top() + 10., min(board.top(), bounds.bottom() - 130.)))
            if bounds.contains(board) and not any(board.intersects(item) for item in avoid):
                return board
    return None


def _trace(outline, fraction):
    """Measure distance along the flattened contour, including a partial final edge."""
    points = outline.toSubpathPolygons()[0]
    trace = QPainterPath(points[0])
    distance = outline.length() * fraction
    for start, end in pairwise(points):
        edge = end - start
        length = math.hypot(edge.x(), edge.y())
        if length > distance and fraction < 1:
            trace.lineTo(start + edge * (distance / length))
            break
        trace.lineTo(end)
        distance -= length
    return trace


class AgentEffects:
    """One finite display per action. A repeated position update never restarts it."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.identity = None
        self._resolve = None
        self._elapsed = 0.
        self._target = None
        self.aim = None
        self.frame = None

    @property
    def busy(self):
        return self._resolve is not None

    def play(self, identity, resolve):
        if identity != self.identity:
            self.clear()
            self.identity = identity
            self._resolve = resolve

    def advance(self, seconds, *, visible=True):
        self.frame = self.aim = self._target = None
        if self._resolve is None or not visible:
            return
        self._elapsed += max(seconds, 0.)
        target = self._resolve()
        if target is None or target.area.isEmpty():
            self._resolve = None
            return
        elapsed = self._elapsed
        trace = QPainterPath()
        area = target.area
        if target.kind == "laser":
            if not target.paths:
                return
            # Keep large batches brief. The ordinary review window shows the whole set.
            count = min(target.TRACE_LIMIT, len(target.paths))
            step = min(1.05, 4.2 / count)
            duration = count * step + .18
            index = min(int(elapsed / step), count - 1)
            outline = target.paths[index]
            if outline.isEmpty():
                return
            progress = _ease((elapsed - index * step - .06) / (step - .12))
            trace = _trace(outline, progress)
            tip = trace.currentPosition()
            area = outline.boundingRect()
        elif target.kind in ("scan", "analyze"):
            duration = 1.85 if target.kind == "scan" else 2.25
            progress = _ease((elapsed - .12) / (duration - .32))
            side = min(area.width(), area.height(), 68. if target.kind == "scan" else 112.)
            # Sweep a moving aperture inside the actual material. Never shade the full pane.
            center = area.center() + QPointF((progress - .5) * min(220., area.width() - side),
                                             math.sin(progress * math.tau) * min(24., (area.height() - side) / 2))
            area = QRectF(center.x() - side / 2, center.y() - side / 2, side, side)
            tip = center if target.kind == "scan" else QPointF(center.x(), area.top() + side * progress)
        elif target.kind == "pulse":
            duration = .85
            progress = min(1., elapsed / duration)
            tip = area.center()
            width, height = min(area.width(), 180.), min(area.height(), 160.)
            area = QRectF(tip.x() - width / 2, tip.y() - height / 2, width, height)
        else:
            return
        if elapsed >= duration:
            self._resolve = None
            return
        self.aim = tip
        opacity = _ease(elapsed / .15) * _ease((duration - elapsed) / .2)
        self._target = target, area, trace, progress, opacity

    def project(self, robot):
        """Resolve emitters after the pose and facial expression for this exact tick."""
        if self._target is None:
            self.frame = None
            return
        target, area, trace, progress, opacity = self._target
        if target.kind != "pulse":
            face = robot.expression
            opacity *= min(1., max(0., 2 * face.eye_open * (1 - face.blink))) * robot.power_frame.face_opacity
        self.frame = AgentEffectFrame(target.kind, robot.eye_positions(), area, self.aim, trace, progress,
                                      self._elapsed, target.proposed, opacity,
                                      target.board, target.label) if opacity > .001 else None

    def paint(self, painter):
        if self.frame is None:
            return
        from .agent_effect_paint import paint_agent_effect

        painter.save()
        try:
            painter.setOpacity(painter.opacity() * self.frame.opacity)
            paint_agent_effect(painter, self.frame)
        finally:
            painter.restore()
