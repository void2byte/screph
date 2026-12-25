"""Exact first-party source statements selected by the CV registry."""
from __future__ import annotations

from dataclasses import dataclass

from typing import List, Dict, Tuple

import numpy as np

import cv2

@dataclass
class ContourFilters:
    area_min: float = 50.0
    area_max: float = 1e9
    circularity_min: float = 0.0

def extract_contours(
    mask: np.ndarray, f: ContourFilters
) -> Tuple[List[np.ndarray], Dict[str, float]]:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filtered: List[np.ndarray] = []
    total_area = 0.0
    for c in contours:
        a = float(cv2.contourArea(c))
        if a < f.area_min or a > f.area_max:
            continue
        if f.circularity_min > 0.0:
            p = float(cv2.arcLength(c, True))
            circ = 0.0 if p == 0 else 4.0 * np.pi * a / (p * p)
            if circ < f.circularity_min:
                continue
        filtered.append(c)
        total_area += a
    stats = {"contours_count": float(len(filtered)), "total_area": float(total_area)}
    return filtered, stats

def find_contours_on_image(
    roi_img: np.ndarray,
    threshold1: int = 50,
    threshold2: int = 150,
    blur_size: int = 5,
    aperture_size: int = 3,
    l2gradient: bool = False,
    filters: ContourFilters = None,
) -> Tuple[np.ndarray, Dict[str, float]]:
    """
    Finds contours in an image using Canny edge detection.

    Args:
        roi_img: BGR image
        threshold1: Lower Canny threshold
        threshold2: Upper Canny threshold
        blur_size: Blur kernel size
        filters: Filters for contours

    Returns:
        Tuple[mask, metrics]: Binary mask and metrics
    """
    if filters is None:
        filters = ContourFilters()

    # Convert to grayscale
    if roi_img.ndim == 3:
        gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
    else:
        gray = roi_img.copy()

    # Blur
    if blur_size > 0:
        k = blur_size if blur_size % 2 == 1 else blur_size + 1
        gray = cv2.GaussianBlur(gray, (k, k), 0)

    # Canny edges
    aperture = max(3, int(aperture_size))
    if aperture % 2 == 0:
        aperture += 1
    aperture = min(aperture, 7)
    edges = cv2.Canny(
        gray,
        threshold1,
        threshold2,
        apertureSize=aperture,
        L2gradient=bool(l2gradient),
    )

    # Find contours
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    # Filter and create the mask
    h, w = roi_img.shape[:2]
    mask = np.zeros((h, w), dtype=np.uint8)
    filtered_count = 0

    for c in contours:
        a = float(cv2.contourArea(c))
        if a < filters.area_min or a > filters.area_max:
            continue
        if filters.circularity_min > 0.0:
            p = float(cv2.arcLength(c, True))
            circ = 0.0 if p == 0 else 4.0 * np.pi * a / (p * p)
            if circ < filters.circularity_min:
                continue
        cv2.drawContours(mask, [c], -1, 255, -1)
        filtered_count += 1

    metrics = {
        "contours_count": float(filtered_count),
        "aperture_size": float(aperture),
        "l2gradient": float(bool(l2gradient)),
    }
    return mask, metrics

