"""Gradient statistics of an image region: how much sharp structure it holds.

A region of smooth background (sky, nebula, gradient fill) has a weak gradient
everywhere; an object or interface element adds sharp transitions. The median
pre-filter removes isolated bright points (stars, sensor noise) before the
gradient, so they do not count as structure. Everything here is OpenCV/numpy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from .image_statistics import to_gray_u8

OPERATORS = ("scharr", "sobel", "laplacian")
STATISTICS = ("percentile", "mean", "std")


@dataclass(frozen=True)
class GradientStatisticsParams:
    operator: str = "scharr"
    median: int = 5
    statistic: str = "percentile"
    percentile: float = 98.0
    mask_threshold: float = 60.0

    @classmethod
    def from_params(cls, params: dict[str, Any]) -> "GradientStatisticsParams":
        operator = str(params.get("operator", "scharr") or "scharr").strip().lower()
        if operator not in OPERATORS:
            raise ValueError(f"Unknown gradient operator: {operator!r}")
        statistic = str(params.get("statistic", "percentile") or "percentile").strip().lower()
        if statistic not in STATISTICS:
            raise ValueError(f"Unknown gradient statistic: {statistic!r}")
        median = int(params.get("median", 5) or 0)
        if not 0 <= median <= 31:
            raise ValueError("Median kernel must be within 0..31")
        if median and median % 2 == 0:
            median += 1
        percentile = float(params.get("percentile", 98.0))
        if not 0.0 <= percentile <= 100.0:
            raise ValueError("Percentile must be within 0..100")
        return cls(operator, median, statistic, percentile, float(params.get("mask_threshold", 60.0)))


def gradient_magnitude(gray: np.ndarray, operator: str) -> np.ndarray:
    """Absolute gradient strength per pixel as float32."""
    if operator == "laplacian":
        return np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))
    if operator == "sobel":
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    else:
        gx = cv2.Scharr(gray, cv2.CV_32F, 1, 0)
        gy = cv2.Scharr(gray, cv2.CV_32F, 0, 1)
    return cv2.magnitude(gx, gy)


def gradient_statistics(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    """Mask of strong gradient pixels and the region's gradient statistics.

    ``metrics['gradient.score']`` is the selected statistic; the other
    statistics are reported too so a caller can compare them on one run.
    """
    p = GradientStatisticsParams.from_params(dict(params or {}))
    gray = to_gray_u8(img)
    if p.median > 1:
        gray = cv2.medianBlur(gray, p.median)
    mag = gradient_magnitude(gray, p.operator)
    values = {
        "mean": float(mag.mean()),
        "std": float(mag.std()),
        "percentile": float(np.percentile(mag, p.percentile)),
    }
    mask = np.where(mag >= p.mask_threshold, 255, 0).astype(np.uint8)
    metrics = {
        "gradient.score": values[p.statistic],
        "gradient.mean": values["mean"],
        "gradient.std": values["std"],
        "gradient.percentile": values["percentile"],
        "gradient.max": float(mag.max()),
        "gradient.mask_ratio": float(np.count_nonzero(mask)) / float(mask.size),
        "gradient.operator": p.operator,
        "gradient.statistic": p.statistic,
    }
    return {"mask": mask, "metrics": metrics}
