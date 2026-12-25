"""
YOLO model registry.

Contains information about all available YOLO models,
their characteristics and types.
"""

import os
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional
from screph_process.messages import QT_TRANSLATE_NOOP

logger = logging.getLogger(__name__)


class ModelType(Enum):
    """YOLO model type."""

    DETECT = "detect"
    SEGMENT = "segment"
    POSE = "pose"
    CLASSIFY = "classify"
    OBB = "obb"


class ModelSpeed(Enum):
    """Model speed category."""

    FASTEST = "⚡ Fastest"
    FAST = "🚀 Fast"
    BALANCED = "⚖️ Balanced"
    ACCURATE = "🎯 Accurate"
    MOST_ACCURATE = "🏆 Most Accurate"


@dataclass
class YoloModelInfo:
    """Information about a YOLO model."""

    name: str
    model_type: ModelType
    size_mb: float
    ram_mb: int
    params: str
    map50: float
    speed: ModelSpeed
    description: str
    is_custom: bool = False
    custom_path: Optional[str] = None

    @property
    def filename(self) -> str:
        """Get the model file name."""
        if self.is_custom and self.custom_path:
            return os.path.basename(self.custom_path)

        if "FastSAM" in self.name:
            return f"{self.name}.pt"

        if self.model_type == ModelType.SEGMENT:
            if "-seg" not in self.name:
                return f"{self.name}-seg.pt"
        elif self.model_type == ModelType.POSE:
            if "-pose" not in self.name:
                return f"{self.name}-pose.pt"

        return f"{self.name}.pt"

    @property
    def type_str(self) -> str:
        """String representation of the type."""
        return self.model_type.value

    @property
    def speed_str(self) -> str:
        """String representation of the speed."""
        return self.speed.value


# Registry of available YOLO models with their characteristics
YOLO_MODELS_REGISTRY: Dict[str, Dict] = {
    # Segmentation models
    "yolov8n-seg": {
        "type": "segment",
        "size_mb": 6.9,
        "ram_mb": 320,
        "params": "3.4M",
        "map50": 36.7,
        "speed": "⚡ Fastest",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Nano Seg - быстрая сегментация"),
    },
    "yolov8s-seg": {
        "type": "segment",
        "size_mb": 23.8,
        "ram_mb": 576,
        "params": "11.8M",
        "map50": 44.6,
        "speed": "🚀 Fast",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Small Seg - быстрая, хороший баланс"),
    },
    "yolov8m-seg": {
        "type": "segment",
        "size_mb": 54.8,
        "ram_mb": 1152,
        "params": "27.3M",
        "map50": 49.9,
        "speed": "⚖️ Balanced",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Medium Seg - сбалансированная"),
    },
    "yolov8l-seg": {
        "type": "segment",
        "size_mb": 91.9,
        "ram_mb": 1728,
        "params": "46.0M",
        "map50": 52.3,
        "speed": "🎯 Accurate",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Large Seg - высокая точность"),
    },
    "yolov8x-seg": {
        "type": "segment",
        "size_mb": 143.3,
        "ram_mb": 2304,
        "params": "71.8M",
        "map50": 53.4,
        "speed": "🏆 Most Accurate",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "Extra Large Seg - максимальная точность",
        ),
    },
    # Pose estimation models
    "yolov8n-pose": {
        "type": "pose",
        "size_mb": 6.7,
        "ram_mb": 304,
        "params": "3.3M",
        "map50": 50.4,
        "speed": "⚡ Fastest",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Nano Pose - быстрая оценка позы"),
    },
    "yolov8s-pose": {
        "type": "pose",
        "size_mb": 23.5,
        "ram_mb": 544,
        "params": "11.6M",
        "map50": 60.0,
        "speed": "🚀 Fast",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Small Pose - быстрая, хороший баланс"),
    },
    "yolov8m-pose": {
        "type": "pose",
        "size_mb": 53.6,
        "ram_mb": 1088,
        "params": "26.4M",
        "map50": 65.0,
        "speed": "⚖️ Balanced",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Medium Pose - сбалансированная"),
    },
    "yolov8l-pose": {
        "type": "pose",
        "size_mb": 89.6,
        "ram_mb": 1600,
        "params": "44.4M",
        "map50": 67.6,
        "speed": "🎯 Accurate",
        "description": QT_TRANSLATE_NOOP("VisionMessages", "Large Pose - высокая точность"),
    },
    "yolov8x-pose": {
        "type": "pose",
        "size_mb": 139.4,
        "ram_mb": 2176,
        "params": "69.4M",
        "map50": 69.2,
        "speed": "🏆 Most Accurate",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "Extra Large Pose - максимальная точность",
        ),
    },
    # ============== GUI / UI Detection Models ==============
    # Specialized models for recognizing interface elements
    # YOLOv11 World models (zero-shot detection)
    # YOLO World Segmentation (Zero-Shot)
    # FastSAM (Segment Anything) - Real Zero-Shot Segmentation
    "FastSAM-s": {
        "type": "segment",
        "size_mb": 23.8,  # Approximately
        "ram_mb": 600,
        "params": "11.8M",  # Approximately
        "map50": 45.0,
        "speed": "🚀 Fast",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "🖼️ FastSAM Small - сегментация 'всего' по тексту",
        ),
        "category": "gui",
        "special": "fastsam",
        "detailed_info": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "🔹 FastSAM Small (Segment Anything)\n\n"
            "🌍 ОПИСАНИЕ:\n"
            "Модель на базе YOLOv8-seg, обученная на наборе данных Segment Anything-1B.\n"
            "Позволяет сегментировать любые объекты на изображении, а затем фильтровать их "
            "по текстовому описанию.\n"
            "Это единственное рабочее решение для Zero-Shot сегментации в рамках "
            "Ultralytics на данный момент.\n\n"
            "📊 ХАРАКТЕРИСТИКИ:\n"
            "• Размер: ~24 MB\n"
            "• Быстрая работа в реальном времени\n\n"
            "🎯 ПРИМЕНЕНИЕ:\n"
            "• Сегментация любых объектов без обучения\n"
            "• Использование текстовых промптов (\"button\", \"face\", \"car\")\n\n"
            "✅ ПРЕИМУЩЕСТВА:\n"
            "• Работает там, где обычный YOLO не обучен\n"
            "• Высокая скорость по сравнению с оригинальным SAM\n\n"
            "⚠️ ОГРАНИЧЕНИЯ:\n"
            "• Может быть менее точным, чем специализированные модели\n"
            "• Текстовый поиск работает поверх уже выделенных сегментов\n\n"
            "💡 РЕКОМЕНДАЦИИ:\n"
            "Используйте для поиска нестандартных объектов, которых нет в COCO.",
        ),
    },
    "FastSAM-x": {
        "type": "segment",
        "size_mb": 138.0,
        "ram_mb": 2000,
        "params": "68.0M",
        "map50": 55.0,
        "speed": "🏆 Most Accurate",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "🖼️ FastSAM Extra Large - высокоточная сегментация",
        ),
        "category": "gui",
        "special": "fastsam",
        "detailed_info": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "🔹 FastSAM Extra Large\n\n"
            "🌍 ОПИСАНИЕ:\n"
            "Самая мощная версия FastSAM. Обеспечивает максимальное качество масок.\n\n"
            "📊 ХАРАКТЕРИСТИКИ:\n"
            "• Размер: ~140 MB\n"
            "• Требует мощный GPU\n\n"
            "🎯 ПРИМЕНЕНИЕ:\n"
            "• Точная сегментация мелких деталей\n"
            "• Сложные сцены\n\n"
            "✅ ПРЕИМУЩЕСТВА:\n"
            "• Лучшее качество границ\n\n"
            "⚠️ ОГРАНИЧЕНИЯ:\n"
            "• Медленная работа\n\n"
            "💡 РЕКОМЕНДАЦИИ:\n"
            "Выбирайте для задач, требующих pixel-perfect точности.",
        ),
    },
    # YOLOv11 Segmentation
    "yolo11n-seg": {
        "type": "segment",
        "size_mb": 5.9,
        "ram_mb": 288,
        "params": "2.9M",
        "map50": 38.9,
        "speed": "⚡ Fastest",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "YOLOv11 Nano Seg - быстрая сегментация нового поколения",
        ),
    },
    "yolo11s-seg": {
        "type": "segment",
        "size_mb": 19.8,
        "ram_mb": 512,
        "params": "10.1M",
        "map50": 46.6,
        "speed": "🚀 Fast",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "YOLOv11 Small Seg - сегментация нового поколения",
        ),
    },
    "yolo11m-seg": {
        "type": "segment",
        "size_mb": 41.6,
        "ram_mb": 1024,
        "params": "22.0M",
        "map50": 51.5,
        "speed": "⚖️ Balanced",
        "description": QT_TRANSLATE_NOOP(
            "VisionMessages",
            "YOLOv11 Medium Seg - сбалансированная сегментация",
        ),
    },
}


def get_model_info(name: str) -> Optional[YoloModelInfo]:
    """Get information about a model by name.

    Args:
        name: Model name (for example 'yolov8n' or 'yolov8n-seg')

    Returns:
        YoloModelInfo or None if the model is not found
    """
    if name not in YOLO_MODELS_REGISTRY:
        return None

    info = YOLO_MODELS_REGISTRY[name]

    # Determine the model type
    type_str = info.get("type", "detect")
    try:
        model_type = ModelType(type_str)
    except ValueError:
        model_type = ModelType.DETECT

    # Determine the speed
    speed_str = info.get("speed", "⚖️ Balanced")
    speed_map = {
        "⚡ Fastest": ModelSpeed.FASTEST,
        "🚀 Fast": ModelSpeed.FAST,
        "⚖️ Balanced": ModelSpeed.BALANCED,
        "🎯 Accurate": ModelSpeed.ACCURATE,
        "🏆 Most Accurate": ModelSpeed.MOST_ACCURATE,
    }
    speed = speed_map.get(speed_str, ModelSpeed.BALANCED)

    return YoloModelInfo(
        name=name,
        model_type=model_type,
        size_mb=info.get("size_mb", 0),
        ram_mb=info.get("ram_mb", 0),
        params=info.get("params", ""),
        map50=info.get("map50", 0),
        speed=speed,
        description=info.get("description", ""),
    )


def get_models_by_type(model_type: ModelType) -> List[YoloModelInfo]:
    """Get the list of models of the given type.

    Args:
        model_type: Model type

    Returns:
        List of models
    """
    result = []
    for name, info in YOLO_MODELS_REGISTRY.items():
        if info.get("type") == model_type.value:
            model_info = get_model_info(name)
            if model_info:
                result.append(model_info)
    return result


def get_gui_models() -> List[str]:
    """Get the list of models recommended for GUI detection.

    Returns:
        List of model names for working with UI/GUI elements
    """
    gui_models = []
    for name, info in YOLO_MODELS_REGISTRY.items():
        # Models with the GUI category or World models
        if info.get("category") == "gui" or info.get("special") == "world":
            gui_models.append(name)
    return gui_models


def get_world_models() -> List[str]:
    """Get the list of YOLO World models for zero-shot detection.

    YOLO World can detect objects from a text description
    without additional training.

    Returns:
        List of World model names
    """
    world_models = []
    for name, info in YOLO_MODELS_REGISTRY.items():
        if info.get("special") == "world":
            world_models.append(name)
    return world_models
