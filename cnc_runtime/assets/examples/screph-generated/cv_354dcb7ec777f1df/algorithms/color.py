"""Exact first-party source statements selected by the CV registry."""
from __future__ import annotations

from dataclasses import dataclass

from typing import Tuple, Dict, Literal

import numpy as np

import cv2

@dataclass
class HSVRange:
    h: Tuple[int, int]
    s: Tuple[int, int]
    v: Tuple[int, int]

def mask_hsv(roi_img: np.ndarray, r: HSVRange) -> Tuple[np.ndarray, Dict[str, int]]:
    img = roi_img
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    lower = np.array([max(0, r.h[0]), max(0, r.s[0]), max(0, r.v[0])], dtype=np.uint8)
    upper = np.array(
        [min(179, r.h[1]), min(255, r.s[1]), min(255, r.v[1])], dtype=np.uint8
    )
    mask = cv2.inRange(hsv, lower, upper)
    metrics = {"mask_pixels": int(np.count_nonzero(mask))}
    return mask, metrics

