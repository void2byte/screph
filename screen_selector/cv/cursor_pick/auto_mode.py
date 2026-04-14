from typing import Optional

import cv2
import numpy as np


def _text_likelihood(gray: np.ndarray) -> float:
    if gray is None or gray.size == 0:
        return 0.0
    bw = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 21, 7
    )
    inv = cv2.bitwise_not(bw)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=8)
    if num <= 1:
        return 0.0
    areas = stats[1:, cv2.CC_STAT_AREA]
    small = np.sum((areas >= 5) & (areas <= 200))
    return float(small) / float(len(areas))


def select_method(roi_img: np.ndarray) -> str:
    if roi_img is None or roi_img.size == 0:
        return "Edges"
    if roi_img.ndim == 3 and roi_img.shape[2] == 3:
        gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
    else:
        gray = roi_img.copy()
    edges = cv2.Canny(gray, 60, 160)
    edge_density = float(np.mean(edges > 0))
    variance = float(np.var(gray))
    text_score = _text_likelihood(gray)
    if text_score > 0.25 and edge_density > 0.03:
        return "Text / OCR"
    if edge_density > 0.12:
        return "Edges"
    if edge_density > 0.05 and variance > 500:
        return "Contours"
    if variance < 200:
        return "Color"
    return "MSER"
