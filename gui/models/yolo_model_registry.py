"""
YOLO model registry

Contains information about the available YOLOv8 models with their characteristics.
The data is used for display in the UI and for checking that models are present on disk.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from enum import Enum
from screph_process.messages import translate


class ModelType(Enum):
    """YOLO model types."""

    DETECT = "detect"
    SEGMENT = "segment"
    POSE = "pose"


class ModelSpeed(Enum):
    """Model inference speed."""

    FASTEST = "Самая быстрая"
    FAST = "Быстрая"
    MEDIUM = "Средняя"
    SLOW = "Медленная"
    VERY_SLOW = "Очень медленная"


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
        """Get the model file name with the extension."""
        if self.is_custom and self.custom_path:
            return os.path.basename(self.custom_path)

        if self.model_type == ModelType.SEGMENT and not self.name.endswith("-seg"):
            return f"{self.name}-seg.pt"
        elif self.model_type == ModelType.POSE and not self.name.endswith("-pose"):
            return f"{self.name}-pose.pt"
        else:
            return f"{self.name}.pt"

    def to_dict(self) -> dict:
        """Convert to a dictionary for serialization."""
        return {
            "name": self.name,
            "type": self.model_type.value,
            "size_mb": self.size_mb,
            "ram_mb": self.ram_mb,
            "params": self.params,
            "map50": self.map50,
            "speed": self.speed.value,
            "description": self.description,
            "is_custom": self.is_custom,
            "custom_path": self.custom_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "YoloModelInfo":
        """Create from a dictionary."""
        return cls(
            name=data["name"],
            model_type=ModelType(data["type"]),
            size_mb=data.get("size_mb", 0),
            ram_mb=data.get("ram_mb", 0),
            params=data.get("params", "N/A"),
            map50=data.get("map50", 0),
            speed=ModelSpeed(data.get("speed", "Средняя")),
            description=data.get("description", ""),
            is_custom=data.get("is_custom", False),
            custom_path=data.get("custom_path"),
        )


class YoloModelRegistry:
    """Registry of all available YOLO models."""

    # Standard YOLOv8 models
    DEFAULT_MODELS: Dict[str, dict] = {
        # Detection models
        "yolov8n": {
            "type": "detect",
            "size_mb": 6.3,
            "ram_mb": 150,
            "params": "3.2M",
            "map50": 37.3,
            "speed": "Самая быстрая",
            "description": "Nano — fastest, with the lowest resource usage.",
        },
        "yolov8s": {
            "type": "detect",
            "size_mb": 21.5,
            "ram_mb": 350,
            "params": "11.2M",
            "map50": 44.9,
            "speed": "Быстрая",
            "description": "Small — balances speed and accuracy.",
        },
        "yolov8m": {
            "type": "detect",
            "size_mb": 49.7,
            "ram_mb": 700,
            "params": "25.9M",
            "map50": 50.2,
            "speed": "Средняя",
            "description": "Medium — good accuracy with moderate resource usage.",
        },
        "yolov8l": {
            "type": "detect",
            "size_mb": 87.7,
            "ram_mb": 1100,
            "params": "43.7M",
            "map50": 52.9,
            "speed": "Медленная",
            "description": "Large — high accuracy, requires a GPU.",
        },
        "yolov8x": {
            "type": "detect",
            "size_mb": 136.7,
            "ram_mb": 1700,
            "params": "68.2M",
            "map50": 53.9,
            "speed": "Очень медленная",
            "description": "Extra Large — highest accuracy, requires a powerful GPU.",
        },
        # Segmentation models
        "yolov8n-seg": {
            "type": "segment",
            "size_mb": 7.0,
            "ram_mb": 200,
            "params": "3.4M",
            "map50": 36.7,
            "speed": "Самая быстрая",
            "description": "Nano Seg — fast segmentation.",
        },
        "yolov8s-seg": {
            "type": "segment",
            "size_mb": 23.8,
            "ram_mb": 400,
            "params": "11.8M",
            "map50": 44.6,
            "speed": "Быстрая",
            "description": "Small Seg — balances segmentation speed and accuracy.",
        },
        "yolov8m-seg": {
            "type": "segment",
            "size_mb": 54.8,
            "ram_mb": 800,
            "params": "27.3M",
            "map50": 49.9,
            "speed": "Средняя",
            "description": "Medium Seg — high segmentation accuracy.",
        },
        "yolov8l-seg": {
            "type": "segment",
            "size_mb": 91.9,
            "ram_mb": 1200,
            "params": "46.0M",
            "map50": 52.3,
            "speed": "Медленная",
            "description": "Large Seg — high accuracy, requires a GPU.",
        },
        # Pose models
        "yolov8n-pose": {
            "type": "pose",
            "size_mb": 6.7,
            "ram_mb": 180,
            "params": "3.3M",
            "map50": 50.0,
            "speed": "Самая быстрая",
            "description": "Nano Pose — fast pose estimation.",
        },
        "yolov8s-pose": {
            "type": "pose",
            "size_mb": 23.5,
            "ram_mb": 400,
            "params": "11.6M",
            "map50": 60.0,
            "speed": "Быстрая",
            "description": "Small Pose — good pose estimation accuracy.",
        },
        "yolov8m-pose": {
            "type": "pose",
            "size_mb": 52.4,
            "ram_mb": 750,
            "params": "26.4M",
            "map50": 65.0,
            "speed": "Средняя",
            "description": "Medium Pose — high pose estimation accuracy.",
        },
    }

    def __init__(self):
        self._models: Dict[str, YoloModelInfo] = {}
        self._load_default_models()

    def _load_default_models(self):
        """Load the standard models into the registry."""
        for name, info in self.DEFAULT_MODELS.items():
            self._models[name] = YoloModelInfo(
                name=name,
                model_type=ModelType(info["type"]),
                size_mb=info["size_mb"],
                ram_mb=info["ram_mb"],
                params=info["params"],
                map50=info["map50"],
                speed=ModelSpeed(info["speed"]),
                description=info["description"],
            )

    def get_model(self, name: str) -> Optional[YoloModelInfo]:
        """Get information about a model by name."""
        return self._models.get(name)

    def get_all_models(self) -> List[YoloModelInfo]:
        """Get the list of all models."""
        return list(self._models.values())

    def get_models_by_type(self, model_type: ModelType) -> List[YoloModelInfo]:
        """Get models by type."""
        return [m for m in self._models.values() if m.model_type == model_type]

    def add_custom_model(
        self,
        name: str,
        model_type: ModelType,
        file_path: str,
        size_mb: float = 0,
    ) -> YoloModelInfo:
        """Add a custom model to the registry."""
        model = YoloModelInfo(
            name=name,
            model_type=model_type,
            size_mb=size_mb,
            ram_mb=int(size_mb * 15),  # Approximate estimate
            params="Custom",
            map50=0,
            speed=ModelSpeed.MEDIUM,
            description=translate(
                "ApplicationMessages",
                "Импортированная модель из {basename}",
            ).format(basename=os.path.basename(file_path)),
            is_custom=True,
            custom_path=file_path,
        )
        self._models[name] = model
        return model

    def remove_model(self, name: str) -> bool:
        """Delete a model from the registry (custom only)."""
        model = self._models.get(name)
        if model and model.is_custom:
            del self._models[name]
            return True
        return False

    def check_model_exists(self, name: str, models_dir: str) -> bool:
        """Check whether the model exists on disk."""
        model = self._models.get(name)
        if not model:
            return False

        # If custom — check the path
        if model.is_custom and model.custom_path:
            return os.path.exists(model.custom_path)

        filename = model.filename

        # Check in different places
        paths_to_check = [
            os.path.join(models_dir, filename),
            os.path.join(os.path.expanduser("~/.cache/ultralytics"), filename),
            filename,  # Current directory
        ]

        return any(os.path.exists(path) for path in paths_to_check)

    def get_model_full_path(self, name: str, models_dir: str) -> Optional[str]:
        """Get the full path to the model on disk."""
        model = self._models.get(name)
        if not model:
            return None

        if model.is_custom and model.custom_path:
            if os.path.exists(model.custom_path):
                return os.path.abspath(model.custom_path)
            return None

        filename = model.filename

        paths_to_check = [
            os.path.join(models_dir, filename),
            os.path.join(os.path.expanduser("~/.cache/ultralytics"), filename),
            filename,
        ]

        for path in paths_to_check:
            if os.path.exists(path):
                return os.path.abspath(path)

        return None


# Global registry instance
_registry: Optional[YoloModelRegistry] = None


def get_model_registry() -> YoloModelRegistry:
    """Get the global model registry instance."""
    global _registry
    if _registry is None:
        _registry = YoloModelRegistry()
    return _registry
