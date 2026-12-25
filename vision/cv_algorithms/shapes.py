from typing import Tuple, Dict, List
import numpy as np
import cv2

from .components import ComponentAnalysisResult, analyze_binary_components


def detect_hough_lines(
    roi_img: np.ndarray,
    rho: float = 1.0,
    theta: float = np.pi / 180,
    threshold: int = 50,
    min_line_length: int = 20,
    max_line_gap: int = 10,
) -> Tuple[np.ndarray, Dict[str, float]]:
    gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    lines = cv2.HoughLinesP(
        edges,
        rho,
        theta,
        threshold,
        minLineLength=min_line_length,
        maxLineGap=max_line_gap,
    )
    mask = np.zeros_like(gray)
    count = 0
    if lines is not None:
        for l in lines:
            x1, y1, x2, y2 = l[0]
            cv2.line(mask, (x1, y1), (x2, y2), 255, 1)
            count += 1
    metrics = {"lines": float(count)}
    return mask, metrics


def detect_hough_circles(
    roi_img: np.ndarray,
    dp: float = 1.2,
    min_dist: int = 20,
    param1: int = 100,
    param2: int = 30,
    min_radius: int = 5,
    max_radius: int = 0,
) -> Tuple[np.ndarray, Dict[str, float]]:
    gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 5)
    circles = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp,
        min_dist,
        param1=param1,
        param2=param2,
        minRadius=min_radius,
        maxRadius=max_radius,
    )
    mask = np.zeros_like(gray)
    count = 0
    if circles is not None:
        circles = np.uint16(np.around(circles))
        for c in circles[0, :]:
            cv2.circle(mask, (c[0], c[1]), c[2], 255, 1)
            count += 1
    metrics = {"circles": float(count)}
    return mask, metrics


def detect_mser(
    roi_img: np.ndarray,
    delta: int = 5,
    min_area: int = 60,
    max_area: int = 14_400,
    max_variation: float = 0.25,
) -> Tuple[np.ndarray, Dict[str, float]]:
    gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
    delta_value = max(1, int(delta))
    min_area_value = max(1, int(min_area))
    max_area_value = max(min_area_value, int(max_area))
    max_variation_value = min(max(float(max_variation), 0.0), 1.0)
    mser = cv2.MSER_create(
        delta_value,
        min_area_value,
        max_area_value,
        max_variation_value,
    )
    regions, _ = mser.detectRegions(gray)
    mask = np.zeros_like(gray)
    for p in regions:
        hull = cv2.convexHull(p.reshape(-1, 1, 2))
        cv2.polylines(mask, [hull], True, 255, 1)
    metrics = {
        "regions": float(len(regions)),
        "delta": float(delta_value),
        "min_area": float(min_area_value),
        "max_area": float(max_area_value),
        "max_variation": float(max_variation_value),
    }
    return mask, metrics


def detect_connected_components(
    roi_img: np.ndarray,
    thresh_method: str = "otsu",
    area_min: int = 10,
    area_max: int = 1_000_000,
) -> Tuple[np.ndarray, Dict[str, float]]:
    analysis = analyze_connected_components_image(
        roi_img,
        thresh_method=thresh_method,
        area_min=area_min,
        area_max=area_max,
    )
    return analysis.filtered_mask, {
        "components": float(analysis.accepted_count)
    }


def analyze_connected_components_image(
    roi_img: np.ndarray,
    thresh_method: str = "otsu",
    area_min: int = 10,
    area_max: int = 1_000_000,
) -> ComponentAnalysisResult:
    gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
    if thresh_method == "otsu":
        _, thr = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:
        thr = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
        )
    return analyze_binary_components(
        thr,
        source_image=roi_img,
        connectivity=8,
        area_min=max(1, int(area_min)),
        area_max=int(area_max),
    )
