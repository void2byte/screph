"""
Воркер для загрузки моделей YOLO в отдельном потоке.

Обеспечивает неблокирующую загрузку с прогрессом.
"""

import os
import logging
from typing import List, Tuple

from PySide6.QtCore import QObject, Signal

from .models_registry import YOLO_MODELS_REGISTRY
from .model_manager import YoloModelManager, YOLO_MODELS_DIR

logger = logging.getLogger(__name__)


class ModelDownloadWorker(QObject):
    """Воркер для загрузки моделей YOLO в отдельном потоке."""

    # Сигналы
    progress = Signal(int, str)  # (прогресс %, сообщение)
    model_downloaded = Signal(
        str, bool, str
    )  # (имя модели, успех, сообщение об ошибке)
    finished = Signal()

    def __init__(
        self, models_to_download: List[Tuple[str, str, int]], models_dir: str = None
    ):
        """
        Args:
            models_to_download: Список кортежей (model_name, model_type, row_index)
            models_dir: Директория для сохранения моделей
        """
        super().__init__()
        self.models_to_download = models_to_download
        self.models_dir = models_dir or YOLO_MODELS_DIR
        self._is_cancelled = False
        self._model_manager = YoloModelManager(self.models_dir)

    def cancel(self):
        """Отменить загрузку."""
        self._is_cancelled = True

    def run(self):
        """Загрузить модели."""
        total = len(self.models_to_download)

        for i, (model_name, model_type, row) in enumerate(self.models_to_download):
            if self._is_cancelled:
                break

            # Формируем имя файла модели
            full_model_name = self._model_manager.get_model_filename(model_name)

            progress_pct = int(((i) / total) * 100)
            self.progress.emit(progress_pct, f"Загрузка {full_model_name}...")

            try:
                # Workaround для PyTorch 2.6+ с weights_only
                self._apply_pytorch_workaround()

                from ultralytics import YOLO

                # Полный путь для сохранения модели
                save_path = os.path.join(self.models_dir, full_model_name)

                logger.info(f"Загрузка модели: {full_model_name} -> {save_path}")

                # Загружаем модель (ultralytics автоматически скачает)
                model = YOLO(full_model_name)

                # Перемещаем модель в нужную папку если она скачалась в текущую директорию
                current_path = full_model_name
                if os.path.exists(current_path):
                    self._model_manager.move_model_to_storage(current_path, model_name)

                self.model_downloaded.emit(model_name, True, "")
                logger.info(f"Модель {full_model_name} успешно загружена")

            except Exception as e:
                error_msg = str(e)
                logger.error(f"Ошибка при загрузке модели {model_name}: {error_msg}")
                self.model_downloaded.emit(model_name, False, error_msg)

        self.progress.emit(100, "Загрузка завершена!")
        self.finished.emit()

    def _apply_pytorch_workaround(self):
        """Применить workaround для PyTorch 2.6+ с weights_only."""
        try:
            import torch

            if hasattr(torch, "serialization") and hasattr(
                torch.serialization, "add_safe_globals"
            ):
                try:
                    import torch.nn as nn
                    from ultralytics.nn.tasks import (
                        DetectionModel,
                        SegmentationModel,
                        PoseModel,
                        ClassificationModel,
                        OBBModel,
                    )
                    from ultralytics.nn.modules.conv import Conv

                    torch.serialization.add_safe_globals(
                        [
                            nn.Sequential,
                            nn.Conv2d,
                            Conv,
                            DetectionModel,
                            SegmentationModel,
                            PoseModel,
                            ClassificationModel,
                            OBBModel,
                        ]
                    )
                except (ImportError, AttributeError) as e:
                    logger.debug(f"Could not apply PyTorch workaround: {e}")
        except ImportError:
            pass
