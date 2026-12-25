"""Typed zoom preferences for the Selector magnifier."""

from __future__ import annotations

import math
from dataclasses import dataclass

from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM

MAGNIFIER_ENABLED_DEFAULT = True
MAGNIFIER_RELATIVE_ZOOM_MINIMUM = 1.0
MAGNIFIER_RELATIVE_ZOOM_MAXIMUM = 10.0
MAGNIFIER_RELATIVE_ZOOM_DEFAULT = 4.0

MAGNIFIER_STATIC_ZOOM_MINIMUM = 1.0
MAGNIFIER_STATIC_ZOOM_MAXIMUM = CANVAS_ZOOM.maximum
MAGNIFIER_STATIC_ZOOM_ENABLED_DEFAULT = False
MAGNIFIER_STATIC_ZOOM_DEFAULT = 8.0

# Below 1x, per-pixel painting becomes expensive and ceases to magnify.
MAGNIFIER_DYNAMIC_ZOOM_MINIMUM = 1.0


def _finite_zoom(
    value: object,
    *,
    name: str,
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric")
    try:
        resolved = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be numeric") from None
    if not math.isfinite(resolved):
        raise ValueError(f"{name} must be finite")
    if not minimum <= resolved <= maximum:
        raise ValueError(f"{name} must be in the range {minimum}..{maximum}")
    return resolved


@dataclass(frozen=True, slots=True)
class MagnifierZoomSettings:
    """User-controlled dynamic zoom response and explicit static override."""

    relative_zoom: float = MAGNIFIER_RELATIVE_ZOOM_DEFAULT
    static_zoom_enabled: bool = MAGNIFIER_STATIC_ZOOM_ENABLED_DEFAULT
    static_zoom_factor: float = MAGNIFIER_STATIC_ZOOM_DEFAULT

    def __post_init__(self) -> None:
        if not isinstance(self.static_zoom_enabled, bool):
            raise ValueError("static_zoom_enabled must be bool")
        object.__setattr__(
            self,
            "relative_zoom",
            _finite_zoom(
                self.relative_zoom,
                name="relative_zoom",
                minimum=MAGNIFIER_RELATIVE_ZOOM_MINIMUM,
                maximum=MAGNIFIER_RELATIVE_ZOOM_MAXIMUM,
            ),
        )
        object.__setattr__(
            self,
            "static_zoom_factor",
            _finite_zoom(
                self.static_zoom_factor,
                name="static_zoom_factor",
                minimum=MAGNIFIER_STATIC_ZOOM_MINIMUM,
                maximum=MAGNIFIER_STATIC_ZOOM_MAXIMUM,
            ),
        )

    def effective_zoom(self, canvas_scale: float, *, mode_weight: float) -> float:
        """Resolve one pixel scale for the current canvas and magnifier mode.

        Dynamic zoom preserves the configured magnification relative to the
        canvas, including at its maximum zoom. The static override is an
        absolute source-pixel scale and remains independent of the canvas.
        """

        if self.static_zoom_enabled:
            return self.static_zoom_factor
        canvas = CANVAS_ZOOM.clamp(canvas_scale)
        relative = max(1.0, self.relative_zoom * float(mode_weight))
        return max(MAGNIFIER_DYNAMIC_ZOOM_MINIMUM, canvas * relative)
