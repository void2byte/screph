"""Canonical numeric policy for Selector canvas zoom."""

from __future__ import annotations

import math
from dataclasses import dataclass

# QWheelEvent.angleDelta() of one notch of an ordinary mouse wheel.
WHEEL_NOTCH = 120.0
# Floating-point noise in a scaled length, far below a screen pixel.
_PIXEL_EPSILON = 1e-6


def covering_pixels(length: float) -> int:
    """Whole screen pixels that cover a scaled length.

    ``800 * (498 / 800)`` is ``498.00000000000006``: a plain ceiling would give
    a fitted image one pixel more than the viewport, and a scroll bar.
    """
    return math.ceil(float(length) - _PIXEL_EPSILON)


def covered_start(position: float) -> int:
    """The first whole screen pixel of a scaled position, without the same noise."""
    return math.floor(float(position) + _PIXEL_EPSILON)


@dataclass(frozen=True, slots=True)
class CanvasZoomPolicy:
    minimum: float = 0.05
    maximum: float = 64.0
    default: float = 1.0
    step_factor: float = 1.2      # buttons and keys
    # The wheel works like web maps: one notch is one zoom level (x2), eased
    # over a short animation; touchpads zoom proportionally to their deltas.
    wheel_factor: float = 2.0
    wheel_ms: int = 220

    def clamp(self, scale: float) -> float:
        try:
            value = float(scale)
        except (TypeError, ValueError):
            raise ValueError(
                f"Canvas scale must be finite and positive: {scale!r}"
            ) from None
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(f"Canvas scale must be finite and positive: {scale!r}")
        return max(self.minimum, min(self.maximum, value))

    def step(self, scale: float, direction: int) -> float:
        current = self.clamp(scale)
        if direction == 0:
            return current
        factor = self.step_factor if direction > 0 else 1.0 / self.step_factor
        return self.clamp(current * factor)

    def wheel_scale(self, scale: float, angle_delta: float) -> float:
        """Scale after a wheel turn of ``angle_delta`` eighths of a degree.

        One notch of an ordinary wheel (120) is one zoom level, as on web maps.
        Fine-resolution wheels and touchpads send smaller deltas and zoom
        proportionally, so a notch's worth of small events adds up to the same
        level instead of a full level per event.
        """
        current = self.clamp(scale)
        try:
            notches = float(angle_delta) / WHEEL_NOTCH
        except (TypeError, ValueError):
            raise ValueError(f"Wheel delta must be numeric: {angle_delta!r}") from None
        if not math.isfinite(notches) or notches == 0.0:
            return current
        return self.clamp(current * self.wheel_factor ** notches)

    def fit_scale(
        self,
        *,
        content_width: float,
        content_height: float,
        viewport_width: float,
        viewport_height: float,
    ) -> float:
        try:
            dimensions = tuple(
                float(value)
                for value in (
                    content_width,
                    content_height,
                    viewport_width,
                    viewport_height,
                )
            )
        except (TypeError, ValueError):
            raise ValueError(
                "Zoom fit dimensions must be finite and positive"
            ) from None
        if not all(math.isfinite(value) and value > 0.0 for value in dimensions):
            raise ValueError("Zoom fit dimensions must be finite and positive")
        content_w, content_h, viewport_w, viewport_h = dimensions
        return self.clamp(min(viewport_w / content_w, viewport_h / content_h))


CANVAS_ZOOM = CanvasZoomPolicy()
