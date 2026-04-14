"""
Менеджер моделей YOLO.

Управляет загрузкой, проверкой и удалением моделей.
"""

import os
import shutil
import logging
from pathlib import Path
from typing import List, Optional, Dict, Any

from .models_registry import YOLO_MODELS_REGISTRY, ModelType, get_model_info
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RESOURCES_DIR = os.path.join(PROJECT_ROOT, "resources")
YOLO_MODELS_DIR = os.fspath(get_runtime_file("ml_models", "yolo"))

# Создаём директории если не существуют
os.makedirs(YOLO_MODELS_DIR, exist_ok=True)


class YoloModelManager:
    """Менеджер для управления моделями YOLO."""

    def __init__(self, models_dir: Optional[str] = None):
        """
        Args:
            models_dir: Директория для моделей. По умолчанию YOLO_MODELS_DIR.
        """
        self.models_dir = models_dir or YOLO_MODELS_DIR
        os.makedirs(self.models_dir, exist_ok=True)

    def get_model_filename(self, model_name: str) -> str:
        """Получить имя файла модели с правильным суффиксом.

        Args:
            model_name: Имя модели из реестра

        Returns:
            Имя файла (например 'yolov8n-seg.pt')
        """
        model_info = YOLO_MODELS_REGISTRY.get(model_name, {})
        model_type = model_info.get("type", "detect")

        if "FastSAM" in model_name:
            return f"{model_name}.pt"

        if model_type == "segment" and not model_name.endswith("-seg"):
            return f"{model_name}-seg.pt"
        elif model_type == "pose" and not model_name.endswith("-pose"):
            return f"{model_name}-pose.pt"
        else:
            return f"{model_name}.pt"

    def check_model_exists(self, model_name: str) -> bool:
        """Проверить, существует ли модель на диске.

        Args:
            model_name: Имя модели из реестра

        Returns:
            True если модель найдена
        """
        filename = self.get_model_filename(model_name)
        return os.path.exists(os.path.join(self.models_dir, filename))

    def get_model_path(self, model_name: str) -> Optional[str]:
        """Получить полный путь к модели на диске.

        Args:
            model_name: Имя модели из реестра

        Returns:
            Полный путь или None если модель не найдена
        """
        filename = self.get_model_filename(model_name)
        path = os.path.join(self.models_dir, filename)
        if os.path.exists(path):
            return os.path.abspath(path)
        return None

    def delete_model(self, model_name: str) -> bool:
        """Удалить модель с диска.

        Args:
            model_name: Имя модели из реестра

        Returns:
            True если модель была удалена
        """
        filename = self.get_model_filename(model_name)
        deleted = False
        path = os.path.join(self.models_dir, filename)
        if os.path.exists(path):
            try:
                os.remove(path)
                logger.info(f"Удалена модель: {path}")
                deleted = True
            except Exception as e:
                logger.error(f"Ошибка удаления {path}: {e}")

        return deleted

    def get_downloaded_models(self) -> List[str]:
        """Получить список загруженных моделей.

        Returns:
            Список имён загруженных моделей
        """
        downloaded = []
        for name in YOLO_MODELS_REGISTRY.keys():
            if self.check_model_exists(name):
                downloaded.append(name)
        return downloaded

    def get_downloaded_models_by_type(self, model_type: str) -> List[str]:
        """Получить список загруженных моделей указанного типа.

        Args:
            model_type: Тип модели ('detect', 'segment', 'pose')

        Returns:
            Список имён моделей
        """
        downloaded = []
        for name, info in YOLO_MODELS_REGISTRY.items():
            if info.get("type") == model_type and self.check_model_exists(name):
                downloaded.append(name)
        return downloaded

    def move_model_to_storage(self, source_path: str, model_name: str) -> Optional[str]:
        """Переместить модель в директорию хранения.

        Args:
            source_path: Исходный путь к файлу модели
            model_name: Имя модели для определения целевого имени

        Returns:
            Новый путь к модели или None при ошибке
        """
        if not os.path.exists(source_path):
            return None

        filename = self.get_model_filename(model_name)
        dest_path = os.path.join(self.models_dir, filename)

        if os.path.abspath(source_path) == os.path.abspath(dest_path):
            return dest_path

        try:
            os.makedirs(self.models_dir, exist_ok=True)
            shutil.move(source_path, dest_path)
            logger.info(f"Модель перемещена: {source_path} -> {dest_path}")
            return dest_path
        except Exception as e:
            logger.error(f"Ошибка перемещения модели: {e}")
            return None

    def import_custom_model(self, source_path: str, custom_name: str) -> Optional[str]:
        """Импортировать кастомную модель.

        Args:
            source_path: Путь к файлу модели
            custom_name: Имя для кастомной модели

        Returns:
            Путь к импортированной модели или None при ошибке
        """
        if not os.path.exists(source_path):
            logger.error(f"Файл не найден: {source_path}")
            return None

        if not custom_name.endswith(".pt"):
            custom_name = f"{custom_name}.pt"

        dest_path = os.path.join(self.models_dir, custom_name)

        try:
            os.makedirs(self.models_dir, exist_ok=True)
            shutil.copy2(source_path, dest_path)
            logger.info(f"Импортирована модель: {dest_path}")
            return dest_path
        except Exception as e:
            logger.error(f"Ошибка импорта модели: {e}")
            return None
