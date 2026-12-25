"""Apply cached presentation-only levels/LUT transforms."""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage

from screen_selector.selector.application.qimage_array import (
    qimage_rgba_view,
    rgba_array_to_qimage,
)
from screen_selector.selector.domain.display_transform import DisplayTransform
from screen_selector.selector.domain.image_source import CanvasImageSource


class DisplayTransformProcessor:
    def apply(
        self,
        source: CanvasImageSource,
        transform: DisplayTransform,
    ) -> QImage:
        state = transform.normalized()
        if not state.active:
            return source.image

        source_rgba = qimage_rgba_view(source.image)
        result = source_rgba.copy()
        rgb = result[..., :3]

        if state.channel == "gray":
            source_rgb = source_rgba[..., :3].astype(np.float32)
            luminance = (
                source_rgb[..., 0] * 0.299
                + source_rgb[..., 1] * 0.587
                + source_rgb[..., 2] * 0.114
            )
            mapped = self._map_levels(luminance, state.low, state.high)
            if state.lookup_table:
                table = np.asarray(state.lookup_table, dtype=np.uint8)
                result[..., :3] = table[mapped, :3]
            else:
                result[..., :3] = mapped[..., None]
            result[..., 3] = source_rgba[..., 3]
            return rgba_array_to_qimage(result)

        if state.channel == "rgb":
            rgb[...] = self._map_levels(rgb, state.low, state.high)
        else:
            channel_index = {"red": 0, "green": 1, "blue": 2}[state.channel]
            rgb[..., channel_index] = self._map_levels(
                rgb[..., channel_index],
                state.low,
                state.high,
            )
        return rgba_array_to_qimage(result)

    @staticmethod
    def _map_levels(
        values: np.ndarray,
        low: float,
        high: float,
    ) -> np.ndarray:
        scaled = (values.astype(np.float32) - low) * (255.0 / (high - low))
        return np.clip(np.rint(scaled), 0, 255).astype(np.uint8)
