"""Immutable selector viewport projection used by navigator UI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ViewportState:
    scale: float = 1.0
    image_size: tuple[int, int] = (0, 0)
    viewport_size: tuple[int, int] = (0, 0)
    scroll_position: tuple[int, int] = (0, 0)
    scroll_range: tuple[int, int] = (0, 0)
    visible_image_rect: tuple[float, float, float, float] = (
        0.0,
        0.0,
        0.0,
        0.0,
    )
    interpolation: str = "nearest"
    grid_enabled: bool = False
    device_pixel_ratio: float = 1.0

    @property
    def has_source(self) -> bool:
        return self.image_size[0] > 0 and self.image_size[1] > 0

    @property
    def has_overflow(self) -> bool:
        return self.scroll_range[0] > 0 or self.scroll_range[1] > 0
