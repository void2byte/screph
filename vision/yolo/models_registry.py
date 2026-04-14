"""
Реестр моделей YOLO.

Содержит информацию о всех доступных моделях YOLO,
их характеристиках и типах.
"""

import os
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class ModelType(Enum):
    """Тип модели YOLO."""

    DETECT = "detect"
    SEGMENT = "segment"
    POSE = "pose"
    CLASSIFY = "classify"
    OBB = "obb"


class ModelSpeed(Enum):
    """Категория скорости модели."""

    FASTEST = "⚡ Fastest"
    FAST = "🚀 Fast"
    BALANCED = "⚖️ Balanced"
    ACCURATE = "🎯 Accurate"
    MOST_ACCURATE = "🏆 Most Accurate"


@dataclass
class YoloModelInfo:
    """Информация о модели YOLO."""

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
        """Получить имя файла модели."""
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
        """Строковое представление типа."""
        return self.model_type.value

    @property
    def speed_str(self) -> str:
        """Строковое представление скорости."""
        return self.speed.value


# Реестр доступных моделей YOLO с характеристиками
YOLO_MODELS_REGISTRY: Dict[str, Dict] = {
    # Detection models
    # Detection models removed per user request
    # Segmentation models
    "yolov8n-seg": {
        "type": "segment",
        "size_mb": 6.9,
        "ram_mb": 320,
        "params": "3.4M",
        "map50": 36.7,
        "speed": "⚡ Fastest",
        "description": "Nano Seg - быстрая сегментация",
    },
    "yolov8s-seg": {
        "type": "segment",
        "size_mb": 23.8,
        "ram_mb": 576,
        "params": "11.8M",
        "map50": 44.6,
        "speed": "🚀 Fast",
        "description": "Small Seg - быстрая, хороший баланс",
    },
    "yolov8m-seg": {
        "type": "segment",
        "size_mb": 54.8,
        "ram_mb": 1152,
        "params": "27.3M",
        "map50": 49.9,
        "speed": "⚖️ Balanced",
        "description": "Medium Seg - сбалансированная",
    },
    "yolov8l-seg": {
        "type": "segment",
        "size_mb": 91.9,
        "ram_mb": 1728,
        "params": "46.0M",
        "map50": 52.3,
        "speed": "🎯 Accurate",
        "description": "Large Seg - высокая точность",
    },
    "yolov8x-seg": {
        "type": "segment",
        "size_mb": 143.3,
        "ram_mb": 2304,
        "params": "71.8M",
        "map50": 53.4,
        "speed": "🏆 Most Accurate",
        "description": "Extra Large Seg - максимальная точность",
    },
    # Pose estimation models
    "yolov8n-pose": {
        "type": "pose",
        "size_mb": 6.7,
        "ram_mb": 304,
        "params": "3.3M",
        "map50": 50.4,
        "speed": "⚡ Fastest",
        "description": "Nano Pose - быстрая оценка позы",
    },
    "yolov8s-pose": {
        "type": "pose",
        "size_mb": 23.5,
        "ram_mb": 544,
        "params": "11.6M",
        "map50": 60.0,
        "speed": "🚀 Fast",
        "description": "Small Pose - быстрая, хороший баланс",
    },
    "yolov8m-pose": {
        "type": "pose",
        "size_mb": 53.6,
        "ram_mb": 1088,
        "params": "26.4M",
        "map50": 65.0,
        "speed": "⚖️ Balanced",
        "description": "Medium Pose - сбалансированная",
    },
    "yolov8l-pose": {
        "type": "pose",
        "size_mb": 89.6,
        "ram_mb": 1600,
        "params": "44.4M",
        "map50": 67.6,
        "speed": "🎯 Accurate",
        "description": "Large Pose - высокая точность",
    },
    "yolov8x-pose": {
        "type": "pose",
        "size_mb": 139.4,
        "ram_mb": 2176,
        "params": "69.4M",
        "map50": 69.2,
        "speed": "🏆 Most Accurate",
        "description": "Extra Large Pose - максимальная точность",
    },
    # ============== GUI / UI Detection Models ==============
    # Специализированные модели для распознавания элементов интерфейса
    # YOLOv11 World models (zero-shot detection)
    # YOLO World Segmentation (Zero-Shot)
    # FastSAM (Segment Anything) - Реальный Zero-Shot Segmentation
    "FastSAM-s": {
        "type": "segment",
        "size_mb": 23.8,  # Приблизительно
        "ram_mb": 600,
        "params": "11.8M",  # Приблизительно
        "map50": 45.0,
        "speed": "🚀 Fast",
        "description": "🖼️ FastSAM Small - сегментация 'всего' по тексту",
        "category": "gui",
        "special": "fastsam",
        "detailed_info": """🔹 FastSAM Small (Segment Anything)

🌍 ОПИСАНИЕ:
Модель на базе YOLOv8-seg, обученная на наборе данных Segment Anything-1B.
Позволяет сегментировать любые объекты на изображении, а затем фильтровать их по текстовому описанию.
Это единственное рабочее решение для Zero-Shot сегментации в рамках Ultralytics на данный момент.

📊 ХАРАКТЕРИСТИКИ:
• Размер: ~24 MB
• Быстрая работа в реальном времени

🎯 ПРИМЕНЕНИЕ:
• Сегментация любых объектов без обучения
• Использование текстовых промптов ("button", "face", "car")

✅ ПРЕИМУЩЕСТВА:
• Работает там, где обычный YOLO не обучен
• Высокая скорость по сравнению с оригинальным SAM

⚠️ ОГРАНИЧЕНИЯ:
• Может быть менее точным, чем специализированные модели
• Текстовый поиск работает поверх уже выделенных сегментов

💡 РЕКОМЕНДАЦИИ:
Используйте для поиска нестандартных объектов, которых нет в COCO.""",
    },
    "FastSAM-x": {
        "type": "segment",
        "size_mb": 138.0,
        "ram_mb": 2000,
        "params": "68.0M",
        "map50": 55.0,
        "speed": "🏆 Most Accurate",
        "description": "🖼️ FastSAM Extra Large - высокоточная сегментация",
        "category": "gui",
        "special": "fastsam",
        "detailed_info": """🔹 FastSAM Extra Large

🌍 ОПИСАНИЕ:
Самая мощная версия FastSAM. Обеспечивает максимальное качество масок.

📊 ХАРАКТЕРИСТИКИ:
• Размер: ~140 MB
• Требует мощный GPU

🎯 ПРИМЕНЕНИЕ:
• Точная сегментация мелких деталей
• Сложные сцены

✅ ПРЕИМУЩЕСТВА:
• Лучшее качество границ

⚠️ ОГРАНИЧЕНИЯ:
• Медленная работа

💡 РЕКОМЕНДАЦИИ:
Выбирайте для задач, требующих pixel-perfect точности.""",
    },
    # YOLOv11 Segmentation
    "yolo11n-seg": {
        "type": "segment",
        "size_mb": 5.9,
        "ram_mb": 288,
        "params": "2.9M",
        "map50": 38.9,
        "speed": "⚡ Fastest",
        "description": "YOLOv11 Nano Seg - быстрая сегментация нового поколения",
    },
    "yolo11s-seg": {
        "type": "segment",
        "size_mb": 19.8,
        "ram_mb": 512,
        "params": "10.1M",
        "map50": 46.6,
        "speed": "🚀 Fast",
        "description": "YOLOv11 Small Seg - сегментация нового поколения",
    },
    "yolo11m-seg": {
        "type": "segment",
        "size_mb": 41.6,
        "ram_mb": 1024,
        "params": "22.0M",
        "map50": 51.5,
        "speed": "⚖️ Balanced",
        "description": "YOLOv11 Medium Seg - сбалансированная сегментация",
    },
}


def get_model_info(name: str) -> Optional[YoloModelInfo]:
    """Получить информацию о модели по имени.

    Args:
        name: Имя модели (например 'yolov8n' или 'yolov8n-seg')

    Returns:
        YoloModelInfo или None если модель не найдена
    """
    if name not in YOLO_MODELS_REGISTRY:
        return None

    info = YOLO_MODELS_REGISTRY[name]

    # Определяем тип модели
    type_str = info.get("type", "detect")
    try:
        model_type = ModelType(type_str)
    except ValueError:
        model_type = ModelType.DETECT

    # Определяем скорость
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
    """Получить список моделей указанного типа.

    Args:
        model_type: Тип модели

    Returns:
        Список моделей
    """
    result = []
    for name, info in YOLO_MODELS_REGISTRY.items():
        if info.get("type") == model_type.value:
            model_info = get_model_info(name)
            if model_info:
                result.append(model_info)
    return result


def get_gui_models() -> List[str]:
    """Получить список моделей, рекомендованных для GUI детекции.

    Returns:
        Список имён моделей для работы с UI/GUI элементами
    """
    gui_models = []
    for name, info in YOLO_MODELS_REGISTRY.items():
        # Модели с категорией GUI или World модели
        if info.get("category") == "gui" or info.get("special") == "world":
            gui_models.append(name)
    return gui_models


def get_world_models() -> List[str]:
    """Получить список YOLO World моделей для zero-shot детекции.

    YOLO World позволяет детектировать объекты по текстовому описанию
    без дополнительного обучения.

    Returns:
        Список имён World моделей
    """
    world_models = []
    for name, info in YOLO_MODELS_REGISTRY.items():
        if info.get("special") == "world":
            world_models.append(name)
    return world_models
