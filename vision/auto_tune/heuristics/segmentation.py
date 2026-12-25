"""
Heuristics for segmentation algorithms (GrabCut, Watershed).
"""

import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class GrabCutHeuristic(BaseHeuristic):
    """Heuristic for GrabCut."""

    algorithm = "Seg-GrabCut"
    description = "Автоподбор итераций и стартового отступа GrabCut"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        h, w = image.shape[:2]
        total_pixels = h * w

        if analysis.is_colorful and analysis.color_variance > 3000:
            iterations = 7
            rect_margin_pct = 12.0
            confidence = 0.7
            explanation = (
                translate(
                    "VisionMessages",
                    "Сложное цветное изображение: 7 итераций, увеличенный отступ",
                )
            )
        elif total_pixels > 500000:
            iterations = 3
            rect_margin_pct = 8.0
            confidence = 0.75
            explanation = (
                translate(
                    "VisionMessages",
                    "Большое изображение: 3 итерации для скорости, уменьшенный отступ",
                )
            )
        elif analysis.is_high_contrast:
            iterations = 3
            rect_margin_pct = 8.0
            confidence = 0.8
            explanation = (
                translate(
                    "VisionMessages",
                    "Высокий контраст: 3 итерации достаточно, уменьшенный отступ",
                )
            )
        else:
            iterations = 5
            rect_margin_pct = 10.0
            confidence = 0.75
            explanation = translate(
                "VisionMessages",
                "Стандартное значение: 5 итераций, отступ 10%",
            )

        params = {
            "iterations": iterations,
            "rect_margin_pct": rect_margin_pct,
        }

        alternatives = [
            {"iterations": 3, "rect_margin_pct": 8.0},
            {"iterations": 5, "rect_margin_pct": 10.0},
            {"iterations": 10, "rect_margin_pct": 12.0},
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )


class WatershedHeuristic(BaseHeuristic):
    """Heuristic for Watershed."""

    algorithm = "Seg-Watershed"
    description = "Автоподбор параметров Watershed"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        if analysis.is_noisy:
            blur_k = 7
            opening_iterations = 2
            background_iterations = 3
            foreground_ratio = 0.5
            confidence = 0.7
            explanation = translate(
                "VisionMessages",
                "Шумное изображение: усилены сглаживание и морфология",
            )
        elif analysis.edge_density > 0.1:
            blur_k = 3
            opening_iterations = 1
            background_iterations = 2
            foreground_ratio = 0.35
            confidence = 0.75
            explanation = (
                translate(
                    "VisionMessages",
                    "Много деталей: минимальное сглаживание, уменьшен foreground ratio",
                )
            )
        else:
            blur_k = 5
            opening_iterations = 1
            background_iterations = 2
            foreground_ratio = 0.4
            confidence = 0.8
            explanation = translate("VisionMessages", "Стандартное начальное приближение Watershed")

        params = {
            "blur_k": blur_k,
            "opening_iterations": opening_iterations,
            "background_iterations": background_iterations,
            "foreground_ratio": foreground_ratio,
            "invert": False,
        }

        alternatives = [
            {
                "blur_k": 3,
                "opening_iterations": 1,
                "background_iterations": 2,
                "foreground_ratio": 0.35,
                "invert": False,
            },
            {
                "blur_k": 7,
                "opening_iterations": 2,
                "background_iterations": 3,
                "foreground_ratio": 0.5,
                "invert": False,
            },
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
