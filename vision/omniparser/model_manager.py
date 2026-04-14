"""
Менеджер моделей OmniParser.

Управляет загрузкой, проверкой и удалением моделей OmniParser.
Модели хранятся в ml_models/omniparser
"""

import os
import shutil
import logging
from pathlib import Path
from typing import List, Optional, Dict, Tuple

from utils.app_paths import get_runtime_file

from .models_registry import (
    OMNIPARSER_MODELS,
    OMNIPARSER_MODELS_LEGACY,
    OmniParserModel,
    ModelComponent,
    get_model_info,
    get_recommended_models,
)

logger = logging.getLogger(__name__)

OMNIPARSER_MODELS_DIR = os.fspath(get_runtime_file("ml_models", "omniparser"))

# Создаём директории если не существуют
os.makedirs(OMNIPARSER_MODELS_DIR, exist_ok=True)


class OmniParserModelManager:
    """Менеджер для управления моделями OmniParser."""

    def __init__(self, models_dir: Optional[str] = None):
        """
        Args:
            models_dir: Директория для моделей. По умолчанию OMNIPARSER_MODELS_DIR.
        """
        self.models_dir = models_dir or OMNIPARSER_MODELS_DIR
        os.makedirs(self.models_dir, exist_ok=True)

    def get_model_folder(self, model_key: str) -> str:
        """
        Получить путь к папке модели.
        
        Args:
            model_key: Ключ модели из реестра
            
        Returns:
            Путь к папке модели
        """
        model_info = get_model_info(model_key)
        if model_info is None:
            raise ValueError(f"Неизвестная модель: {model_key}")
        
        # Используем компонент как имя папки (icon_detect или icon_caption)
        return os.path.join(self.models_dir, model_info.folder_name)

    def check_model_exists(self, model_key: str) -> bool:
        """
        Проверить, существует ли модель на диске.
        
        Args:
            model_key: Ключ модели из реестра
            
        Returns:
            True если все файлы модели найдены
        """
        model_info = get_model_info(model_key)
        if model_info is None:
            return False
        
        model_folder = self.get_model_folder(model_key)
        
        # Проверяем наличие всех необходимых файлов
        for local_relative_path in model_info.required_local_files:
            filepath = os.path.join(model_folder, local_relative_path)
            if not os.path.exists(filepath):
                return False
        
        return True

    def get_model_path(self, model_key: str) -> Optional[str]:
        """
        Получить путь к папке модели если она существует.
        
        Args:
            model_key: Ключ модели из реестра
            
        Returns:
            Путь к папке или None если модель не найдена
        """
        if self.check_model_exists(model_key):
            return self.get_model_folder(model_key)
        return None

    def get_icon_detect_path(self) -> Optional[str]:
        """
        Получить путь к модели icon_detect (рекомендуемой версии).
        
        Returns:
            Путь к папке модели или None
        """
        recommended = get_recommended_models()
        return self.get_model_path(recommended["icon_detect"])

    def get_icon_caption_path(self) -> Optional[str]:
        """
        Получить путь к модели icon_caption (рекомендуемой версии).
        
        Returns:
            Путь к папке модели или None
        """
        recommended = get_recommended_models()
        return self.get_model_path(recommended["icon_caption"])

    def get_downloaded_models(self) -> List[str]:
        """
        Получить список загруженных моделей.
        
        Returns:
            Список ключей загруженных моделей
        """
        downloaded = []
        all_models = {**OMNIPARSER_MODELS, **OMNIPARSER_MODELS_LEGACY}
        for key in all_models.keys():
            if self.check_model_exists(key):
                downloaded.append(key)
        return downloaded

    def get_models_status(self) -> Dict[str, bool]:
        """
        Получить статус всех моделей.
        
        Returns:
            Dict с ключами моделей и bool статусом (загружена/нет)
        """
        status = {}
        all_models = {**OMNIPARSER_MODELS, **OMNIPARSER_MODELS_LEGACY}
        for key in all_models.keys():
            status[key] = self.check_model_exists(key)
        return status

    def delete_model(self, model_key: str) -> bool:
        """
        Удалить модель с диска.
        
        Args:
            model_key: Ключ модели из реестра
            
        Returns:
            True если модель была удалена
        """
        model_info = get_model_info(model_key)
        if model_info is None:
            logger.error(f"Неизвестная модель: {model_key}")
            return False
        
        model_folder = self.get_model_folder(model_key)
        
        if not os.path.exists(model_folder):
            logger.info(f"Папка модели не существует: {model_folder}")
            return False
        
        try:
            shutil.rmtree(model_folder)
            logger.info(f"Удалена модель: {model_folder}")
            return True
        except Exception as e:
            logger.error(f"Ошибка удаления модели {model_key}: {e}")
            return False

    def get_total_size_mb(self) -> float:
        """
        Получить общий размер загруженных моделей в MB.
        
        Returns:
            Размер в мегабайтах
        """
        total_size = 0
        all_models = {**OMNIPARSER_MODELS, **OMNIPARSER_MODELS_LEGACY}
        for folder in {model.folder_name for model in all_models.values()}:
            folder_path = os.path.join(self.models_dir, folder)
            if os.path.exists(folder_path):
                for root, dirs, files in os.walk(folder_path):
                    for file in files:
                        filepath = os.path.join(root, file)
                        total_size += os.path.getsize(filepath)
        return total_size / (1024 * 1024)

    def is_ready_for_inference(self) -> Tuple[bool, str]:
        """
        Проверить, готовы ли модели для инференса.
        
        Returns:
            Tuple (готово, сообщение)
        """
        recommended = get_recommended_models()
        
        icon_detect_ready = self.check_model_exists(recommended["icon_detect"])
        icon_caption_ready = self.check_model_exists(recommended["icon_caption"])
        
        if icon_detect_ready and icon_caption_ready:
            return True, "Все модели загружены и готовы к использованию"
        elif icon_detect_ready:
            return True, "Модель детекции загружена. Captioning недоступен."
        elif icon_caption_ready:
            return False, "Модель детекции не загружена. Загрузите icon_detect."
        else:
            return False, "Модели не загружены. Загрузите icon_detect и icon_caption."


# Глобальный экземпляр менеджера
_manager_instance: Optional[OmniParserModelManager] = None


def get_manager() -> OmniParserModelManager:
    """Получить глобальный экземпляр менеджера моделей."""
    global _manager_instance
    if _manager_instance is None:
        _manager_instance = OmniParserModelManager()
    return _manager_instance
