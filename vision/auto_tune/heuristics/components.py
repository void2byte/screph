"""
Heuristics for Connected Components and MSER.
"""

import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class ConnectedComponentsHeuristic(BaseHeuristic):
    """Heuristic for Connected Components."""

    algorithm = "Connected-Components"
    description = "Автоподбор фильтров по площади компонентов"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        total_pixels = h * w

        area_min = int(max(50, total_pixels * 0.0005))
        area_max = int(total_pixels * 0.5)

        if analysis.is_noisy:
            area_min = int(total_pixels * 0.002)
            thresh_method = "adaptive"
            confidence = 0.7
            explanation = translate(
                "VisionMessages",
                "Шумное изображение: adaptive threshold + увеличен area_min",
            )
        elif analysis.is_low_light:
            thresh_method = "adaptive"
            confidence = 0.72
            explanation = translate("VisionMessages", "Низкая освещённость: adaptive threshold")
        elif analysis.edge_density > 0.1:
            area_min = int(max(30, total_pixels * 0.0003))
            thresh_method = "otsu"
            confidence = 0.75
            explanation = translate("VisionMessages", "Много деталей: уменьшен area_min")
        else:
            thresh_method = "otsu"
            confidence = 0.8
            explanation = (
                translate(
                    "VisionMessages",
                    "Стандартные фильтры (min={area_min}, max={area_max}), "
                    "threshold={thresh_method}",
                ).format(area_min=area_min, area_max=area_max, thresh_method=thresh_method)
            )

        params = {
            "thresh_method": thresh_method,
            "area_min": area_min,
            "area_max": area_max,
        }

        alternatives = [
            {
                "thresh_method": "otsu",
                "area_min": 100,
                "area_max": int(total_pixels * 0.3),
            },
            {
                "thresh_method": "adaptive",
                "area_min": 50,
                "area_max": 100000,
            },
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )


class MSERHeuristic(BaseHeuristic):
    """Heuristic for MSER."""

    algorithm = "MSER"
    description = "Автоподбор параметров MSER"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        total_pixels = h * w

        if analysis.is_high_contrast:
            delta = 3
            max_variation = 0.2
            confidence = 0.8
            explanation = translate("VisionMessages", "Высокий контраст: низкий delta")
        elif analysis.is_low_light:
            delta = 8
            max_variation = 0.35
            confidence = 0.7
            explanation = translate(
                "VisionMessages",
                "Низкая освещённость: высокий delta, больше max_variation",
            )
        elif analysis.is_noisy:
            delta = 6
            max_variation = 0.3
            confidence = 0.68
            explanation = translate(
                "VisionMessages",
                "Шумное изображение: умеренный delta и max_variation",
            )
        else:
            delta = 5
            max_variation = 0.25
            confidence = 0.75
            explanation = translate("VisionMessages", "Стандартный delta=5")

        min_area = int(max(60, total_pixels * 0.0005))
        max_area = int(min(total_pixels * 0.25, 100000))

        params = {
            "delta": delta,
            "min_area": min_area,
            "max_area": max_area,
            "max_variation": max_variation,
        }

        alternatives = [
            {
                "delta": 5,
                "min_area": 60,
                "max_area": 14400,
                "max_variation": 0.25,
            },
            {
                "delta": 3,
                "min_area": 100,
                "max_area": 50000,
                "max_variation": 0.2,
            },
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
