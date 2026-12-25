"""Vectorized source-pixel sampling along an image-space line."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF

from screen_selector.selector.application.qimage_array import qimage_rgba_view
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.line_profile import LineProfile


class LineProfileSampler:
    def sample(
        self,
        source: CanvasImageSource,
        start: QPointF,
        end: QPointF,
        *,
        sampled_layer: str = "source",
    ) -> LineProfile:
        if source is None:
            raise ValueError("Line profile requires a source image.")
        start_x, start_y = self._clamp_point(source, start)
        end_x, end_y = self._clamp_point(source, end)
        span = max(abs(end_x - start_x), abs(end_y - start_y))
        sample_count = max(1, int(math.ceil(span)) + 1)
        xs = np.rint(
            np.linspace(start_x, end_x, sample_count)
        ).astype(np.int32)
        ys = np.rint(
            np.linspace(start_y, end_y, sample_count)
        ).astype(np.int32)
        if sample_count > 1:
            keep = np.ones(sample_count, dtype=bool)
            keep[1:] = (xs[1:] != xs[:-1]) | (ys[1:] != ys[:-1])
            xs = xs[keep]
            ys = ys[keep]

        rgba = qimage_rgba_view(source.image)[ys, xs]
        red = rgba[:, 0].astype(np.int32)
        green = rgba[:, 1].astype(np.int32)
        blue = rgba[:, 2].astype(np.int32)
        distance = np.hypot(xs - xs[0], ys - ys[0])
        luminance = red * 0.299 + green * 0.587 + blue * 0.114
        return LineProfile(
            start=QPointF(start_x, start_y),
            end=QPointF(end_x, end_y),
            distance=tuple(float(value) for value in distance),
            x=tuple(int(value) for value in xs),
            y=tuple(int(value) for value in ys),
            red=tuple(int(value) for value in red),
            green=tuple(int(value) for value in green),
            blue=tuple(int(value) for value in blue),
            luminance=tuple(float(value) for value in luminance),
            source_ref=source.source_ref,
            sampled_layer=str(sampled_layer or "source"),
        )

    @staticmethod
    def _clamp_point(
        source: CanvasImageSource,
        point: QPointF,
    ) -> tuple[float, float]:
        return (
            max(0.0, min(float(source.width - 1), float(point.x()))),
            max(0.0, min(float(source.height - 1), float(point.y()))),
        )
