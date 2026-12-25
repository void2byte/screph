"""
Module for automatic tuning of CV algorithm parameters.

Architecture:
- base.py: Base class and interfaces for heuristics
- heuristics/: Heuristics for each algorithm
- analyzers/: Image analyzers (histogram, color, texture)
- llm_bridge/: LLM integration (for future extension)
- config.py: Configuration and heuristic settings

Usage:
    from vision.auto_tune import AutoTuner

    tuner = AutoTuner()
    params = tuner.suggest_params(image, algorithm="Edges")
"""

from .base import (
    AutoTuner,
    HeuristicResult,
    ImageAnalysis,
    PipelineStepSuggestion,
    PipelineSuggestion,
)
from .config import AutoTuneConfig

__all__ = [
    "AutoTuner",
    "HeuristicResult",
    "ImageAnalysis",
    "PipelineStepSuggestion",
    "PipelineSuggestion",
    "AutoTuneConfig",
]
