"""Exact first-party source statements selected by the CV registry."""
from __future__ import annotations

from dataclasses import dataclass

from typing import Tuple, Dict

import numpy as np

import cv2

@dataclass
class CannyParams:
    threshold1: int = 50
    threshold2: int = 150
    apertureSize: int = 3
    blur: int = 0
    l2gradient: bool = False

def run_canny(roi_img: np.ndarray, p: CannyParams) -> Tuple[np.ndarray, Dict[str, int]]:
    img = roi_img
    if p.blur and p.blur > 0:
        k = max(1, int(p.blur))
        if k % 2 == 0:
            k += 1
        img = cv2.GaussianBlur(img, (k, k), 0)
    if len(img.shape) == 3:
        img_gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    else:
        img_gray = img
    aperture = max(3, int(p.apertureSize))
    if aperture % 2 == 0:
        aperture += 1
    aperture = min(aperture, 7)
    edges = cv2.Canny(
        img_gray,
        p.threshold1,
        p.threshold2,
        apertureSize=aperture,
        L2gradient=bool(p.l2gradient),
    )
    metrics = {
        "edges_count": int(np.count_nonzero(edges)),
        "aperture_size": int(aperture),
        "l2gradient": int(bool(p.l2gradient)),
    }
    return edges, metrics

