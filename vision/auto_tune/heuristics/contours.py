"""
Heuristics for the Contours algorithm.
"""

import cv2
import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class ContoursHeuristic(BaseHeuristic):
    """Heuristic for contour extraction."""

    algorithm = "Contours"
    description = "Автоподбор фильтров контуров"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        total_pixels = h * w

        median = analysis.histogram_median
        sigma = 0.33
        threshold1 = int(max(0, (1.0 - sigma) * median))
        threshold2 = int(min(255, (1.0 + sigma) * median))

        if analysis.is_noisy:
            blur = 5
            aperture_size = 5
            l2gradient = True
        else:
            blur = 3
            aperture_size = 3
            l2gradient = bool(analysis.is_high_contrast)

        area_min = int(max(30, total_pixels * 0.0003))
        area_max = total_pixels * 0.5

        if analysis.is_colorful:
            circularity_min = 0.0
        else:
            circularity_min = 0.1

        confidence = 0.75
        explanation = (
            translate(
                "VisionMessages",
                "Стандартные фильтры контуров (t1={threshold1}, t2={threshold2})",
            ).format(threshold1=threshold1, threshold2=threshold2)
        )

        if analysis.is_noisy:
            explanation = translate(
                "VisionMessages",
                "Шумное изображение: увеличены blur, aperture и area_min",
            )
            area_min = int(total_pixels * 0.001)
            confidence = 0.7

        params = {
            "threshold1": threshold1,
            "threshold2": threshold2,
            "blur": blur,
            "aperture_size": aperture_size,
            "l2gradient": l2gradient,
            "contour_area_min": float(area_min),
            "contour_area_max": float(area_max),
            "contour_circ_min": circularity_min,
        }

        alternatives = [
            {
                "threshold1": 50,
                "threshold2": 150,
                "blur": 3,
                "aperture_size": 3,
                "l2gradient": False,
                "contour_area_min": 50.0,
                "contour_area_max": 1e9,
                "contour_circ_min": 0.0,
            },
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
