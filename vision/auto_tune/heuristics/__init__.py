"""
Эвристики для автоподбора параметров CV алгоритмов.
"""

from .edges import EdgesHeuristic
from .color import ColorHeuristic
from .color_kmeans import ColorKMeansHeuristic
from .hough import HoughLinesHeuristic, HoughCirclesHeuristic
from .segmentation import GrabCutHeuristic, WatershedHeuristic
from .components import ConnectedComponentsHeuristic, MSERHeuristic
from .contours import ContoursHeuristic
from .text_detection import TextDetectionHeuristic
from .text_ocr import TextOCRHeuristic


def get_all_heuristics():
    """Возвращает все доступные эвристики."""
    return [
        EdgesHeuristic(),
        ColorHeuristic(),
        ColorKMeansHeuristic(),
        HoughLinesHeuristic(),
        HoughCirclesHeuristic(),
        GrabCutHeuristic(),
        WatershedHeuristic(),
        ConnectedComponentsHeuristic(),
        MSERHeuristic(),
        ContoursHeuristic(),
        TextDetectionHeuristic(),
        TextOCRHeuristic(),
    ]


__all__ = [
    "get_all_heuristics",
    "EdgesHeuristic",
    "ColorHeuristic",
    "ColorKMeansHeuristic",
    "HoughLinesHeuristic",
    "HoughCirclesHeuristic",
    "GrabCutHeuristic",
    "WatershedHeuristic",
    "ConnectedComponentsHeuristic",
    "MSERHeuristic",
    "ContoursHeuristic",
    "TextDetectionHeuristic",
    "TextOCRHeuristic",
]
