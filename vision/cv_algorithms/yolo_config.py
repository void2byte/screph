"""
YOLO configuration for the processing workspace.

Provides global access to YOLO settings through SettingsManager.

Documentation: see vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

import logging
from typing import Optional, Dict, Any

from vision.model_settings_access import (
    YoloRuntimeSettings,
    load_yolo_runtime_settings,
)

logger = logging.getLogger(__name__)

_settings_manager_backend = None


def configure_yolo_settings_manager(settings_manager) -> None:
    global _settings_manager_backend
    _settings_manager_backend = settings_manager
    if YOLOConfig._instance is not None:
        YOLOConfig._instance.set_settings_manager(settings_manager)


class YOLOConfig:
    """Singleton for getting YOLO settings."""

    _instance: Optional["YOLOConfig"] = None
    _config: Dict[str, Any] = {}
    _settings_manager = None

    def __new__(cls, settings_manager=None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance.set_settings_manager(
                settings_manager or _settings_manager_backend
            )
        elif settings_manager is not None:
            cls._instance.set_settings_manager(settings_manager)
        return cls._instance

    def set_settings_manager(self, settings_manager) -> None:
        self._settings_manager = settings_manager

    def reload(self):
        if self._settings_manager:
            self._settings_manager.reload_if_changed()

    def _runtime_settings(self) -> YoloRuntimeSettings:
        return load_yolo_runtime_settings(
            self._settings_manager,
            context="YOLOConfig",
            report_missing_backend=True,
        )

    @property
    def use_gpu(self) -> bool:
        """Use the GPU for inference."""
        return self._runtime_settings().use_gpu

    @property
    def models_dir(self) -> str:
        """Directory for storing models."""
        return self._runtime_settings().models_dir

    @property
    def confidence_threshold(self) -> float:
        """Confidence threshold (0.0-1.0)."""
        return self._runtime_settings().confidence_threshold

    @property
    def nms_threshold(self) -> float:
        """NMS threshold (0.0-1.0)."""
        return self._runtime_settings().nms_threshold

    @property
    def max_detections(self) -> int:
        """Maximum number of detections."""
        return self._runtime_settings().max_detections

    def get_loaded_model(self, model_type: str = "segment") -> str:
        """
        Get the name of the loaded model of the given type.

        Args:
            model_type: Model type ('detect', 'segment', 'pose')

        Returns:
            str: Model name or the default value
        """
        return self._runtime_settings().get_loaded_model(model_type)

    def get_device(self) -> str:
        """Get the inference device ('cuda' or 'cpu')."""
        if self.use_gpu:
            try:
                import torch

                if torch.cuda.is_available():
                    return "cuda"
            except ImportError:
                pass
        return "cpu"


def get_yolo_config(settings_manager=None) -> YOLOConfig:
    """Get the global YOLO configuration instance."""
    return YOLOConfig(settings_manager=settings_manager)
