"""Exact first-party source statements selected by the CV registry."""
from __future__ import annotations

from typing import Any

import cv2

import numpy as np

from .contours import ContourFilters, extract_contours, find_contours_on_image

from .edges import CannyParams, run_canny

from .mask_ops import apply_morph, ensure_mask_uint8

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

