"""
Heuristics for Hough Lines and Hough Circles.
"""

import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class HoughLinesHeuristic(BaseHeuristic):
    """Heuristic for Hough Lines."""

    algorithm = "Hough-Lines"
    description = "Автоподбор параметров для детекции линий"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        diagonal = np.sqrt(h**2 + w**2)

        if analysis.edge_density > 0.1:
            length_ratio = 0.05
            gap_ratio = 0.01
            confidence = 0.75
            explanation = translate("VisionMessages", "Много краёв: короткие линии")
        elif analysis.edge_density > 0.05:
            length_ratio = 0.08
            gap_ratio = 0.015
            confidence = 0.8
            explanation = translate("VisionMessages", "Среднее количество краёв")
        else:
            length_ratio = 0.12
            gap_ratio = 0.02
            confidence = 0.7
            explanation = translate("VisionMessages", "Мало краёв: длинные линии")

        min_line_length = int(max(20, diagonal * length_ratio))
        max_line_gap = int(max(5, diagonal * gap_ratio))

        params = {
            "min_line_length": min_line_length,
            "max_line_gap": max_line_gap,
        }

        alternatives = [
            {"min_line_length": 50, "max_line_gap": 10},
            {"min_line_length": int(diagonal * 0.15), "max_line_gap": 5},
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )


class HoughCirclesHeuristic(BaseHeuristic):
    """Heuristic for Hough Circles."""

    algorithm = "Hough-Circles"
    description = "Автоподбор параметров для детекции окружностей"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        min_dim = min(h, w)

        min_dist = int(max(10, min_dim * 0.05))

        if analysis.is_noisy:
            dp = 1.5
            confidence = 0.65
            explanation = translate("VisionMessages", "Шумное изображение: увеличен dp")
        elif analysis.is_high_contrast:
            dp = 1.0
            confidence = 0.8
            explanation = translate("VisionMessages", "Высокий контраст: dp=1.0")
        else:
            dp = 1.2
            confidence = 0.75
            explanation = translate("VisionMessages", "Стандартные параметры")

        param1 = 140 if analysis.is_noisy else 90 if analysis.is_high_contrast else 110
        param2 = 36 if analysis.is_noisy else 24 if analysis.is_high_contrast else 30
        min_radius = int(max(0, min_dim * 0.02))
        max_radius = int(max(min_radius + 1, min_dim * 0.35))

        params = {
            "dp": dp,
            "min_dist": min_dist,
            "param1": param1,
            "param2": param2,
            "min_radius": min_radius,
            "max_radius": max_radius,
        }

        alternatives = [
            {
                "dp": 1.0,
                "min_dist": 20,
                "param1": 100,
                "param2": 24,
                "min_radius": min_radius,
                "max_radius": max_radius,
            },
            {
                "dp": 1.5,
                "min_dist": int(min_dim * 0.1),
                "param1": 140,
                "param2": 36,
                "min_radius": min_radius,
                "max_radius": max_radius,
            },
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
