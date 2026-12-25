"""
Image processing module.

Contains CV algorithms and their coordination.
"""

from .algorithms_runner import run_explicit_mode_frame, run_mode_frame
from .image_processor import ImageProcessor
from .algorithm_comparison import (
    ComparisonDialog,
    AlgorithmComparisonRunner,
    ComparisonResult,
    open_comparison_dialog,
)

__all__ = [
    "run_mode_frame",
    "run_explicit_mode_frame",
    "ImageProcessor",
    "ComparisonDialog",
    "AlgorithmComparisonRunner",
    "ComparisonResult",
    "open_comparison_dialog",
]
