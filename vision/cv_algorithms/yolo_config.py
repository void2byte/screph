"""
Конфигурация YOLO для CV Panel.

Предоставляет глобальный доступ к настройкам YOLO через SettingsManager.

Документация: см. vision/cv_algorithms/YOLO_SEGMENTATION.md
"""

import os
import logging
from typing import Optional, Dict, Any
from settings_modules.settings_manager import SettingsManager
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)

class YOLOConfig:
    """Синглтон для получения настроек YOLO."""

    _instance: Optional["YOLOConfig"] = None
    _config: Dict[str, Any] = {}
    _settings_manager: Optional[SettingsManager] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init_settings()
        return cls._instance

    def _init_settings(self):
        self._settings_manager = SettingsManager.instance()

    def reload(self):
        if self._settings_manager:
            self._settings_manager.reload_if_changed()

    @property
    def use_gpu(self) -> bool:
        """Использовать GPU для инференса."""
        if not self._settings_manager:
            return False
        return self._settings_manager.get_setting(
            "yolo.use_gpu", False, expected_type=bool
        )

    @property
    def models_dir(self) -> str:
        """Директория для хранения моделей."""
        if not self._settings_manager:
            return os.fspath(get_runtime_file("ml_models", "yolo"))
        default_dir = os.fspath(get_runtime_file("ml_models", "yolo"))
        return self._settings_manager.get_setting(
            "yolo.models_dir", default_dir, expected_type=str
        )

    @property
    def confidence_threshold(self) -> float:
        """Порог уверенности (0.0-1.0)."""
        if not self._settings_manager:
            return 0.5
        return self._settings_manager.get_setting(
            "yolo.confidence_threshold", 0.5, expected_type=float
        )

    @property
    def nms_threshold(self) -> float:
        """Порог NMS (0.0-1.0)."""
        if not self._settings_manager:
            return 0.45
        return self._settings_manager.get_setting(
            "yolo.nms_threshold", 0.45, expected_type=float
        )

    @property
    def max_detections(self) -> int:
        """Максимальное количество детекций."""
        if not self._settings_manager:
            return 300
        return self._settings_manager.get_setting(
            "yolo.max_detections", 300, expected_type=int
        )

    def get_loaded_model(self, model_type: str = "segment") -> str:
        """
        Получить имя загруженной модели указанного типа.

        Args:
            model_type: Тип модели ('detect', 'segment', 'pose')

        Returns:
            str: Имя модели или дефолтное значение
        """
        if not self._settings_manager:
            defaults = {
                "detect": "yolov8n.pt",
                "segment": "yolov8n-seg.pt",
                "pose": "yolov8n-pose.pt",
            }
            return defaults.get(model_type, "yolov8n.pt")

        key_map = {
            "detect": "yolo.active_detect_model",
            "segment": "yolo.active_segment_model",
            "pose": "yolo.active_pose_model",
        }
        setting_key = key_map.get(model_type, "yolo.active_detect_model")
        name = self._settings_manager.get_setting(setting_key, "", expected_type=str)
        if name:
            if name.endswith(".pt"):
                return name
            if model_type == "segment" and "-seg" not in name:
                return f"{name}-seg.pt"
            if model_type == "pose" and "-pose" not in name:
                return f"{name}-pose.pt"
            return f"{name}.pt"

        # Дефолтные модели
        defaults = {
            "detect": "yolov8n.pt",
            "segment": "yolov8n-seg.pt",
            "pose": "yolov8n-pose.pt",
        }
        return defaults.get(model_type, "yolov8n.pt")

    def get_device(self) -> str:
        """Получить устройство для инференса ('cuda' или 'cpu')."""
        if self.use_gpu:
            try:
                import torch

                if torch.cuda.is_available():
                    return "cuda"
            except ImportError:
                pass
        return "cpu"


def get_yolo_config() -> YOLOConfig:
    """Получить глобальный экземпляр конфигурации YOLO."""
    return YOLOConfig()
