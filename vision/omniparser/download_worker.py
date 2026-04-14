"""
Асинхронная загрузка моделей OmniParser с HuggingFace.

Использует QThread для неблокирующей загрузки с прогресс-баром.
"""

import os
import logging
import shutil
from typing import Optional, List

from PySide6.QtCore import QThread, Signal

from vision.model_artifacts import (
    download_huggingface_artifact,
)

from .models_registry import get_model_info, OmniParserModel
from .model_manager import OmniParserModelManager, OMNIPARSER_MODELS_DIR

logger = logging.getLogger(__name__)


class OmniParserDownloadWorker(QThread):
    """
    Worker для асинхронной загрузки моделей OmniParser с HuggingFace.
    
    Signals:
        progress: (model_key, current_file, total_files, percent)
        file_downloaded: (model_key, filename)
        finished: (model_key, success, error_message)
    """
    
    progress = Signal(str, str, int, int, float)  # model_key, filename, current, total, percent
    file_downloaded = Signal(str, str)  # model_key, filename
    finished = Signal(str, bool, str)  # model_key, success, error_message
    
    def __init__(
        self,
        model_key: str,
        models_dir: Optional[str] = None,
        parent=None
    ):
        """
        Args:
            model_key: Ключ модели для загрузки
            models_dir: Путь к директории для сохранения
            parent: Родительский QObject
        """
        super().__init__(parent)
        self.model_key = model_key
        self.models_dir = models_dir or OMNIPARSER_MODELS_DIR
        self._cancelled = False
    
    def cancel(self):
        """Отменить загрузку."""
        self._cancelled = True
    
    def run(self):
        """Выполнить загрузку модели."""
        model_info = get_model_info(self.model_key)
        
        if model_info is None:
            self.finished.emit(
                self.model_key, 
                False, 
                f"Неизвестная модель: {self.model_key}"
            )
            return
        
        try:
            self._download_model(model_info)
        except Exception as e:
            logger.exception(f"Ошибка загрузки модели {self.model_key}")
            self.finished.emit(self.model_key, False, str(e))
    
    def _download_model(self, model_info: OmniParserModel):
        """
        Загрузить файлы модели с HuggingFace.
        
        Args:
            model_info: Информация о модели
        """
        try:
            import huggingface_hub  # noqa: F401
        except ImportError:
            self.finished.emit(
                self.model_key,
                False,
                "Библиотека huggingface_hub не установлена. "
                "Установите: pip install huggingface-hub"
            )
            return
        
        # Создаём папку для модели
        target_folder = os.path.join(self.models_dir, model_info.folder_name)
        os.makedirs(target_folder, exist_ok=True)
        
        artifacts_to_download = model_info.artifacts
        total_files = len(artifacts_to_download)
        
        for idx, artifact in enumerate(artifacts_to_download):
            if self._cancelled:
                self.finished.emit(self.model_key, False, "Загрузка отменена")
                return
            
            filename = os.path.basename(artifact.local_path)
            
            # Прогресс
            percent = (idx / total_files) * 100
            self.progress.emit(
                self.model_key,
                filename,
                idx + 1,
                total_files,
                percent
            )
            
            try:
                # Загружаем файл в кэш Hugging Face и приводим к каноническому local layout.
                downloaded_path = download_huggingface_artifact(
                    repo_id=model_info.huggingface_repo,
                    filename=artifact.remote_path,
                )
                local_destination = os.path.join(target_folder, artifact.local_path)
                os.makedirs(os.path.dirname(local_destination), exist_ok=True)
                shutil.copy2(downloaded_path, local_destination)
                
                logger.info(f"Загружен файл: {downloaded_path} -> {local_destination}")
                self.file_downloaded.emit(self.model_key, filename)
                
            except Exception as e:
                logger.error(f"Ошибка загрузки файла {artifact.remote_path}: {e}")
                self.finished.emit(
                    self.model_key,
                    False,
                    f"Ошибка загрузки {filename}: {e}"
                )
                return
        
        # Успешное завершение
        self.progress.emit(self.model_key, "", total_files, total_files, 100.0)
        
        # Для icon_caption создаём preprocessor_config.json если его нет
        # (требуется для AutoProcessor)
        if model_info.needs_preprocessor_config:
            self._create_preprocessor_config(target_folder)
        
        self.finished.emit(self.model_key, True, "")
        logger.info(f"Модель {self.model_key} успешно загружена")
    
    def _create_preprocessor_config(self, model_folder: str):
        """
        Создаёт preprocessor_config.json для Florence модели.
        
        AutoProcessor.from_pretrained() ожидает этот файл,
        но OmniParser его не предоставляет.
        """
        import json
        
        preprocessor_path = os.path.join(model_folder, "preprocessor_config.json")
        
        if os.path.exists(preprocessor_path):
            logger.debug(f"preprocessor_config.json уже существует: {preprocessor_path}")
            return
        
        # Стандартная конфигурация для Florence-2
        preprocessor_config = {
            "do_normalize": True,
            "do_pad": False,
            "do_rescale": True,
            "do_resize": True,
            "image_mean": [0.485, 0.456, 0.406],
            "image_std": [0.229, 0.224, 0.225],
            "resample": 3,
            "rescale_factor": 0.00392156862745098,
            "size": {"height": 768, "width": 768},
            "image_processor_type": "CLIPImageProcessor",
            "processor_class": "Florence2Processor"
        }
        
        try:
            with open(preprocessor_path, "w", encoding="utf-8") as f:
                json.dump(preprocessor_config, f, indent=2)
            logger.info(f"Создан preprocessor_config.json: {preprocessor_path}")
        except Exception as e:
            logger.warning(f"Не удалось создать preprocessor_config.json: {e}")


class OmniParserBatchDownloader(QThread):
    """
    Worker для загрузки нескольких моделей последовательно.
    
    Signals:
        model_started: (model_key)
        model_progress: (model_key, percent)
        model_finished: (model_key, success, error)
        all_finished: (success_count, fail_count)
    """
    
    model_started = Signal(str)
    model_progress = Signal(str, float)
    model_finished = Signal(str, bool, str)
    all_finished = Signal(int, int)
    
    def __init__(
        self,
        model_keys: List[str],
        models_dir: Optional[str] = None,
        parent=None
    ):
        """
        Args:
            model_keys: Список ключей моделей для загрузки
            models_dir: Путь к директории для сохранения
            parent: Родительский QObject
        """
        super().__init__(parent)
        self.model_keys = model_keys
        self.models_dir = models_dir or OMNIPARSER_MODELS_DIR
        self._cancelled = False
    
    def cancel(self):
        """Отменить все загрузки."""
        self._cancelled = True
    
    def run(self):
        """Загрузить все модели последовательно."""
        success_count = 0
        fail_count = 0
        
        for model_key in self.model_keys:
            if self._cancelled:
                break
            
            self.model_started.emit(model_key)
            
            try:
                worker = OmniParserDownloadWorker(model_key, self.models_dir)
                
                # Проксирование прогресса
                worker.progress.connect(
                    lambda mk, fn, c, t, p: self.model_progress.emit(mk, p)
                )
                
                # Синхронное выполнение (мы уже в потоке)
                worker.run()
                
                # Проверяем результат через менеджер
                manager = OmniParserModelManager(self.models_dir)
                if manager.check_model_exists(model_key):
                    success_count += 1
                    self.model_finished.emit(model_key, True, "")
                else:
                    fail_count += 1
                    self.model_finished.emit(model_key, False, "Файлы не найдены")
                    
            except Exception as e:
                fail_count += 1
                self.model_finished.emit(model_key, False, str(e))
        
        self.all_finished.emit(success_count, fail_count)
