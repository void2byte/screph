"""
Heuristics for auto-tuning CV algorithm parameters.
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
from .preprocess import (
    BrightnessContrastPreprocessHeuristic,
    ClahePreprocessHeuristic,
    CropPadPreprocessHeuristic,
    DeskewPreprocessHeuristic,
    GammaPreprocessHeuristic,
    GaussianBlurPreprocessHeuristic,
    GrayscalePreprocessHeuristic,
    MedianBlurPreprocessHeuristic,
    ResizePreprocessHeuristic,
    RotatePreprocessHeuristic,
)


def get_all_heuristics():
    """Returns all available heuristics."""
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
        GrayscalePreprocessHeuristic(),
        BrightnessContrastPreprocessHeuristic(),
        GammaPreprocessHeuristic(),
        GaussianBlurPreprocessHeuristic(),
        MedianBlurPreprocessHeuristic(),
        ClahePreprocessHeuristic(),
        ResizePreprocessHeuristic(),
        CropPadPreprocessHeuristic(),
        RotatePreprocessHeuristic(),
        DeskewPreprocessHeuristic(),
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
    "GrayscalePreprocessHeuristic",
    "BrightnessContrastPreprocessHeuristic",
    "GammaPreprocessHeuristic",
    "GaussianBlurPreprocessHeuristic",
    "MedianBlurPreprocessHeuristic",
    "ClahePreprocessHeuristic",
    "ResizePreprocessHeuristic",
    "CropPadPreprocessHeuristic",
    "RotatePreprocessHeuristic",
    "DeskewPreprocessHeuristic",
]
