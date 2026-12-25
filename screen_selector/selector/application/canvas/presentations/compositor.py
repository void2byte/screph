"""The single compositor used by canvas comparison presentations."""

from __future__ import annotations

import numpy as np
from PySide6.QtGui import QImage

from screen_selector.selector.application.qimage_array import (
    qimage_rgba_view,
    rgba_array_to_qimage,
)


class CanvasPresentationCompositor:
    """Compose exact-geometry QImages without changing their coordinate space."""

    def compose_pair(
        self, first: QImage, second: QImage, *, mode: str, amount: float = 0.5
    ) -> QImage:
        a, b = self._pair(first, second)
        mode = str(mode or "").strip().lower()
        amount = max(0.0, min(1.0, float(amount)))
        if mode == "wipe":
            result = a.copy()
            cut = int(round(result.shape[1] * amount))
            result[:, cut:] = b[:, cut:]
        elif mode == "blend":
            result = np.rint(
                a.astype(np.float32) * (1.0 - amount) + b.astype(np.float32) * amount
            ).astype(np.uint8)
        elif mode in {"absolute_diff", "diff"}:
            result = np.empty_like(a)
            result[..., :3] = np.abs(
                a[..., :3].astype(np.int16) - b[..., :3].astype(np.int16)
            ).astype(np.uint8)
            result[..., 3] = np.maximum(a[..., 3], b[..., 3])
        elif mode == "signed_diff":
            result = np.empty_like(a)
            signed = b[..., :3].astype(np.int16) - a[..., :3].astype(np.int16)
            result[..., :3] = np.clip(signed + 128, 0, 255).astype(np.uint8)
            result[..., 3] = np.maximum(a[..., 3], b[..., 3])
        elif mode == "checkerboard":
            tile = max(4, min(a.shape[0], a.shape[1]) // 12)
            yy, xx = np.indices(a.shape[:2])
            choose_b = ((xx // tile) + (yy // tile)) % 2 == 1
            result = a.copy()
            result[choose_b] = b[choose_b]
        elif mode == "flicker":
            result = (a if amount < 0.5 else b).copy()
        else:
            raise ValueError(f"Unsupported pair-composite mode: {mode!r}")
        return rgba_array_to_qimage(result)

    def overlay_mask(
        self, image: QImage, mask: object, *, color=(255, 0, 255), alpha: int = 112
    ) -> QImage:
        base = qimage_rgba_view(self._image(image)).copy()
        values = self._mask_array(mask)
        if values.shape != base.shape[:2]:
            raise ValueError("Mask geometry must match the canonical source image")
        selected = values > 0
        opacity = max(0, min(255, int(alpha))) / 255.0
        rgb = np.asarray(tuple(color)[:3], dtype=np.float32)
        base_rgb = base[..., :3].astype(np.float32)
        base_rgb[selected] = base_rgb[selected] * (1.0 - opacity) + rgb * opacity
        base[..., :3] = np.rint(base_rgb).astype(np.uint8)
        return rgba_array_to_qimage(base)

    def visualize_mask(self, mask: object) -> QImage:
        """Return an opaque black/white view of a typed mask material."""

        values = self._mask_array(mask)
        intensity = np.where(values > 0, 255, 0).astype(np.uint8)
        rgba = np.empty((*intensity.shape, 4), dtype=np.uint8)
        rgba[..., :3] = intensity[..., None]
        rgba[..., 3] = 255
        return rgba_array_to_qimage(rgba)

    def grayscale(self, image: QImage) -> QImage:
        source = qimage_rgba_view(self._image(image))
        luminance = np.rint(
            source[..., 0].astype(np.float32) * 0.299
            + source[..., 1].astype(np.float32) * 0.587
            + source[..., 2].astype(np.float32) * 0.114
        ).astype(np.uint8)
        result = source.copy()
        result[..., :3] = luminance[..., None]
        return rgba_array_to_qimage(result)

    def invert(self, image: QImage) -> QImage:
        result = qimage_rgba_view(self._image(image)).copy()
        result[..., :3] = 255 - result[..., :3]
        return rgba_array_to_qimage(result)

    def false_color(self, image: QImage) -> QImage:
        """Apply a display-only blue-to-red map to result luminance."""

        source = qimage_rgba_view(self._image(image))
        gray = (
            source[..., 0].astype(np.float32) * 0.299
            + source[..., 1].astype(np.float32) * 0.587
            + source[..., 2].astype(np.float32) * 0.114
        ) / 255.0
        red = np.clip(1.5 - np.abs(4.0 * gray - 3.0), 0.0, 1.0)
        green = np.clip(1.5 - np.abs(4.0 * gray - 2.0), 0.0, 1.0)
        blue = np.clip(1.5 - np.abs(4.0 * gray - 1.0), 0.0, 1.0)
        result = np.empty_like(source)
        result[..., 0] = np.rint(red * 255.0).astype(np.uint8)
        result[..., 1] = np.rint(green * 255.0).astype(np.uint8)
        result[..., 2] = np.rint(blue * 255.0).astype(np.uint8)
        result[..., 3] = source[..., 3]
        return rgba_array_to_qimage(result)

    @staticmethod
    def _image(value: QImage) -> QImage:
        if not isinstance(value, QImage) or value.isNull():
            raise TypeError("A non-null QImage is required")
        return value

    def _pair(self, first: QImage, second: QImage):
        first = self._image(first)
        second = self._image(second)
        if first.size() != second.size():
            raise ValueError("Pair-composite images must have identical geometry")
        return qimage_rgba_view(first), qimage_rgba_view(second)

    @staticmethod
    def _mask_array(mask: object) -> np.ndarray:
        if isinstance(mask, QImage):
            return qimage_rgba_view(mask)[..., 0]
        values = np.asarray(mask)
        if values.ndim == 3:
            values = values[..., 0]
        if values.ndim != 2:
            raise ValueError("Mask material must be a two-dimensional array")
        return values
