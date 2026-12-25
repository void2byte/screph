"""Shared presentation colour of a clip's position on the full timeline."""

from colorsys import hls_to_rgb
from functools import lru_cache

_GOLDEN_ANGLE = 180 * (3 - 5 ** 0.5)


def clip_color(order: int) -> str:
    """Space successive clips by the golden angle, independent of the visible slice."""
    return _swatch(round(214 + order * _GOLDEN_ANGLE) % 360)


@lru_cache(maxsize=360)
def _swatch(hue: int) -> str:
    """Keep the light text of the media track legible, including over yellow and green."""
    low, high = 0.0, 1.0
    for _ in range(10):
        lightness = (low + high) / 2
        rgb = hls_to_rgb(hue / 360, lightness, 0.74)
        red, green, blue = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb)
        if 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.145:
            low = lightness
        else:
            high = lightness
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)
