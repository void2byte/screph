"""Модель данных для виджета захвата экрана."""

import logging
from typing import Optional, Dict, Any, List
import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QPixmap

# Импорты компонентов MVC
from .domain import (
    FrameManager,
    StatisticsManager,
    CaptureSettings,
)

logger = logging.getLogger(__name__)


class ScreenCaptureModel(QObject):
    """Модель данных для захвата экрана."""

    # Сигналы изменения данных
    frame_added = Signal(int)  # frame_index
    frames_cleared = Signal()
    frame_count_changed = Signal(int)  # frame_count
    current_frame_changed = Signal(int)  # frame_index
    fps_changed = Signal(int)  # fps
    capture_mode_changed = Signal(str, str)  # old_mode, new_mode
    statistics_updated = Signal(dict)  # stats_dict
    memory_updated = Signal(float, bool)  # memory_mb, is_warning

    def __init__(self, parent=None):
        super().__init__(parent)

        # Инициализация моделей данных
        self.frame_manager = FrameManager()
        self.statistics_manager = StatisticsManager()
        self.capture_settings = CaptureSettings()
        self._last_capture_mode = self.capture_settings.current_mode

        # Подключение внутренних сигналов
        self._connect_internal_signals()

        # Инициализация состояния
        self._init_state()

        logger.info("ScreenCaptureModel инициализирована")

    def _connect_internal_signals(self):
        """Подключает внутренние сигналы моделей."""
        # Сигналы от FrameManager
        self.frame_manager.frame_added.connect(self.frame_added.emit)
        self.frame_manager.frames_cleared.connect(self.frames_cleared.emit)
        self.frame_manager.frame_count_changed.connect(self.frame_count_changed.emit)

        # Сигналы от StatisticsManager
        self.statistics_manager.stats_updated.connect(self.statistics_updated.emit)
        self.statistics_manager.memory_updated.connect(self.memory_updated.emit)

        # Сигналы от CaptureSettings
        self.capture_settings.fps_changed.connect(self.fps_changed.emit)
        self.capture_settings.fps_changed.connect(self.statistics_manager.set_target_fps)
        self.capture_settings.mode_changed.connect(self._on_capture_mode_changed)

    def _on_capture_mode_changed(self, new_mode: str):
        old_mode = self._last_capture_mode
        self._last_capture_mode = new_mode
        self.capture_mode_changed.emit(old_mode, new_mode)

    def _init_state(self):
        """Инициализирует начальное состояние."""
        self.statistics_manager.set_target_fps(self.capture_settings.fps)
        # Запускаем мониторинг статистики
        self.statistics_manager.start_monitoring()

    # Методы работы с кадрами
    def get_frame_count(self) -> int:
        """Возвращает количество кадров."""
        return self.frame_manager.get_frame_count()

    def get_frame(self, index: int) -> Optional[QPixmap]:
        """Возвращает кадр по индексу."""
        return self.frame_manager.get_frame(index)

    def get_current_frame(self) -> Optional[QPixmap]:
        """Возвращает текущий кадр."""
        return self.frame_manager.get_current_frame()

    def get_frame_array(
        self, index: int, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.frame_manager.get_frame_array(index, color_format)

    def get_current_frame_array(
        self, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.frame_manager.get_current_frame_array(color_format)

    def get_frames_array(
        self,
        start: int = 0,
        end: Optional[int] = None,
        step: int = 1,
        color_format: str = "bgr",
    ) -> List[np.ndarray]:
        return self.frame_manager.get_frames_array(start, end, step, color_format)

    def get_current_frame_number(self) -> int:
        """Возвращает номер текущего кадра."""
        return self.frame_manager.get_current_frame_number()

    def clear_frames(self):
        """Очищает все кадры."""
        self.frame_manager.clear_frames()

    def add_frame(self, frame: QPixmap) -> int:
        """Добавляет кадр."""
        return self.frame_manager.add_frame(frame)

    def set_current_frame(self, index: int):
        """Устанавливает текущий кадр."""
        if self.frame_manager.set_current_frame(index):
            self.current_frame_changed.emit(index)

    # Методы работы с настройками
    def get_fps(self) -> int:
        """Возвращает FPS."""
        return self.capture_settings.fps

    def set_fps(self, fps: int):
        """Устанавливает FPS."""
        self.capture_settings.set_fps(fps)

    def get_capture_mode(self) -> str:
        """Возвращает режим захвата."""
        return self.capture_settings.current_mode

    def set_capture_mode(self, mode: str) -> bool:
        """Устанавливает режим захвата."""
        return self.capture_settings.set_mode(mode)

    # Методы работы со статистикой
    def get_statistics(self) -> Dict[str, Any]:
        """Возвращает текущую статистику."""
        return self.statistics_manager.get_current_stats()

    def get_recording_duration(self) -> float:
        """Возвращает длительность записи."""
        return self.frame_manager.get_recording_duration()

    def start_recording_session(self):
        """Начинает сессию записи для статистики."""
        self.statistics_manager.start_recording_session()

    def end_recording_session(self):
        """Завершает сессию записи для статистики."""
        self.statistics_manager.end_recording_session()

    def pause_recording_session(self):
        """Приостанавливает сессию записи."""
        if hasattr(self.statistics_manager, "pause_recording"):
            self.statistics_manager.pause_recording()

    def resume_recording_session(self):
        """Возобновляет сессию записи."""
        if hasattr(self.statistics_manager, "resume_recording"):
            self.statistics_manager.resume_recording()

    def update_frame_stats(self, frame: QPixmap):
        """Обновляет статистику кадра."""
        self.statistics_manager.add_frame(frame)

    # Методы очистки
    def cleanup(self):
        """Очищает ресурсы модели."""
        try:
            self.statistics_manager.stop_monitoring()
            self.frame_manager.clear_frames()
            logger.info("ScreenCaptureModel очищена")
        except Exception as e:
            logger.error(f"Ошибка при очистке ScreenCaptureModel: {e}")

