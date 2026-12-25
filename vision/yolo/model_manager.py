"""Local YOLO model storage and explicit file import."""

import logging
import os
from pathlib import Path, PureWindowsPath
import re
import shutil

from .models_registry import YOLO_MODELS_REGISTRY, ModelType
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)
YOLO_MODELS_DIR = os.fspath(get_runtime_file("ml_models", "yolo"))


class YoloModelManager:
    """Manage model files without creating storage during read-only probes."""

    def __init__(self, models_dir: str | None = None):
        self.models_dir = models_dir or YOLO_MODELS_DIR

    @staticmethod
    def normalize_model_name(model_name: str) -> str:
        if not isinstance(model_name, str):
            raise ValueError("Model name must be a string")
        name = model_name.strip()
        if name.lower().endswith(".pt"):
            name = name[:-3]
        if (
            not name
            or name in {".", ".."}
            or name.endswith((".", " "))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or PureWindowsPath(name).is_reserved()
        ):
            raise ValueError(f"Invalid model name: {model_name!r}")
        return name

    @staticmethod
    def _filename(name: str, model_type: str) -> str:
        kind = ModelType(model_type)
        suffix = {ModelType.SEGMENT: "-seg", ModelType.POSE: "-pose"}.get(kind)
        if suffix and "FastSAM" not in name and not name.endswith(suffix):
            name += suffix
        return f"{name}.pt"

    def get_model_filename(self, model_name: str) -> str:
        name = self.normalize_model_name(model_name)
        model_type = YOLO_MODELS_REGISTRY.get(name, {}).get("type", "detect")
        return self._filename(name, model_type)

    def _storage_path(self, filename: str) -> Path:
        root = Path(self.models_dir).expanduser().resolve()
        target = root / filename
        if target.resolve().parent != root:
            raise ValueError(f"Model path escapes storage: {filename!r}")
        return target

    def resolve_model_path(self, model_name: str) -> Path:
        """Return the contained destination, whether or not it exists."""
        return self._storage_path(self.get_model_filename(model_name))

    def check_model_exists(self, model_name: str) -> bool:
        return self.resolve_model_path(model_name).is_file()

    def get_model_path(self, model_name: str) -> str | None:
        path = self.resolve_model_path(model_name)
        return str(path) if path.is_file() else None

    def delete_model(self, model_name: str) -> bool:
        path = self.resolve_model_path(model_name)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except OSError:
            logger.exception("Failed to delete model: %s", path)
            return False
        logger.info("Deleted model: %s", path)
        return True

    def get_downloaded_models(self) -> list[str]:
        return [name for name in YOLO_MODELS_REGISTRY if self.check_model_exists(name)]

    def get_downloaded_models_by_type(self, model_type: str) -> list[str]:
        return [
            name for name, info in YOLO_MODELS_REGISTRY.items()
            if info.get("type") == model_type and self.check_model_exists(name)
        ]

    def import_custom_model(
        self, source_path: str, custom_name: str, *, model_type: str = "detect"
    ) -> str:
        """Copy a model into storage without overwriting an existing file."""
        source = Path(source_path).expanduser().resolve(strict=True)
        name = self.normalize_model_name(custom_name)
        known_type = YOLO_MODELS_REGISTRY.get(name, {}).get("type")
        if known_type is not None and known_type != model_type:
            raise ValueError(f"Model {name!r} is registered as {known_type}")
        target = self._storage_path(self._filename(name, model_type))
        if source == target and source.is_file():
            return str(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        created = False
        try:
            with source.open("rb") as incoming, target.open("xb") as outgoing:
                created = True
                shutil.copyfileobj(incoming, outgoing, length=1024 * 1024)
        except BaseException:
            if created:
                target.unlink(missing_ok=True)
            raise
        logger.info("Imported model: %s", target)
        return str(target)
