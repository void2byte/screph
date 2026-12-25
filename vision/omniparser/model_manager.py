"""
OmniParser model manager.

Manages downloading, checking and deleting OmniParser models.
Models are stored in ml_models/omniparser
"""

import os
import shutil
import logging
import threading
import uuid
from pathlib import Path
from typing import List, Optional, Dict, Tuple

from utils.app_paths import get_runtime_file
from vision.model_paths import contained_model_path

from .models_registry import (
    OMNIPARSER_MODELS,
    OmniParserModel,
    ModelComponent,
    get_model_info,
    get_recommended_models,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OMNIPARSER_MODELS_DIR = os.fspath(get_runtime_file("ml_models", "omniparser"))
_STORAGE_LOCK = threading.RLock()

class OmniParserModelManager:
    """Manager for OmniParser models."""

    def __init__(self, models_dir: Optional[str] = None):
        """
        Args:
            models_dir: Directory for models. Defaults to OMNIPARSER_MODELS_DIR.
        """
        self.models_dir = models_dir or OMNIPARSER_MODELS_DIR

    def get_model_folder(self, model_key: str) -> str:
        """
        Get the path to the model folder.

        Args:
            model_key: Model key from the registry

        Returns:
            Path to the model folder
        """
        model_info = get_model_info(model_key)
        if model_info is None:
            raise ValueError(translate(
                "VisionMessages",
                "Неизвестная модель: {model_key}",
            ).format(model_key=model_key))
        
        # Use the component as the folder name (icon_detect or icon_caption)
        target = contained_model_path(Path(self.models_dir), model_info.folder_name)
        if target.resolve() != target:
            raise ValueError(f"Model directory must not redirect storage: {target}")
        return str(target)

    def check_model_exists(self, model_key: str) -> bool:
        """
        Check whether a model exists on disk.

        Args:
            model_key: Model key from the registry

        Returns:
            True if all model files are found
        """
        model_info = get_model_info(model_key)
        if model_info is None:
            return False
        
        model_folder = self.get_model_folder(model_key)
        
        # Check that all the required files are present
        for local_relative_path in model_info.required_local_files:
            filepath = contained_model_path(Path(model_folder), local_relative_path)
            if not filepath.is_file() or filepath.stat().st_size == 0:
                return False
        
        return True

    def get_model_path(self, model_key: str) -> Optional[str]:
        """
        Get the path to the model folder if it exists.

        Args:
            model_key: Model key from the registry

        Returns:
            Path to the folder or None if the model is not found
        """
        if self.check_model_exists(model_key):
            return self.get_model_folder(model_key)
        return None

    def get_icon_detect_path(self) -> Optional[str]:
        """
        Get the path to the icon_detect model (recommended version).

        Returns:
            Path to the model folder or None
        """
        recommended = get_recommended_models()
        return self.get_model_path(recommended["icon_detect"])

    def get_icon_caption_path(self) -> Optional[str]:
        """
        Get the path to the icon_caption model (recommended version).

        Returns:
            Path to the model folder or None
        """
        recommended = get_recommended_models()
        return self.get_model_path(recommended["icon_caption"])

    def get_downloaded_models(self) -> List[str]:
        """
        Get the list of downloaded models.

        Returns:
            List of keys of downloaded models
        """
        downloaded = []
        for key in OMNIPARSER_MODELS:
            if self.check_model_exists(key):
                downloaded.append(key)
        return downloaded

    def get_models_status(self) -> Dict[str, bool]:
        """
        Get the status of all models.

        Returns:
            Dict with model keys and a bool status (downloaded or not)
        """
        status = {}
        for key in OMNIPARSER_MODELS:
            status[key] = self.check_model_exists(key)
        return status

    def delete_model(self, model_key: str) -> bool:
        """
        Delete a model from disk.

        Args:
            model_key: Model key from the registry

        Returns:
            True if the model was deleted
        """
        model_info = get_model_info(model_key)
        if model_info is None:
            logger.error(f"Unknown model: {model_key}")
            return False
        
        model_folder = self.get_model_folder(model_key)
        
        if not os.path.exists(model_folder):
            logger.info(f"Model folder does not exist: {model_folder}")
            return False
        
        try:
            with _STORAGE_LOCK:
                # Resolve again under the publication lock before recursive deletion.
                model_folder = self.get_model_folder(model_key)
                shutil.rmtree(model_folder)
            logger.info(f"Deleted model: {model_folder}")
            return True
        except Exception as e:
            logger.error(f"Error deleting model {model_key}: {e}")
            return False

    def publish_staged_model(self, model_key: str, staged_folder: Path) -> None:
        """Replace a complete model directory, restoring the old one on failure."""
        root = Path(self.models_dir).expanduser().resolve()
        staged = staged_folder.resolve(strict=True)
        target = Path(self.get_model_folder(model_key))
        if staged == root or staged == target or not staged.is_relative_to(root):
            raise ValueError("Staged model must be a separate directory inside storage")
        if not staged.is_dir():
            raise ValueError("Staged model must be a directory")
        backup = root / f".{target.name}.{uuid.uuid4().hex}.previous"
        with _STORAGE_LOCK:
            target = Path(self.get_model_folder(model_key))
            moved_previous = False
            if target.exists():
                os.replace(target, backup)
                moved_previous = True
            try:
                os.replace(staged, target)
            except BaseException:
                if moved_previous:
                    os.replace(backup, target)
                raise
            if moved_previous:
                try:
                    if backup.resolve().parent != root:
                        raise ValueError("Model backup escaped storage")
                    if backup.is_dir():
                        shutil.rmtree(backup)
                    else:
                        backup.unlink()
                except OSError:
                    logger.exception("Installed model, but failed to remove backup: %s", backup)

    def get_total_size_mb(self) -> float:
        """
        Get the total size of downloaded models in MB.

        Returns:
            Size in megabytes
        """
        total_size = 0
        for folder in {model.folder_name for model in OMNIPARSER_MODELS.values()}:
            folder_path = os.path.join(self.models_dir, folder)
            if os.path.exists(folder_path):
                for root, dirs, files in os.walk(folder_path):
                    for file in files:
                        filepath = os.path.join(root, file)
                        total_size += os.path.getsize(filepath)
        return total_size / (1024 * 1024)

    def is_ready_for_inference(self) -> Tuple[bool, str]:
        """
        Check whether the models are ready for inference.

        Returns:
            Tuple (ready, message)
        """
        recommended = get_recommended_models()
        
        icon_detect_ready = self.check_model_exists(recommended["icon_detect"])
        icon_caption_ready = self.check_model_exists(recommended["icon_caption"])
        
        if icon_detect_ready and icon_caption_ready:
            return True, translate(
                "VisionMessages",
                "Все модели загружены и готовы к использованию",
            )
        elif icon_detect_ready:
            return True, translate(
                "VisionMessages",
                "Модель детекции загружена. Captioning недоступен.",
            )
        elif icon_caption_ready:
            return False, translate(
                "VisionMessages",
                "Модель детекции не загружена. Загрузите icon_detect.",
            )
        else:
            return False, translate(
                "VisionMessages",
                "Модели не загружены. Загрузите icon_detect и icon_caption.",
            )


# Global manager instance
_manager_instance: Optional[OmniParserModelManager] = None


def get_manager() -> OmniParserModelManager:
    """Get the global model manager instance."""
    global _manager_instance
    if _manager_instance is None:
        _manager_instance = OmniParserModelManager()
    return _manager_instance
