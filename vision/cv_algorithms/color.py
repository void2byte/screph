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


def mask_kmeans(
    roi_img: np.ndarray,
    k: int = 3,
    space: Literal["BGR", "HSV"] = "HSV",
    pick: Literal["center", "largest"] = "center",
) -> Tuple[np.ndarray, Dict[str, float]]:
    img = roi_img
    if space == "HSV":
        img = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, w = img.shape[:2]
    Z = img.reshape((-1, 3)).astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.2)
    K = max(2, int(k))
    ret, labels, centers = cv2.kmeans(Z, K, None, criteria, 10, cv2.KMEANS_PP_CENTERS)
    labels = labels.reshape((h, w))
    chosen = 0
    if pick == "center":
        cx, cy = w // 2, h // 2
        chosen = int(labels[cy, cx])
    elif pick == "largest":
        vals, counts = np.unique(labels, return_counts=True)
        chosen = int(vals[np.argmax(counts)])
    mask = (labels == chosen).astype(np.uint8) * 255
    metrics = {
        "k": float(K),
        "cluster_pixels": float(np.count_nonzero(mask)),
    }
    return mask, metrics
