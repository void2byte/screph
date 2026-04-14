"""Модель для управления статистикой записи и производительности."""

import logging
import psutil
from datetime import datetime
from typing import Optional, Any
from PySide6.QtCore import QObject, Signal, QTimer

logger = logging.getLogger(__name__)


class StatisticsManager(QObject):
    """Управляет статистикой записи и мониторингом производительности."""

    # Сигналы
    stats_updated = Signal(dict)  # статистика записи
    memory_updated = Signal(float, bool)  # memory_mb, is_warning
    fps_calculated = Signal(float)  # actual_fps

    def __init__(self, parent=None):
        super().__init__(parent)

        # Статистика записи
        self._recording_start_time: Optional[datetime] = None
        self._total_frames = 0
        self._target_fps = 4
        self._actual_fps = 0.0

        # Состояние паузы
        self._is_paused = False
        self._pause_start_time: Optional[datetime] = None
        self._total_pause_duration = 0.0  # в секундах

        # Мониторинг памяти
        self._memory_usage_mb = 0.0
        self._memory_warning_threshold = 500.0  # MB

        # Таймер для обновления статистики
        self._stats_timer = QTimer()
        self._stats_timer.timeout.connect(self._update_stats)

        # Таймер для мониторинга памяти
        self._memory_timer = QTimer()
        self._memory_timer.timeout.connect(self._update_memory_usage)

    def start_monitoring(self, stats_interval: int = 1000, memory_interval: int = 2000):
        """Запускает мониторинг статистики.

        Args:
            stats_interval: Интервал обновления статистики в мс
            memory_interval: Интервал обновления памяти в мс
        """
        self._stats_timer.start(stats_interval)
        self._memory_timer.start(memory_interval)
        logger.info("Мониторинг статистики запущен")

    def stop_monitoring(self):
        """Останавливает мониторинг статистики."""
        self._stats_timer.stop()
        self._memory_timer.stop()
        logger.info("Мониторинг статистики остановлен")

    def start_recording_session(self, target_fps: Optional[int] = None):
        """Начинает новую сессию записи.

        Args:
            target_fps: Целевой FPS
        """
        self._recording_start_time = datetime.now()
        self._total_frames = 0
        if target_fps is not None:
            self._target_fps = int(target_fps)
        self._actual_fps = 0.0

        logger.info(f"Начата сессия записи с FPS: {self._target_fps}")

    def end_recording_session(self):
        """Завершает сессию записи."""
        self._recording_start_time = None
        logger.info("Сессия записи завершена")

    def add_frame(self, frame=None):
        """Регистрирует добавление нового кадра.

        Args:
            frame: Кадр (опциональный, для совместимости)
        """
        self._total_frames += 1
        self._calculate_actual_fps()

    def set_total_frames(self, count: int):
        """Устанавливает общее количество кадров.

        Args:
            count: Количество кадров
        """
        self._total_frames = count
        self._calculate_actual_fps()

    def set_target_fps(self, fps: int):
        """Устанавливает целевой FPS.

        Args:
            fps: Целевой FPS
        """
        self._target_fps = fps

    def _calculate_actual_fps(self):
        """Вычисляет фактический FPS с учетом времени паузы."""
        if not self._recording_start_time or self._total_frames == 0:
            self._actual_fps = 0.0
            return

        elapsed_time = (datetime.now() - self._recording_start_time).total_seconds()

        # Учитываем время текущей паузы, если запись на паузе
        current_pause_time = 0.0
        if self._is_paused and self._pause_start_time:
            current_pause_time = (
                datetime.now() - self._pause_start_time
            ).total_seconds()

        # Вычитаем общее время пауз из общего времени записи
        active_recording_time = (
            elapsed_time - self._total_pause_duration - current_pause_time
        )

        if active_recording_time > 0:
            self._actual_fps = self._total_frames / active_recording_time
        else:
            self._actual_fps = 0.0

        self.fps_calculated.emit(self._actual_fps)

    def _update_stats(self):
        """Обновляет статистику записи."""
        stats = {
            "total_frames": self._total_frames,
            "target_fps": self._target_fps,
            "actual_fps": self._actual_fps,
            "duration": self.get_recording_duration(),
            "is_recording": self._recording_start_time is not None,
        }

        self.stats_updated.emit(stats)

    def _update_memory_usage(self):
        """Обновляет информацию об использовании памяти."""
        try:
            process = psutil.Process()
            memory_info = process.memory_info()
            self._memory_usage_mb = memory_info.rss / 1024 / 1024

            is_warning = self._memory_usage_mb > self._memory_warning_threshold
            self.memory_updated.emit(self._memory_usage_mb, is_warning)

        except Exception as e:
            logger.error(f"Ошибка получения информации о памяти: {e}")
            self.memory_updated.emit(0.0, False)

    def get_recording_duration(self) -> float:
        """Возвращает общую длительность записи в секундах.

        Returns:
            Длительность записи или 0 если запись не начата
        """
        if not self._recording_start_time:
            return 0.0

        return (datetime.now() - self._recording_start_time).total_seconds()

    def get_active_recording_duration(self) -> float:
        """Возвращает активную длительность записи (без учета пауз) в секундах."""
        if not self._recording_start_time:
            return 0.0

        total_duration = self.get_recording_duration()
        current_pause_time = 0.0

        if self._is_paused and self._pause_start_time:
            current_pause_time = (
                datetime.now() - self._pause_start_time
            ).total_seconds()

        return total_duration - self._total_pause_duration - current_pause_time

    def get_total_pause_duration(self) -> float:
        """Возвращает общее время пауз в секундах."""
        total_pause = self._total_pause_duration

        if self._is_paused and self._pause_start_time:
            current_pause = (datetime.now() - self._pause_start_time).total_seconds()
            total_pause += current_pause

        return total_pause

    def is_paused(self) -> bool:
        """Возвращает True, если запись на паузе."""
        return self._is_paused

    def get_stats_dict(self) -> dict:
        """Возвращает текущую статистику в виде словаря.

        Returns:
            dict: Словарь с текущей статистикой
        """
        return {
            "total_frames": self._total_frames,
            "target_fps": self._target_fps,
            "actual_fps": round(self._actual_fps, 2),
            "recording_duration": round(self.get_recording_duration(), 2),
            "active_recording_duration": round(self.get_active_recording_duration(), 2),
            "total_pause_duration": round(self.get_total_pause_duration(), 2),
            "memory_usage_mb": round(self._memory_usage_mb, 2),
            "is_recording": self._recording_start_time is not None,
            "is_paused": self._is_paused,
        }

    def get_current_stats(self) -> dict:
        """Возвращает текущую статистику (алиас для get_stats_dict).

        Returns:
            Словарь со статистикой
        """
        return self.get_stats_dict()

    def update_stats(self, stats: Any):
        if stats is None:
            return
        if isinstance(stats, dict):
            frames_captured = stats.get("frames_captured", stats.get("frame_count"))
            capture_fps = stats.get("capture_fps", stats.get("fps"))
            session_duration = stats.get("session_duration", stats.get("duration"))
            memory_mb = stats.get("memory_usage_mb", stats.get("memory_mb"))
        else:
            frames_captured = getattr(stats, "frames_captured", None)
            capture_fps = getattr(stats, "capture_fps", None)
            session_duration = getattr(stats, "session_duration", None)
            memory_mb = getattr(stats, "memory_usage_mb", None)

        if isinstance(frames_captured, (int, float)):
            self._total_frames = int(frames_captured)
        if isinstance(capture_fps, (int, float)):
            self._actual_fps = float(capture_fps)
        if isinstance(memory_mb, (int, float)):
            self._memory_usage_mb = float(memory_mb)

        payload = {}
        if isinstance(frames_captured, (int, float)):
            payload["frame_count"] = int(frames_captured)
        if isinstance(capture_fps, (int, float)):
            payload["fps"] = float(capture_fps)
        if isinstance(session_duration, (int, float)):
            payload["recording_time"] = float(session_duration)
        if isinstance(memory_mb, (int, float)):
            payload["memory_mb"] = float(memory_mb)

        if payload:
            self.stats_updated.emit(payload)

    def get_memory_usage(self) -> tuple[float, bool]:
        """Возвращает использование памяти.

        Returns:
            Кортеж (memory_mb, is_warning)
        """
        is_warning = self._memory_usage_mb > self._memory_warning_threshold
        return self._memory_usage_mb, is_warning

    def set_memory_warning_threshold(self, threshold_mb: float):
        """Устанавливает порог предупреждения о памяти.

        Args:
            threshold_mb: Порог в мегабайтах
        """
        self._memory_warning_threshold = threshold_mb
        logger.info(f"Порог предупреждения о памяти установлен: {threshold_mb} MB")

    def pause_recording(self):
        """Приостановить запись и остановить таймеры статистики."""
        if not self._is_paused and self._recording_start_time:
            self._is_paused = True
            self._pause_start_time = datetime.now()

            # Останавливаем таймеры
            self._stats_timer.stop()
            self._memory_timer.stop()

            logger.debug("Запись приостановлена, таймеры остановлены")

    def resume_recording(self):
        """Возобновить запись и перезапустить таймеры статистики."""
        if self._is_paused and self._pause_start_time:
            # Вычисляем время паузы
            pause_duration = (datetime.now() - self._pause_start_time).total_seconds()
            self._total_pause_duration += pause_duration

            self._is_paused = False
            self._pause_start_time = None

            # Перезапускаем таймеры
            self._stats_timer.start(1000)  # обновление каждую секунду
            self._memory_timer.start(2000)  # обновление каждые 2 секунды

            logger.debug(f"Запись возобновлена, пауза длилась {pause_duration:.2f} сек")

    def stop_recording(self):
        """Останавливает запись и сбрасывает статистику."""
        self._recording_start_time = None
        self._total_frames = 0
        self._actual_fps = 0.0

        # Сбрасываем состояние паузы
        self._is_paused = False
        self._pause_start_time = None
        self._total_pause_duration = 0.0

        # Останавливаем таймеры
        self._stats_timer.stop()
        self._memory_timer.stop()

        logger.debug("Запись остановлена, статистика и состояние паузы сброшены")
