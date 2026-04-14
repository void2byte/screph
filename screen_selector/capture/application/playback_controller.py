"""Контроллер воспроизведения записанных кадров."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject, QTimer, Signal

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


class PlaybackController(QObject):
    """Управляет воспроизведением кадров из frame manager."""

    playback_started = Signal()
    playback_stopped = Signal()
    frame_changed = Signal(int)
    playback_finished = Signal()
    error_occurred = Signal(str)

    def __init__(
        self,
        frame_manager: "FrameManager",
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.capture_settings = capture_settings

        self._playback_state = "stopped"
        self._current_frame_index = 0
        self._playback_timer: Optional[QTimer] = None
        self._loop_playback = False
        self._playback_speed = 1.0

        self._setup_playback_timer()
        self._connect_signals()
        logger.info("PlaybackController инициализирован")

    def _setup_playback_timer(self):
        """Создаёт таймер воспроизведения и синхронизирует его с FPS."""
        self._playback_timer = QTimer()
        self._playback_timer.timeout.connect(self._next_playback_frame)
        self.capture_settings.fps_changed.connect(self._update_playback_interval)
        self._update_playback_interval(self.capture_settings.fps)

    def _connect_signals(self):
        """Подключает сигналы frame manager."""
        self.frame_manager.frames_cleared.connect(self._on_frames_cleared)
        self.frame_manager.frame_count_changed.connect(self._on_frame_count_changed)

    def _update_playback_interval(self, fps: int):
        """Обновляет интервал таймера на основе FPS и playback speed."""
        base_interval_ms = int(1000 / fps)
        interval_ms = int(base_interval_ms / self._playback_speed)
        if self._playback_timer:
            self._playback_timer.setInterval(max(1, interval_ms))
        logger.debug(
            "Интервал воспроизведения обновлён: %sms (FPS=%s, speed=%sx)",
            interval_ms,
            fps,
            self._playback_speed,
        )

    def _on_frames_cleared(self):
        """Сбрасывает воспроизведение после очистки кадров."""
        self.stop_playback()
        self._current_frame_index = 0
        self.frame_changed.emit(0)
        logger.debug("Кадры очищены, воспроизведение остановлено")

    def _on_frame_count_changed(self, count: int):
        """Нормализует текущий индекс после изменения количества кадров."""
        if self._current_frame_index >= count:
            self._current_frame_index = max(0, count - 1)
            self.frame_changed.emit(self._current_frame_index)

        if count == 0 and self._playback_state == "playing":
            self.stop_playback()

    def start_playback(self):
        """Запускает воспроизведение."""
        if self._playback_state == "playing":
            logger.warning("Воспроизведение уже запущено")
            return

        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                self.error_occurred.emit("Нет кадров для воспроизведения")
                return

            if self._current_frame_index >= frame_count:
                self._current_frame_index = 0

            self._playback_state = "playing"
            self._playback_timer.start()
            self.playback_started.emit()
            logger.info(
                "Воспроизведение начато с кадра %s", self._current_frame_index
            )
        except Exception as exc:
            logger.error("Ошибка при запуске воспроизведения: %s", exc)
            self.error_occurred.emit(
                f"Ошибка при запуске воспроизведения: {exc}"
            )

    def stop_playback(self):
        """Останавливает воспроизведение."""
        if self._playback_state == "stopped":
            return

        try:
            if self._playback_timer:
                self._playback_timer.stop()
            self._playback_state = "stopped"
            self.playback_stopped.emit()
            logger.info("Воспроизведение остановлено")
        except Exception as exc:
            logger.error("Ошибка при остановке воспроизведения: %s", exc)

    def toggle_playback(self):
        """Переключает состояние воспроизведения."""
        if self._playback_state == "playing":
            self.stop_playback()
        else:
            self.start_playback()

    def _next_playback_frame(self):
        """Переходит к следующему кадру при активном воспроизведении."""
        if self._playback_state != "playing":
            return

        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                self.stop_playback()
                return

            self._current_frame_index += 1
            if self._current_frame_index >= frame_count:
                if self._loop_playback:
                    self._current_frame_index = 0
                else:
                    self.stop_playback()
                    self.playback_finished.emit()
                    return

            self.frame_changed.emit(self._current_frame_index)
        except Exception as exc:
            logger.error("Ошибка при переходе к следующему кадру: %s", exc)
            self.error_occurred.emit(f"Ошибка при воспроизведении: {exc}")

    def go_to_frame(self, frame_index: int):
        """Переходит к указанному кадру."""
        try:
            frame_count = self.frame_manager.get_frame_count()
            if frame_count == 0:
                return

            frame_index = max(0, min(int(frame_index), frame_count - 1))
            if frame_index != self._current_frame_index:
                self._current_frame_index = frame_index
                self.frame_changed.emit(self._current_frame_index)
                logger.debug("Переход к кадру %s", frame_index)
        except Exception as exc:
            logger.error("Ошибка при переходе к кадру %s: %s", frame_index, exc)
            self.error_occurred.emit(f"Ошибка при переходе к кадру: {exc}")

    def next_frame(self):
        """Переходит к следующему кадру в ручном режиме."""
        if self._playback_state == "playing":
            logger.warning("Нельзя листать кадры во время воспроизведения")
            return
        frame_count = self.frame_manager.get_frame_count()
        if self._current_frame_index < frame_count - 1:
            self.go_to_frame(self._current_frame_index + 1)

    def prev_frame(self):
        """Переходит к предыдущему кадру в ручном режиме."""
        if self._playback_state == "playing":
            logger.warning("Нельзя листать кадры во время воспроизведения")
            return
        if self._current_frame_index > 0:
            self.go_to_frame(self._current_frame_index - 1)

    def first_frame(self):
        """Переходит к первому кадру."""
        self.go_to_frame(0)

    def last_frame(self):
        """Переходит к последнему кадру."""
        frame_count = self.frame_manager.get_frame_count()
        if frame_count > 0:
            self.go_to_frame(frame_count - 1)

    def set_playback_speed(self, speed: float):
        """Устанавливает скорость воспроизведения."""
        speed = max(0.1, min(5.0, float(speed)))
        if speed != self._playback_speed:
            self._playback_speed = speed
            self._update_playback_interval(self.capture_settings.fps)
            logger.info("Скорость воспроизведения установлена: %sx", speed)

    def set_loop_playback(self, loop: bool):
        """Включает или выключает циклическое воспроизведение."""
        self._loop_playback = bool(loop)
        logger.info(
            "Циклическое воспроизведение: %s",
            "включено" if self._loop_playback else "выключено",
        )

    @property
    def playback_state(self) -> str:
        """Возвращает текущее состояние воспроизведения."""
        return self._playback_state

    @property
    def is_playing(self) -> bool:
        """Показывает, идёт ли воспроизведение."""
        return self._playback_state == "playing"

    @property
    def current_frame_index(self) -> int:
        """Возвращает индекс текущего кадра."""
        return self._current_frame_index

    @property
    def playback_speed(self) -> float:
        """Возвращает текущую скорость воспроизведения."""
        return self._playback_speed

    @property
    def loop_playback(self) -> bool:
        """Возвращает состояние циклического воспроизведения."""
        return self._loop_playback

    def get_current_frame(self):
        """Возвращает текущий кадр или `None`."""
        return self.frame_manager.get_frame(self._current_frame_index)

    def get_frame_info(self) -> dict:
        """Возвращает сводную информацию о состоянии playback."""
        frame_count = self.frame_manager.get_frame_count()
        return {
            "current_frame": self._current_frame_index,
            "total_frames": frame_count,
            "current_frame_1based": self._current_frame_index + 1,
            "playback_state": self._playback_state,
            "playback_speed": self._playback_speed,
            "loop_playback": self._loop_playback,
            "has_frames": frame_count > 0,
        }

    def cleanup(self):
        """Освобождает ресурсы контроллера."""
        try:
            if self._playback_state == "playing":
                self.stop_playback()
            if self._playback_timer:
                self._playback_timer.stop()
                self._playback_timer = None
            logger.info("PlaybackController очищен")
        except Exception as exc:
            logger.error("Ошибка при очистке PlaybackController: %s", exc)
