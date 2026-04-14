"""
Модели данных для GUI модулей.
"""

from .yolo_model_registry import (
    ModelType,
    ModelSpeed,
    YoloModelInfo,
    YoloModelRegistry,
    get_model_registry,
)

__all__ = [
    "ModelType",
    "ModelSpeed",
    "YoloModelInfo",
    "YoloModelRegistry",
    "get_model_registry",
]
