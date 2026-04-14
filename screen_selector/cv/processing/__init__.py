"""
Модуль обработки изображений.

Содержит алгоритмы CV и их координацию.
"""

from .algorithms_runner import run_mode_frame
from .image_processor import ImageProcessor
from .algorithm_comparison import (
    ComparisonDialog,
    AlgorithmComparisonRunner,
    ComparisonResult,
    open_comparison_dialog,
)

__all__ = [
    "run_mode_frame",
    "ImageProcessor",
    "ComparisonDialog",
    "AlgorithmComparisonRunner",
    "ComparisonResult",
    "open_comparison_dialog",
]
