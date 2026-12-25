"""Geometry-preserving lighting preparation for uint8 grayscale and BGR images.

The tone pass maps levels to [0, 1], adds brightness / 100, applies contrast
about 0.5, clamps to [0, 1], then raises to ``gamma``. One LUT performs this
entire pass, with rounding only at its output. Gamma below one brightens.
The full order is median denoise, tone, blended luminance CLAHE, saturation,
and Gaussian unsharp masking. All intermediate outputs are safely clamped;
negative intensities are never reflected with an absolute-value conversion.

Analysis and recommendations use OpenCV BGR-to-gray luma, not measured scene
illumination. Recommendations are bounded heuristics returning explicit
numeric parameter patches; applying one never enables a persistent auto mode.
"""

from __future__ import annotations

import math
from numbers import Integral, Real
from typing import Any

import cv2
import numpy as np


LIGHTING_DEFAULTS: dict[str, int | float] = {
    "brightness": 0,
    "contrast": 1.0,
    "gamma": 1.0,
    "black_point": 0,
    "white_point": 255,
    "clahe_strength": 0.0,
    "clip_limit": 2.0,
    "tile_grid": 8,
    "denoise": 0,
    "sharpen": 0.0,
    "saturation": 1.0,
}


def _image(image: np.ndarray) -> np.ndarray:
    if not isinstance(image, np.ndarray):
        raise TypeError("Expected a numpy image")
    if image.dtype != np.uint8:
        raise TypeError(f"Expected uint8 image, got {image.dtype}")
    if image.size == 0 or image.ndim not in (2, 3):
        raise ValueError("Expected a non-empty HxW grayscale or HxWx3 BGR image")
    if image.ndim == 3 and image.shape[2] != 3:
        raise ValueError("Expected three BGR channels; alpha is unsupported")
    return np.ascontiguousarray(image)


def _number(name: str, value: Any, minimum: float, maximum: float, *, integer: bool = False) -> int | float:
    numeric_type = Integral if integer else Real
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numeric_type):
        kind = "integer" if integer else "real number"
        raise TypeError(f"{name} must be a {kind}")
    try:
        number = int(value) if integer else float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be finite and in [{minimum}, {maximum}]") from exc
    if not minimum <= number <= maximum or not math.isfinite(number):
        raise ValueError(f"{name} must be finite and in [{minimum}, {maximum}]")
    return number


def _u8(values: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(values, 0.0, 255.0)).astype(np.uint8)


def apply_lighting(
    image: np.ndarray,
    *,
    brightness: int = 0,
    contrast: float = 1.0,
    gamma: float = 1.0,
    black_point: int = 0,
    white_point: int = 255,
    clahe_strength: float = 0.0,
    clip_limit: float = 2.0,
    tile_grid: int = 8,
    denoise: int = 0,
    sharpen: float = 0.0,
    saturation: float = 1.0,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Apply explicit parameters without changing the input or image geometry.

    Brightness is a percentage of the full intensity range. Median strengths
    0/1/2 select kernel sizes 1/3/5. CLAHE operates on grayscale or Lab L;
    its strength blends the equalized luminance with the original luminance.
    Saturation scales BGR differences from weighted gray (no-op for grayscale).
    Sharpen is unsharp amount with Gaussian sigma 1 and replicate borders.
    Metrics describe the operation; call ``analyze_lighting`` on the output
    separately when diagnostic statistics are needed.
    """
    src = _image(image)
    params = {
        "brightness": _number("brightness", brightness, -100, 100, integer=True),
        "contrast": _number("contrast", contrast, 0.1, 3.0),
        "gamma": _number("gamma", gamma, 0.2, 3.0),
        "black_point": _number("black_point", black_point, 0, 254, integer=True),
        "white_point": _number("white_point", white_point, 1, 255, integer=True),
        "clahe_strength": _number("clahe_strength", clahe_strength, 0.0, 1.0),
        "clip_limit": _number("clip_limit", clip_limit, 0.5, 6.0),
        "tile_grid": _number("tile_grid", tile_grid, 2, 16, integer=True),
        "denoise": _number("denoise", denoise, 0, 2, integer=True),
        "sharpen": _number("sharpen", sharpen, 0.0, 2.0),
        "saturation": _number("saturation", saturation, 0.0, 2.0),
    }
    if params["white_point"] <= params["black_point"]:
        raise ValueError("white_point must be greater than black_point")

    out = src.copy()
    if params["denoise"]:
        out = cv2.medianBlur(out, 2 * params["denoise"] + 1)
    if any((params["brightness"] != 0, params["contrast"] != 1.0,
            params["gamma"] != 1.0, params["black_point"] != 0,
            params["white_point"] != 255)):
        tone = np.arange(256, dtype=np.float64)
        tone = np.clip((tone - params["black_point"]) /
                       (params["white_point"] - params["black_point"]), 0.0, 1.0)
        tone += params["brightness"] / 100.0
        tone = np.clip((tone - 0.5) * params["contrast"] + 0.5, 0.0, 1.0)
        out = cv2.LUT(out, _u8(np.power(tone, params["gamma"]) * 255.0))
    if params["clahe_strength"]:
        clahe = cv2.createCLAHE(clipLimit=params["clip_limit"],
                               tileGridSize=(params["tile_grid"], params["tile_grid"]))
        lab = None if out.ndim == 2 else cv2.cvtColor(out, cv2.COLOR_BGR2LAB)
        luminance = out if lab is None else lab[:, :, 0]
        equalized = clahe.apply(luminance)
        blended = _u8(luminance.astype(np.float32) + params["clahe_strength"] *
                      (equalized.astype(np.float32) - luminance.astype(np.float32)))
        if lab is None:
            out = blended
        else:
            lab[:, :, 0] = blended
            out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    if params["saturation"] != 1.0 and out.ndim == 3:
        color = out.astype(np.float32)
        gray = (color[:, :, 0] * 0.114 + color[:, :, 1] * 0.587 +
                color[:, :, 2] * 0.299)[:, :, None]
        out = _u8(gray + params["saturation"] * (color - gray))
    if params["sharpen"]:
        color = out.astype(np.float32)
        smooth = cv2.GaussianBlur(color, (0, 0), 1.0, borderType=cv2.BORDER_REPLICATE)
        out = _u8(color + params["sharpen"] * (color - smooth))
    return out, {
        "operation": "lighting",
        "shape": [int(part) for part in out.shape],
        "dtype": "uint8",
        "params": params,
        "gamma_convention": "normalized_power_exponent",
        "changes_geometry": False,
    }


def _roi(image: np.ndarray, roi: Any) -> tuple[np.ndarray, list[int]]:
    height, width = image.shape[:2]
    if roi is None:
        return image, [0, 0, width, height]
    if not isinstance(roi, (tuple, list)) or len(roi) != 4:
        raise ValueError("roi must be an integer (x, y, width, height) rectangle")
    if any(isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral) for value in roi):
        raise TypeError("roi coordinates and sizes must be integers")
    x, y, w, h = (int(value) for value in roi)
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > width or y + h > height:
        raise ValueError("roi must be non-empty and entirely inside the image")
    return image[y:y + h, x:x + w], [x, y, w, h]


def _channel_stats(channel: np.ndarray) -> dict[str, int | float]:
    return {
        "min": int(channel.min()),
        "max": int(channel.max()),
        "clipped_black_fraction": float(np.count_nonzero(channel == 0) / channel.size),
        "clipped_white_fraction": float(np.count_nonzero(channel == 255) / channel.size),
    }


def analyze_lighting(image: np.ndarray, roi: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
    """Return JSON-safe statistics of exact pixels in a validated source ROI.

    Histogram, percentiles and clipping fractions use uint8 OpenCV gray luma.
    Channel stats additionally expose color-channel clipping hidden by luma.
    Tonal span is p99 - p1. Tile median spread is max minus min on a grid of
    up to 4 by 4 non-empty tiles; it depends on scene content and is not a
    measurement of physical illumination or its uniformity.
    """
    src, rectangle = _roi(_image(image), roi)
    gray = src if src.ndim == 2 else cv2.cvtColor(src, cv2.COLOR_BGR2GRAY)
    p1, p99 = (float(value) for value in np.percentile(gray, (1, 99)))
    channel_stats = {"gray": _channel_stats(gray)} if src.ndim == 2 else {
        name: _channel_stats(src[:, :, index])
        for index, name in enumerate(("blue", "green", "red"))
    }
    medians = [float(np.median(tile))
               for row in np.array_split(gray, min(4, gray.shape[0]), axis=0)
               for tile in np.array_split(row, min(4, gray.shape[1]), axis=1)]
    clipping = _channel_stats(gray)
    median = float(np.median(gray))
    issues = []
    if p99 - p1 < 16.0:
        issues.append("low_tonal_information")
    if any(stats["clipped_black_fraction"] > 0 for stats in channel_stats.values()):
        issues.append("black_clipping")
    if any(stats["clipped_white_fraction"] > 0 for stats in channel_stats.values()):
        issues.append("white_clipping")
    if median < 64.0:
        issues.append("dark_midtones")
    elif median > 192.0:
        issues.append("bright_midtones")
    return {
        "histogram": np.bincount(gray.ravel(), minlength=256).tolist(),
        "mean": float(np.mean(gray)),
        "median": median,
        "std": float(np.std(gray)),
        "p1": p1,
        "p99": p99,
        "tonal_span": p99 - p1,
        "channel_stats": channel_stats,
        "clipped_black_fraction": clipping["clipped_black_fraction"],
        "clipped_white_fraction": clipping["clipped_white_fraction"],
        "tile_median_spread": max(medians) - min(medians),
        "tile_median_spread_interpretation": "content-dependent; not measured illumination",
        "evaluated_pixels": int(gray.size),
        "roi": rectangle,
        "luma_convention": "opencv_bgr_to_gray",
        "issue_codes": issues,
    }


def recommend_lighting(
    image: np.ndarray,
    *,
    strategy: str = "levels",
    roi: tuple[int, int, int, int] | None = None,
) -> dict[str, Any]:
    """Suggest a conservative explicit patch from luma, never an auto mode.

    Levels use p1/p99 with outward rounding, limiting endpoint moves to 32
    intensity units (gain at most 255/191); a percentile range already within
    five units of both endpoints needs no change. Midtones target 127.5 with gamma
    limited to [0.65, 1.5]. A span below 16, fewer than 16 evaluated pixels,
    or an endpoint median prevents a potentially destructive suggestion.
    Content and the downstream CV task determine whether a patch is useful.
    """
    if strategy not in ("levels", "midtones"):
        raise ValueError("strategy must be 'levels' or 'midtones'")
    analysis = analyze_lighting(image, roi)
    issues = list(analysis["issue_codes"])
    result: dict[str, Any] = {"strategy": strategy, "params": {}, "reason": "", "issue_codes": issues}
    if analysis["tonal_span"] < 16.0 or analysis["evaluated_pixels"] < 16:
        if "low_tonal_information" not in issues:
            issues.append("insufficient_pixels")
        result["reason"] = "Insufficient tonal information for a safe recommendation."
        return result
    if strategy == "levels":
        if analysis["p1"] <= 5.0 and analysis["p99"] >= 250.0:
            result["reason"] = "The percentile range already covers the available tones."
            return result
        black = min(32, max(0, math.floor(analysis["p1"])))
        white = max(223, min(255, math.ceil(analysis["p99"])))
        if black:
            result["params"]["black_point"] = black
        if white < 255:
            result["params"]["white_point"] = white
        result["reason"] = ("Use the 1st/99th luma percentiles with endpoint moves limited to 32 intensity units."
                            if result["params"] else "The percentile range already covers the available tones.")
    else:
        median = analysis["median"] / 255.0
        if not 0.02 < median < 0.98:
            issues.append("median_at_endpoint")
            result["reason"] = "The median is too close to a black or white endpoint for a safe gamma suggestion."
            return result
        gamma = min(1.5, max(0.65, math.log(0.5) / math.log(median)))
        if abs(gamma - 1.0) >= 0.03:
            result["params"]["gamma"] = round(gamma, 4)
        result["reason"] = ("Move the luma median toward mid-gray with gamma bounded to [0.65, 1.5]."
                            if result["params"] else "The luma median is already close to mid-gray.")
    return result
