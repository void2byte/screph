"""Portable numerical cores shared by desktop methods and CV source delivery.

These functions deliberately contain no Qt, settings, project or process access.
The returned mapping contains CVResult fields; previews remain a desktop concern.
"""
from __future__ import annotations

from typing import Any

import cv2
import numpy as np

from .color import HSVRange, mask_hsv
from .contours import ContourFilters, extract_contours, find_contours_on_image
from .edges import CannyParams, run_canny
from .mask_ops import apply_morph, ensure_mask_uint8


def contour_filters(params: dict[str, Any], default_area_min: float = 10.0) -> ContourFilters:
    return ContourFilters(
        area_min=float(params.get("contour_area_min", default_area_min) or default_area_min),
        area_max=float(params.get("contour_area_max", 999999.0) or 999999.0),
        circularity_min=float(params.get("contour_circ_min", 0.0) or 0.0),
    )


def adaptive_threshold(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img.copy()
    block_size = max(3, int(params.get("block_size", 11) or 11))
    if block_size % 2 == 0:
        block_size += 1
    c_value = int(params.get("c_value", 2))
    method_name = str(params.get("method", "gaussian") or "gaussian").strip()
    adaptive_method = cv2.ADAPTIVE_THRESH_GAUSSIAN_C if method_name == "gaussian" else cv2.ADAPTIVE_THRESH_MEAN_C
    threshold_type = cv2.THRESH_BINARY_INV if not bool(params.get("invert", False)) else cv2.THRESH_BINARY
    mask = cv2.adaptiveThreshold(gray, 255, adaptive_method, threshold_type, block_size, c_value)
    mask = apply_morph(mask, params)
    contours, stats = extract_contours(mask, contour_filters(params))
    return {
        "mask": mask, "contours": contours,
        "metrics": {"mask_pixels": int(np.count_nonzero(mask)), "block_size": block_size,
                    "c_value": c_value, "method": method_name, **stats},
    }


def hsv_mask(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    mask, metrics = mask_hsv(img, HSVRange(
        h=(int(params.get("h_min", 0)), int(params.get("h_max", 180))),
        s=(int(params.get("s_min", 0)), int(params.get("s_max", 255))),
        v=(int(params.get("v_min", 0)), int(params.get("v_max", 255))),
    ))
    mask = apply_morph(mask, params)
    contours, stats = extract_contours(mask, contour_filters(params, 0.0))
    return {"mask": mask, "contours": contours, "metrics": {**metrics, **stats}}


def canny(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    mask, metrics = run_canny(img, CannyParams(
        int(params.get("threshold1", 50)),
        int(params.get("threshold2", 150)),
        int(params.get("aperture_size", 3) or 3),
        int(params.get("blur", 3)),
        bool(params.get("l2gradient", False)),
    ))
    contours, stats = extract_contours(mask, ContourFilters(area_min=10))
    return {"mask": mask, "contours": contours, "metrics": {**metrics, **stats}}


def detect_contours(img: np.ndarray, params: dict[str, Any], *, ui: bool = False) -> dict[str, Any]:
    filters = contour_filters(params, 0.0)
    blur = int(params.get("blur", 3) or (3 if ui else 0))
    if not ui and blur > 0 and blur % 2 == 0:
        blur += 1
    mask, metrics = find_contours_on_image(
        img, threshold1=int(params.get("threshold1", 50) or (50 if ui else 0)),
        threshold2=int(params.get("threshold2", 150) or (150 if ui else 0)),
        blur_size=blur, aperture_size=int(params.get("aperture_size", 3) or 3),
        l2gradient=bool(params.get("l2gradient", False)), filters=filters,
    )
    contours, stats = extract_contours(mask, filters)
    return {"contours": contours, "metrics": {**metrics, **stats}}


def contours_from_input(img: np.ndarray, params: dict[str, Any], mask: Any = None) -> dict[str, Any]:
    mask = ensure_mask_uint8(mask)
    filters = ContourFilters(
        area_min=float(params.get("area_min", 10) or 0),
        area_max=float(params.get("area_max", 999999) or 0),
        circularity_min=float(params.get("circularity_min", 0.0) or 0.0),
    )
    metrics: dict[str, Any] = {"contours.input_mode": "mask" if mask is not None else "image"}
    if mask is None:
        blur = int(params.get("blur", 3) or 0)
        if blur > 0 and blur % 2 == 0:
            blur += 1
        mask, preprocessing_metrics = find_contours_on_image(
            img, threshold1=int(params.get("threshold1", 50) or 0),
            threshold2=int(params.get("threshold2", 150) or 0), blur_size=blur,
            aperture_size=int(params.get("aperture_size", 3) or 3),
            l2gradient=bool(params.get("l2gradient", False)), filters=filters,
        )
        metrics.update(preprocessing_metrics)
    contours, stats = extract_contours(mask, filters)
    metrics.update(stats)
    metrics.update({f"contours.{key}": value for key, value in stats.items()})
    return {"contours": contours, "metrics": metrics}


def output_image(img: np.ndarray, mask: Any, mode: str) -> np.ndarray | None:
    """Numerical part of OutputModePreviewMixin's image payload builder."""
    if img is None or not isinstance(img, np.ndarray) or img.size == 0:
        return None
    if mode not in {"cutout", "grayscale", "binary"}:
        return None
    mask = ensure_mask_uint8(mask)
    if mask is None:
        return None
    if mode == "binary":
        return mask.copy() if img.ndim == 2 else cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)
    if img.ndim == 2:
        gray, bgr = img, cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.ndim == 3 and img.shape[2] == 3:
        bgr, gray = img, cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    elif img.ndim == 3 and img.shape[2] == 4:
        bgr = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    else:
        return None
    if mode == "cutout":
        masked = np.zeros_like(bgr)
        masked[mask > 0] = bgr[mask > 0]
        return masked
    gray_masked = np.zeros_like(gray)
    gray_masked[mask > 0] = gray[mask > 0]
    return cv2.cvtColor(gray_masked, cv2.COLOR_GRAY2BGR)
