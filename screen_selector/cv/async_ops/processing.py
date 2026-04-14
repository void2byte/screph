"""
Асинхронная обработка изображений для CV UI.

Содержит классы для выполнения CV-обработки в фоновом потоке
с поддержкой прогресса и отмены.
"""

from dataclasses import dataclass, field
from typing import Optional, Callable, Any
from datetime import datetime
import numpy as np

from PySide6.QtCore import QObject, Signal, QRunnable, QThreadPool, QRectF

from ..utils import get_logger, set_context, metrics

logger = get_logger(__name__)


@dataclass
class ProcessingRequest:
    """Запрос на обработку изображения."""

    image: np.ndarray
    mode: str
    panel: Any  # CVPanel - не типизируем чтобы избежать циклических импортов
    roi_rect: Optional[QRectF] = None
    force_save: bool = True
    is_full_image: bool = False
    request_id: str = field(default_factory=lambda: datetime.now().strftime("%H%M%S%f"))


class ProcessingSignals(QObject):
    """Сигналы для асинхронной обработки."""

    # Обработка началась
    started = Signal()

    # Прогресс: (процент 0-100, сообщение)
    progress = Signal(int, str)

    # Обработка завершена успешно: (mask, contours, metrics, preview_qimg)
    finished = Signal(object, object, object, object)

    # Ошибка: (сообщение об ошибке)
    error = Signal(str)

    # Обработка отменена
    cancelled = Signal()


class ProcessingTask(QRunnable):
    """
    Задача обработки изображения в фоновом потоке.

    Usage:
        task = ProcessingTask(request)
        task.signals.finished.connect(on_finished)
        task.signals.error.connect(on_error)
        QThreadPool.globalInstance().start(task)
    """

    def __init__(self, request: ProcessingRequest):
        super().__init__()
        self.request = request
        self.signals = ProcessingSignals()
        self._cancelled = False
        self.setAutoDelete(True)

    def cancel(self) -> None:
        """Отменить обработку."""
        self._cancelled = True
        logger.debug(f"Processing cancelled: {self.request.request_id}")

    def is_cancelled(self) -> bool:
        """Проверить, отменена ли обработка."""
        return self._cancelled

    def run(self) -> None:
        """Выполнить обработку в фоновом потоке."""
        import time

        start_time = time.perf_counter()

        try:
            set_context(mode=self.request.mode)
            logger.debug(f"Starting async processing: {self.request.request_id}")

            self.signals.started.emit()
            self.signals.progress.emit(0, "Подготовка...")

            if self._cancelled:
                self.signals.cancelled.emit()
                return

            # Импортируем здесь чтобы избежать циклических импортов
            from ..processing.algorithms_runner import run_mode_frame

            self.signals.progress.emit(20, "Запуск алгоритма...")

            if self._cancelled:
                self.signals.cancelled.emit()
                return

            # Выполняем обработку
            frame = run_mode_frame(
                self.request.panel,
                self.request.image,
                force_save=bool(self.request.force_save),
            )

            if self._cancelled:
                self.signals.cancelled.emit()
                return

            self.signals.progress.emit(90, "Финализация...")

            # Записать метрику
            duration_ms = (time.perf_counter() - start_time) * 1000
            metrics.record(f"async_apply_{self.request.mode}", duration_ms)

            self.signals.progress.emit(100, "Готово")
            self.signals.finished.emit(
                frame.mask,
                frame.contours,
                dict(frame.metrics or {}),
                frame.preview_qimg,
            )

            logger.info(
                f"Async processing completed: {self.request.request_id}",
                extra={
                    "extra_data": {
                        "duration_ms": round(duration_ms, 2),
                        "mode": self.request.mode,
                    }
                },
            )

        except Exception as e:
            logger.error(f"Async processing error: {e}", exc_info=True)
            self.signals.error.emit(str(e))


class ProcessingManager:
    """
    Менеджер асинхронной обработки.

    Управляет очередью задач и обеспечивает отмену предыдущих
    незавершённых задач при новом запросе.
    """

    def __init__(self, max_concurrent: int = 1):
        self._pool = QThreadPool.globalInstance()
        self._pool.setMaxThreadCount(max_concurrent)
        self._current_task: Optional[ProcessingTask] = None
        self._is_processing = False

    def submit(self, request: ProcessingRequest) -> ProcessingTask:
        """
        Отправить запрос на обработку.

        Если есть текущая задача, она будет отменена.

        Args:
            request: Запрос на обработку

        Returns:
            ProcessingTask с сигналами для отслеживания
        """
        # Отменить текущую задачу
        if self._current_task is not None:
            self._current_task.cancel()
            logger.debug("Previous task cancelled")

        # Создать новую задачу
        task = ProcessingTask(request)
        self._current_task = task

        # Отслеживать статус
        task.signals.started.connect(self._on_started)
        task.signals.finished.connect(self._on_finished)
        task.signals.error.connect(self._on_finished)
        task.signals.cancelled.connect(self._on_finished)

        # Запустить
        self._pool.start(task)
        logger.debug(f"Task submitted: {request.request_id}")

        return task

    def cancel_current(self) -> None:
        """Отменить текущую обработку."""
        if self._current_task is not None:
            self._current_task.cancel()
            self._current_task = None

    def is_processing(self) -> bool:
        """Проверить, идёт ли обработка."""
        return self._is_processing

    def _on_started(self) -> None:
        self._is_processing = True

    def _on_finished(self, *args) -> None:
        self._is_processing = False
        self._current_task = None
