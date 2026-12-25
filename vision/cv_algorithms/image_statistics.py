"""Numeric texture and intensity features of an image region.

Each function returns a binary mask (``uint8`` 0/255, the image size) and a
flat ``metrics`` dict whose ``<prefix>.score`` is the selected statistic. The
features complement :mod:`vision.cv_algorithms.gradient_statistics`: they tell
smooth background from structured content without training. OpenCV/numpy only.
"""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np

STATISTICS = ("percentile", "mean", "std")


def to_gray_u8(img: np.ndarray) -> np.ndarray:
    if img is None or not isinstance(img, np.ndarray) or img.size == 0:
        raise ValueError("Empty image")
    if img.ndim == 3:
        if img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
        elif img.shape[2] == 3:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        else:
            img = img[:, :, 0]
    elif img.ndim != 2:
        raise ValueError("Image must be 2-D or 3-D")
    if img.dtype != np.uint8:
        img = cv2.normalize(img.astype(np.float32), None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    return np.ascontiguousarray(img)


def odd_kernel(value: Any, *, name: str, minimum: int = 3, maximum: int = 99) -> int:
    kernel = int(value)
    if kernel < minimum or kernel > maximum:
        raise ValueError(f"{name} must be within {minimum}..{maximum}")
    return kernel if kernel % 2 else kernel + 1


def choice(params: dict[str, Any], key: str, default: str, allowed: tuple[str, ...]) -> str:
    value = str(params.get(key, default) or default).strip().lower()
    if value not in allowed:
        raise ValueError(f"Unknown {key}: {value!r}")
    return value


def percentile_value(params: dict[str, Any], default: float = 98.0) -> float:
    value = float(params.get("percentile", default))
    if not 0.0 <= value <= 100.0:
        raise ValueError("Percentile must be within 0..100")
    return value


def map_metrics(prefix: str, values: np.ndarray, statistic: str, percentile: float,
                mask: np.ndarray) -> dict[str, Any]:
    stats = {
        "mean": float(values.mean()),
        "std": float(values.std()),
        "percentile": float(np.percentile(values, percentile)),
    }
    return {
        f"{prefix}.score": stats[statistic],
        f"{prefix}.mean": stats["mean"],
        f"{prefix}.std": stats["std"],
        f"{prefix}.percentile": stats["percentile"],
        f"{prefix}.max": float(values.max()),
        f"{prefix}.mask_ratio": float(np.count_nonzero(mask)) / float(mask.size),
        f"{prefix}.statistic": statistic,
    }


def threshold_mask(values: np.ndarray, threshold: float) -> np.ndarray:
    return np.where(values >= float(threshold), 255, 0).astype(np.uint8)


def local_std(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    """Per-pixel standard deviation of brightness in a square window."""
    statistic = choice(params, "statistic", "mean", STATISTICS)
    percentile = percentile_value(params)
    window = odd_kernel(params.get("window", 7), name="Window")
    gray = to_gray_u8(img).astype(np.float32)
    mean = cv2.blur(gray, (window, window), borderType=cv2.BORDER_REFLECT)
    mean_sq = cv2.blur(gray * gray, (window, window), borderType=cv2.BORDER_REFLECT)
    values = np.sqrt(np.maximum(mean_sq - mean * mean, 0.0))
    mask = threshold_mask(values, params.get("mask_threshold", 12.0))
    return {"mask": mask, "metrics": map_metrics("local_std", values, statistic, percentile, mask)}


def local_entropy(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    """Per-pixel Shannon entropy (bits) of quantized brightness in a window."""
    statistic = choice(params, "statistic", "mean", STATISTICS)
    percentile = percentile_value(params)
    window = odd_kernel(params.get("window", 9), name="Window")
    bins = int(params.get("bins", 16))
    if not 2 <= bins <= 64:
        raise ValueError("Bins must be within 2..64")
    gray = to_gray_u8(img)
    levels = (gray.astype(np.uint16) * bins // 256).astype(np.uint8)
    values = np.zeros(gray.shape, np.float32)
    for level in range(bins):
        probability = cv2.blur((levels == level).astype(np.float32), (window, window),
                               borderType=cv2.BORDER_REFLECT)
        nonzero = probability > 1e-6
        values[nonzero] -= probability[nonzero] * np.log2(probability[nonzero])
    mask = threshold_mask(values, params.get("mask_threshold", 2.0))
    metrics = map_metrics("entropy", values, statistic, percentile, mask)
    histogram = np.bincount(levels.ravel(), minlength=bins).astype(np.float64) / levels.size
    histogram = histogram[histogram > 0]
    metrics["entropy.global"] = float(-(histogram * np.log2(histogram)).sum())
    return {"mask": mask, "metrics": metrics}


def high_frequency_energy(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    """Energy left after removing a Gaussian low-pass, plus the FFT share above a cutoff."""
    statistic = choice(params, "statistic", "mean", STATISTICS)
    percentile = percentile_value(params)
    sigma = float(params.get("sigma", 2.0))
    if not 0.3 <= sigma <= 20.0:
        raise ValueError("Sigma must be within 0.3..20")
    cutoff = float(params.get("cutoff", 0.25))
    if not 0.01 <= cutoff <= 0.5:
        raise ValueError("Cutoff must be within 0.01..0.5")
    gray = to_gray_u8(img).astype(np.float32)
    low = cv2.GaussianBlur(gray, (0, 0), sigma, borderType=cv2.BORDER_REFLECT)
    values = np.abs(gray - low)
    mask = threshold_mask(values, params.get("mask_threshold", 10.0))
    metrics = map_metrics("hf", values, statistic, percentile, mask)
    metrics["hf.energy"] = float(np.mean(values * values))
    variance = float(gray.var())
    metrics["hf.energy_ratio"] = float(np.var(gray - low) / variance) if variance > 1e-9 else 0.0
    spectrum = np.abs(np.fft.fft2(gray - gray.mean())) ** 2
    fy = np.fft.fftfreq(gray.shape[0])[:, None]
    fx = np.fft.fftfreq(gray.shape[1])[None, :]
    total = float(spectrum.sum())
    high = float(spectrum[np.sqrt(fx * fx + fy * fy) >= cutoff].sum())
    metrics["hf.spectral_ratio"] = high / total if total > 1e-9 else 0.0
    return {"mask": mask, "metrics": metrics}


def intensity_statistics(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    """Brightness statistics of the region and a mask of pixels inside a range."""
    statistic = choice(params, "statistic", "mean", STATISTICS)
    percentile = percentile_value(params, 50.0)
    low = int(params.get("range_low", 128))
    high = int(params.get("range_high", 255))
    if not 0 <= low <= high <= 255:
        raise ValueError("Brightness range must satisfy 0 <= low <= high <= 255")
    gray = to_gray_u8(img)
    mask = cv2.inRange(gray, low, high)
    values = gray.astype(np.float32)
    metrics = map_metrics("intensity", values, statistic, percentile, mask)
    metrics["intensity.min"] = float(values.min())
    metrics["intensity.median"] = float(np.median(values))
    return {"mask": mask, "metrics": metrics}
