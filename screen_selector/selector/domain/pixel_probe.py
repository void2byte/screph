"""Typed result of inspecting one selector source-image pixel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PixelProbe:
    available: bool = False
    inside_image: bool = False
    image_x: float | None = None
    image_y: float | None = None
    x: int | None = None
    y: int | None = None
    rgba: tuple[int, int, int, int] | None = None
    hsv_degrees: tuple[int, int, int] | None = None
    hsv_opencv: tuple[int, int, int] | None = None
    source_ref: str = ""
    frame_ref: str = ""
    coordinate_space: str = "screenshot_raw_px"
    sampled_layer: str = "source"
    pane_id: str = ""
    error_code: str = ""
    error_message: str = ""

    @property
    def rgb(self) -> tuple[int, int, int] | None:
        if self.rgba is None:
            return None
        return self.rgba[:3]

    @property
    def bgr(self) -> tuple[int, int, int] | None:
        if self.rgba is None:
            return None
        r, g, b, _alpha = self.rgba
        return b, g, r

    @property
    def hex_color(self) -> str:
        if self.rgba is None:
            return ""
        r, g, b, _alpha = self.rgba
        return f"#{r:02X}{g:02X}{b:02X}"

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema": "screph.pixel_probe.v1",
            "source_ref": self.source_ref,
            "frame_ref": self.frame_ref,
            "coordinate_space": self.coordinate_space,
            "available": self.available,
            "inside_image": self.inside_image,
            "image_position": [self.image_x, self.image_y],
            "x": self.x,
            "y": self.y,
            "rgba": list(self.rgba) if self.rgba is not None else None,
            "rgb": list(self.rgb) if self.rgb is not None else None,
            "bgr": list(self.bgr) if self.bgr is not None else None,
            "hex": self.hex_color,
            "hsv_degrees": (
                (
                    list(self.hsv_degrees)
                    if self.hsv_degrees is not None
                    else None
                )
            ),
            "hsv_opencv": (
                list(self.hsv_opencv) if self.hsv_opencv is not None else None
            ),
            "sampled_layer": self.sampled_layer,
            "pane_id": self.pane_id,
            "error": (
                {"code": self.error_code, "message": self.error_message}
                if self.error_code
                else None
            ),
        }
