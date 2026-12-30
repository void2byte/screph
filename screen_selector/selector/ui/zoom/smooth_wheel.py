"""Wheel zoom that feels like web maps: one notch is one zoom level, eased.

A notch of an ordinary mouse wheel doubles or halves the scale over a short
ease-out, with the point under the pointer kept still; further notches during
the animation extend the same target. Touchpads and fine-resolution wheels
send small deltas: those zoom proportionally and at once, so pinch and
two-finger scrolling stay direct. The scale itself is applied by the caller.
"""

from __future__ import annotations

from math import exp, log
from typing import Callable

from PySide6.QtCore import QObject, QPointF, QVariantAnimation, Signal

from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM, WHEEL_NOTCH


def is_notch(angle_delta: float, pixel_delta: float = 0.0) -> bool:
    """A whole notch of a detented wheel, as opposed to a touchpad stream."""
    return not pixel_delta and abs(angle_delta) >= WHEEL_NOTCH and abs(angle_delta) % WHEEL_NOTCH == 0


class SmoothWheelZoom(QObject):
    """Animate towards a target scale; ``apply(scale, anchor)`` moves the camera."""

    # One completed gesture, after the last viewport update. Interrupted turns and
    # programmatic flights must not transfer camera ownership.
    turn_finished = Signal(float, QPointF)

    def __init__(self, parent=None, *, duration_ms: int | None = None):
        super().__init__(parent)
        self._apply: Callable[[float, QPointF], None] | None = None
        self._anchor = QPointF()
        self._delta = 0.0
        self._from = self._to = 1.0
        self._slope = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(duration_ms or CANVAS_ZOOM.wheel_ms)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.valueChanged.connect(self._step)
        self._animation.finished.connect(self._finished)

    @property
    def running(self) -> bool:
        return self._animation.state() == QVariantAnimation.State.Running

    @property
    def target(self) -> float:
        return self._to

    @property
    def anchor(self) -> QPointF:
        return QPointF(self._anchor)

    @property
    def remaining_ms(self) -> int:
        return self._animation.duration() - self._animation.currentTime() if self.running else 0

    def stop(self):
        self._animation.stop()
        self._delta = 0.0
        self._apply = None

    def _finished(self):
        delta, self._delta = self._delta, 0.0
        self._apply = None
        if delta:
            self.turn_finished.emit(delta, self._anchor)

    def turn(self, current: float, angle_delta: float, anchor: QPointF,
             apply: Callable[[float, QPointF], None], *, pixel_delta: float = 0.0,
             clamp: Callable[[float], float] = CANVAS_ZOOM.clamp) -> float:
        """Start or extend a zoom; return the scale it will arrive at."""
        angle_delta = angle_delta or pixel_delta
        if not angle_delta:
            return current
        if not is_notch(angle_delta, pixel_delta):
            self.stop()
            scale = clamp(current * CANVAS_ZOOM.wheel_factor ** (angle_delta / WHEEL_NOTCH))
            apply(scale, QPointF(anchor))
            self.turn_finished.emit(angle_delta, anchor)
            return scale
        # Keep momentum on a run of notches. On reversal the user wants to move
        # back from the visible scale, without paying off the queued zoom first.
        extending = self.running and self._delta * angle_delta > 0
        base = self._to if extending else current
        target = clamp(base * CANVAS_ZOOM.wheel_factor ** (angle_delta / WHEEL_NOTCH))
        slope = 0.85
        if extending and target != current:
            t = self._animation.currentValue()
            velocity = (1 - t) * (6 * t + self._slope * (1 - 3 * t)) * log(self._to / self._from)
            slope = min(2.5, max(0.6, velocity / log(target / current)))
        self._slope = slope
        self._apply, self._anchor = apply, QPointF(anchor)
        self._from, self._to = current, target
        self._animation.stop()
        self._delta = angle_delta
        if abs(log(target) - log(current)) < 1e-9:
            self._finished()
            return target
        self._animation.start()
        return target

    def go(self, current: float, target: float, anchor: QPointF, apply: Callable[[float, QPointF], None]) -> float:
        """Ease to ``target`` with ``anchor`` still, e.g. to approach something on screen."""
        self.stop()
        self._slope = 0.0
        self._apply, self._anchor = apply, QPointF(anchor)
        self._from, self._to = current, target
        if abs(log(target) - log(current)) > 1e-9:
            self._animation.start()
        return target

    def _step(self, value):
        if self._apply is None:
            return
        # Cubic Hermite in log scale, ending at rest without a sudden first step.
        u = float(value)
        t = u * u * (3 - 2 * u) + self._slope * u * (1 - u) ** 2
        # Both endpoints are cache keys. In particular, restarting at t=0
        # must not turn 120 into 119.99999999999997 on the next reversal.
        if u == 0.0:
            scale = self._from
        elif u == 1.0:
            scale = self._to
        else:
            scale = exp(log(self._from) + (log(self._to) - log(self._from)) * t)
        self._apply(scale, QPointF(self._anchor))
