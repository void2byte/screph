"""
Heuristics for the Edges (Canny) algorithm.
"""

import cv2
import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class EdgesHeuristic(BaseHeuristic):
    """Heuristic for Canny edge detection."""

    algorithm = "Edges"
    description = "Автоподбор параметров Canny на основе гистограммы яркости"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        if image.ndim == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            gray = image.copy()

        median = float(np.median(gray))
        sigma = 0.33

        t1_base = int(max(0, (1.0 - sigma) * median))
        t2_base = int(min(255, (1.0 + sigma) * median))

        otsu_thr_val, _ = cv2.threshold(
            gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )
        t1_otsu = int(float(otsu_thr_val) * 0.5)
        t2_otsu = int(float(otsu_thr_val))

        if analysis.is_high_contrast:
            threshold1 = t1_otsu
            threshold2 = t2_otsu
            confidence = 0.85
            explanation = translate("VisionMessages", "Высокий контраст: использован метод Otsu")
        elif analysis.is_low_light:
            threshold1 = max(10, t1_base - 20)
            threshold2 = max(50, t2_base - 30)
            confidence = 0.7
            explanation = translate("VisionMessages", "Низкая освещённость: понижены пороги")
        elif analysis.is_noisy:
            threshold1 = min(100, t1_base + 20)
            threshold2 = min(200, t2_base + 30)
            confidence = 0.65
            explanation = translate("VisionMessages", "Шумное изображение: повышены пороги")
        else:
            threshold1 = t1_base
            threshold2 = t2_base
            confidence = 0.8
            explanation = translate(
                "VisionMessages",
                "Стандартный метод (медиана={median:.0f})",
            ).format(median=median)

        if analysis.is_noisy:
            blur = 5
            aperture_size = 5
            l2gradient = True
        elif analysis.edge_density > 0.15:
            blur = 1
            aperture_size = 3
            l2gradient = False
        elif analysis.is_high_contrast:
            blur = 3
            aperture_size = 3
            l2gradient = True
        else:
            blur = 3
            aperture_size = 3
            l2gradient = False

        if threshold1 >= threshold2:
            threshold1 = max(10, threshold2 - 50)

        params = {
            "threshold1": threshold1,
            "threshold2": threshold2,
            "blur": blur,
            "aperture_size": aperture_size,
            "l2gradient": l2gradient,
        }

        alternatives = [
            {
                "threshold1": t1_otsu,
                "threshold2": t2_otsu,
                "blur": 3,
                "aperture_size": 3,
                "l2gradient": True,
            },
            {
                "threshold1": 50,
                "threshold2": 150,
                "blur": 3,
                "aperture_size": 3,
                "l2gradient": False,
            },
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
