"""Deterministic sampling of SVG animation tracks (milliseconds)."""

from __future__ import annotations

from math import cos, exp, sin, sqrt


def clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def ease(value: float, curve: str = "in_out") -> float:
    """Sample a CSS/Motion cubic Bezier, including time-axis inversion."""
    value = clamp(value)
    if curve == "linear" or value in (0.0, 1.0):
        return value
    x1, y1, x2, y2 = {
        "in_out": (0.42, 0.0, 0.58, 1.0),
        "out": (0.0, 0.0, 0.58, 1.0),
        "in": (0.42, 0.0, 1.0, 1.0),
        "material": (0.4, 0.0, 0.2, 1.0),
    }[curve]

    def coordinate(t: float, a: float, b: float) -> float:
        return 3 * (1-t)**2 * t * a + 3 * (1-t) * t*t * b + t**3

    low, high = 0.0, 1.0
    for _ in range(16):
        middle = (low + high) / 2
        if coordinate(middle, x1, x2) < value:
            low = middle
        else:
            high = middle
    return coordinate((low + high) / 2, y1, y2)


def track(elapsed: float, values: tuple[float, ...], duration: float, *,
          delay: float = 0, times: tuple[float, ...] | None = None,
          curve: str = "in_out") -> float:
    """A finite keyframe track; hold the endpoint before and after playback."""
    t = clamp((elapsed-delay) / duration)
    stops = times or tuple(i / (len(values)-1) for i in range(len(values)))
    for index in range(1, len(stops)):
        if t <= stops[index]:
            fraction = ease((t-stops[index-1]) / (stops[index]-stops[index-1]), curve)
            return values[index-1] + (values[index]-values[index-1]) * fraction
    return values[-1]


def excursion(elapsed: float, outward: float = 250, hold: float = 140,
              inward: float = 200) -> float:
    """Play a hover pose, briefly hold it, then explicitly restore."""
    if elapsed <= outward:
        return ease(elapsed / outward, "out")
    return 1 - ease((elapsed-outward-hold) / inward)


def spring(elapsed: float, stiffness: float, damping: float, mass: float) -> float:
    """Unit-step response of an underdamped spring without a frame-rate loop."""
    t = max(0.0, elapsed) / 1000
    omega = sqrt(stiffness / mass)
    zeta = damping / (2 * sqrt(stiffness * mass))
    if not 0 <= zeta < 1:
        raise ValueError("Icon tracks require an underdamped spring")
    damped = omega * sqrt(1-zeta*zeta)
    return 1 - exp(-zeta*omega*t) * (
        cos(damped*t) + zeta*omega/damped * sin(damped*t)
    )
