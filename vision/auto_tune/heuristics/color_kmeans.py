"""
Heuristics for the Color-KMeans algorithm.
"""

import cv2
import numpy as np

from ..base import BaseHeuristic, HeuristicResult, ImageAnalysis
from screph_process.messages import translate


class ColorKMeansHeuristic(BaseHeuristic):
    """Heuristic for K-Means color clustering."""

    algorithm = "Color-KMeans"
    description = "Choose the number of clusters K"

    def analyze(self, image: np.ndarray, analysis: ImageAnalysis) -> HeuristicResult:
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        hue_channel = hsv[:, :, 0].flatten()

        hist, _ = np.histogram(hue_channel, bins=18, range=(0, 180))
        significant_bins = np.sum(hist > len(hue_channel) * 0.02)

        if analysis.is_colorful:
            k = min(8, max(3, significant_bins))
            confidence = 0.8
            explanation = (
                translate(
                    "VisionMessages",
                    "Цветное изображение: K={k} (найдено {significant_bins} значимых Hue "
                    "бинов)",
                ).format(k=k, significant_bins=significant_bins)
            )
        elif analysis.color_variance > 5000:
            k = min(6, max(3, significant_bins - 1))
            confidence = 0.75
            explanation = translate("VisionMessages", "Высокая вариация цветов: K={k}").format(k=k)
        else:
            k = max(2, min(4, significant_bins))
            confidence = 0.7
            explanation = translate(
                "VisionMessages",
                "Низкое цветовое разнообразие: K={k}",
            ).format(k=k)

        total_pixels = analysis.width * analysis.height
        if total_pixels < 10000:
            k = max(2, k - 1)
            explanation += translate("VisionMessages", "; уменьшено для маленького изображения")

        space = "HSV" if analysis.is_colorful or analysis.saturation_mean > 60 else "BGR"
        pick = (
            "largest"
            if analysis.is_colorful and analysis.edge_density < 0.12
            else "center"
        )
        explanation += f"; space={space}, pick={pick}"

        params = {
            "k": k,
            "space": space,
            "pick": pick,
        }

        alternatives = [
            {"k": max(2, k - 1), "space": space, "pick": pick},
            {"k": min(10, k + 1), "space": space, "pick": pick},
            {"k": 3, "space": "HSV", "pick": "center"},
        ]

        return HeuristicResult(
            params=params,
            confidence=confidence,
            explanation=explanation,
            alternatives=alternatives,
        )
