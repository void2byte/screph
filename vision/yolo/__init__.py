"""
YOLO model management module.

Contains:
- Model registry
- Download manager
- Path configuration
"""

from .models_registry import (
    YOLO_MODELS_REGISTRY,
    YoloModelInfo,
    ModelType,
    ModelSpeed,
    get_model_info,
    get_models_by_type,
    get_gui_models,
    get_world_models,
)
from .model_manager import (
    YoloModelManager,
    YOLO_MODELS_DIR,
)
from .download_worker import ModelDownloadWorker

__all__ = [
    "YOLO_MODELS_REGISTRY",
    "YoloModelInfo",
    "ModelType",
    "ModelSpeed",
    "get_model_info",
    "get_models_by_type",
    "get_gui_models",
    "get_world_models",
    "YoloModelManager",
    "YOLO_MODELS_DIR",
    "ModelDownloadWorker",
]
