"""Stops in the primary pane. The pointer never chooses a destination."""

from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, QVariantAnimation
from shiboken6 import isValid

DOCK_SCALE = .27
WORK_SCALE = .88


def agent_gaze(actor, anchors):
    """The preview is a separate window. Look towards it without travelling to it."""
    priority = {"caption": 1, "mark": 2, "region": 3}
    for anchor in sorted(anchors, key=lambda a: priority[a.kind], reverse=True):
        widget = anchor.widget
        if not isValid(widget) or not widget.isVisible():
            continue
        rect = anchor.rect.intersected(widget.rect())
        if not rect.isEmpty():
            position = actor.viewport().mapFromGlobal(widget.mapToGlobal(rect.center()))
            return ((anchor.agent_key, anchor.operation_id, anchor.kind, anchor.region_id),
                    actor.mapToScene(position))
    return None


def work_position(actor, visible, area, overlays, *, previous=None):
    """Stand beside a contour, with room for both hands and the hovering feet."""
    safe = visible.adjusted(51., 56., -51., -52.)
    if safe.isEmpty() or (not area.isEmpty() and not visible.contains(area)):
        return None
    blocked = [area.adjusted(-52., -56., 52., 56.)]
    for widget in overlays:
        if widget is not None and isValid(widget) and widget.isVisible():
            pos = actor.viewport().mapFromGlobal(widget.mapToGlobal(QPoint()))
            blocked.append(QRectF(pos.x(), pos.y(), widget.width(), widget.height())
                           .adjusted(-51., -56., 51., 56.))

    def available(point):
        return safe.contains(point) and not any(rect.contains(point) for rect in blocked)

    if previous is not None and available(previous):
        return previous
    center = area.center()
    x = min(safe.right(), max(safe.left(), center.x()))
    y = min(safe.bottom(), max(safe.top(), center.y()))
    stops = (QPointF(area.left() - 85., y), QPointF(area.right() + 85., y),
             QPointF(x, area.top() - 78.), QPointF(x, area.bottom() + 78.),
             QPointF(x, safe.top()), QPointF(x, safe.bottom()),
             QPointF(safe.left(), y), QPointF(safe.right(), y))
    origin = actor.robot.pos()

    def cost(point):
        return (point - center).manhattanLength() + .55 * (point - origin).manhattanLength()

    # A navigator and the minimap can block both side stops while a
    # nearby corner is still usable. Prefer a position beside the work.
    for candidates in (stops, (safe.topLeft(), safe.topRight(), safe.bottomLeft(), safe.bottomRight())):
        point = min(filter(available, candidates), key=cost, default=None)
        if point is not None:
            return point
    return None


class CompanionFlight(QVariantAnimation):
    """A continuous route in one overlay, including departure and landing on the small button."""

    def __init__(self, actor):
        super().__init__(actor)
        self.actor = actor
        self.setStartValue(0.)
        self.setEndValue(1.)
        self.setEasingCurve(QEasingCurve.Type.InOutSine)
        self.valueChanged.connect(self._step)
        actor.timer.timeout.connect(self._frame)
        self.stateChanged.connect(self._state_changed)
        self.target = actor.robot.pos()
        self.scale = DOCK_SCALE

    @property
    def moving(self):
        return self.state() == self.State.Running

    def go(self, point, scale, *, speed=145.):
        # A change in the width of the scale label can shift the dock a few pixels.
        if self.moving and self.scale == scale and (self.target - point).manhattanLength() < 5:
            return
        self.stop()
        self.start_pos = self.actor.robot.pos()
        self.start_scale = self.actor.character_scale / self.actor.SIZE_FACTOR
        self.target, self.scale = point, scale
        delta = point - self.start_pos
        distance = math.hypot(delta.x(), delta.y())
        if distance < 1 and abs(scale - self.start_scale) < .001:
            return
        self.setCurrentTime(0)
        # The sine curve peaks at pi/2 times average speed. No distance cut-off or teleport.
        self.setDuration(round(1000 * max(1.4, distance / speed)))
        self.start()

    def _state_changed(self, state, _previous):
        if state == self.State.Stopped:
            self.actor.end_glide()

    def _step(self, t):
        # The animation is only the clock of a live flight. Two sources of frames
        # would repaint the overlay twice as often as the figure itself moves.
        if t >= 1. or not (self.moving and self.actor.timer.isActive()):
            self._show(t)

    def _frame(self):
        if self.moving:
            self._show(self.currentValue())

    def _show(self, t):
        self.actor.glide(self.start_pos, self.target, t, self.duration() / 1000.,
                         base_scale=self.start_scale + (self.scale - self.start_scale) * t)
