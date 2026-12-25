"""Exact first-party source statements selected by the CV registry."""
from __future__ import annotations

from typing import Any

import cv2

import numpy as np

from .color import HSVRange, mask_hsv

from .contours import ContourFilters, extract_contours, find_contours_on_image

from .mask_ops import apply_morph, ensure_mask_uint8

def contour_filters(params: dict[str, Any], default_area_min: float = 10.0) -> ContourFilters:
    return ContourFilters(
        area_min=float(params.get("contour_area_min", default_area_min) or default_area_min),
        area_max=float(params.get("contour_area_max", 999999.0) or 999999.0),
        circularity_min=float(params.get("contour_circ_min", 0.0) or 0.0),
    )

def hsv_mask(img: np.ndarray, params: dict[str, Any]) -> dict[str, Any]:
    mask, metrics = mask_hsv(img, HSVRange(
        h=(int(params.get("h_min", 0)), int(params.get("h_max", 180))),
        s=(int(params.get("s_min", 0)), int(params.get("s_max", 255))),
        v=(int(params.get("v_min", 0)), int(params.get("v_max", 255))),
    ))
    mask = apply_morph(mask, params)
    contours, stats = extract_contours(mask, contour_filters(params, 0.0))
    return {"mask": mask, "contours": contours, "metrics": {**metrics, **stats}}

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

