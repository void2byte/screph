"""Where pasted frames land: at the pointer, and never exactly over a frame.

Bounds are ``(left, top, right, bottom)`` in image pixels. The rule follows
common editors (Inkscape, Excalidraw, tldraw): Paste puts the centre of the
copied set under the pointer. A copy that would coincide with an existing
frame (its original or an earlier paste) steps by ``PASTE_NUDGE_PX`` to the
right and down, or to the other side where that step would leave the image.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

PASTE_NUDGE_PX = 5
_MAX_NUDGES = 64

Bounds = tuple[float, float, float, float]


def union_bounds(bounds: Iterable[Bounds]) -> Bounds | None:
    items = tuple(bounds)
    if not items:
        return None
    return (
        min(item[0] for item in items),
        min(item[1] for item in items),
        max(item[2] for item in items),
        max(item[3] for item in items),
    )


def _clamp_shift(shift: float, low: float, high: float, extent: float | None) -> float:
    """Keep [low, high] + shift inside [0, extent] when the span fits."""
    if extent is None or high - low > extent:
        return shift
    return min(max(shift, -low), extent - high)


def _step(low: float, high: float, extent: float | None, nudge: float) -> float:
    if extent is None or high + nudge <= extent:
        return nudge
    if low - nudge >= 0:
        return -nudge
    return 0.0


def paste_offset(
    bounds: Iterable[Bounds],
    *,
    anchor: tuple[float, float] | None = None,
    image_size: tuple[float, float] | None = None,
    occupied: Callable[[float, float], bool] = lambda _dx, _dy: False,
    nudge: float = PASTE_NUDGE_PX,
) -> tuple[float, float]:
    """Return the ``(dx, dy)`` translation for a pasted set of frames.

    ``anchor`` is the pointer over the shown image, or ``None`` to keep the
    copied coordinates. ``occupied(dx, dy)`` tells whether any frame of the set,
    translated by that offset, would coincide with an existing frame.
    """
    union = union_bounds(bounds)
    if union is None:
        return 0.0, 0.0
    left, top, right, bottom = union
    width, height = image_size if image_size is not None else (None, None)
    dx = dy = 0.0
    if anchor is not None:
        # Whole pixels keep pasted rectangles on the pixel grid of their source.
        dx = float(round(anchor[0] - (left + right) / 2.0))
        dy = float(round(anchor[1] - (top + bottom) / 2.0))
        dx = _clamp_shift(dx, left, right, width)
        dy = _clamp_shift(dy, top, bottom, height)
    if not occupied(dx, dy):
        return dx, dy
    step_x = _step(left + dx, right + dx, width, nudge)
    step_y = _step(top + dy, bottom + dy, height, nudge)
    if not step_x and not step_y:
        return dx, dy
    for _ in range(_MAX_NUDGES):
        next_dx, next_dy = dx + step_x, dy + step_y
        if width is not None and (left + next_dx < 0 or right + next_dx > width):
            break
        if height is not None and (top + next_dy < 0 or bottom + next_dy > height):
            break
        dx, dy = next_dx, next_dy
        if not occupied(dx, dy):
            break
    return dx, dy
