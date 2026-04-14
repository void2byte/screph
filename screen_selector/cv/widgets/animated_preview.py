"""
Анимированный preview сегментов.

Показывает поочерёдное выделение каждого найденного сегмента
с контролем скорости и паузой.
"""

from typing import List, Optional
import numpy as np
import cv2

from PySide6.QtCore import QTimer, Signal, Qt
from PySide6.QtWidgets import QWidget, QLabel, QHBoxLayout, QSlider, QPushButton
from PySide6.QtGui import QPixmap, QImage

from ..utils import get_logger

logger = get_logger(__name__)


class AnimatedPreview(QLabel):
    """
    Виджет анимированного превью сегментов.

    Показывает кадры с поочерёдной подсветкой каждого сегмента.

    Signals:
        frame_changed: Изменился текущий кадр (int)
        animation_finished: Анимация завершила цикл
    """

    frame_changed = Signal(int)
    animation_finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._frames: List[QPixmap] = []
        self._current_frame = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._next_frame)
        self._fps = 2  # Кадров в секунду
        self._loop = True

        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(100, 75)

    @property
    def fps(self) -> int:
        return self._fps

    @fps.setter
    def fps(self, value: int):
        self._fps = max(1, min(10, value))
        if self._timer.isActive():
            self._timer.setInterval(1000 // self._fps)

    @property
    def frame_count(self) -> int:
        return len(self._frames)

    @property
    def current_frame(self) -> int:
        return self._current_frame

    def set_frames(self, frames: List[QPixmap]) -> None:
        """Установить кадры для анимации."""
        self._frames = frames
        self._current_frame = 0
        if frames:
            self.setPixmap(frames[0])

    def generate_frames_from_contours(
        self,
        base_image: np.ndarray,
        contours: List[np.ndarray],
        highlight_color: tuple = (0, 255, 0),
        dim_factor: float = 0.3,
    ) -> None:
        """
        Генерировать кадры из контуров.

        Args:
            base_image: Исходное изображение (BGR)
            contours: Список контуров
            highlight_color: Цвет подсветки (BGR)
            dim_factor: Коэффициент затемнения неактивных областей
        """
        if not contours:
            return

        frames = []
        h, w = base_image.shape[:2]

        for i, contour in enumerate(contours):
            # Создать кадр с затемнённым фоном
            frame = (base_image * dim_factor).astype(np.uint8)

            # Создать маску для текущего контура
            mask = np.zeros((h, w), dtype=np.uint8)
            cv2.drawContours(mask, [contour], -1, 255, -1)

            # Применить исходное изображение где маска
            frame[mask > 0] = base_image[mask > 0]

            # Нарисовать контур
            cv2.drawContours(frame, [contour], -1, highlight_color, 2)

            # Добавить номер
            M = cv2.moments(contour)
            if M["m00"] > 0:
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
                cv2.putText(
                    frame,
                    str(i + 1),
                    (cx - 10, cy + 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (255, 255, 255),
                    2,
                )

            # Конвертировать в QPixmap
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
            pixmap = QPixmap.fromImage(qimg.copy())
            frames.append(pixmap)

        self.set_frames(frames)
        logger.debug(f"Generated {len(frames)} animation frames")

    def play(self) -> None:
        """Запустить анимацию."""
        if not self._frames:
            return
        self._timer.start(1000 // self._fps)

    def pause(self) -> None:
        """Поставить на паузу."""
        self._timer.stop()

    def stop(self) -> None:
        """Остановить и сбросить."""
        self._timer.stop()
        self._current_frame = 0
        if self._frames:
            self.setPixmap(self._frames[0])

    def toggle(self) -> None:
        """Переключить play/pause."""
        if self._timer.isActive():
            self.pause()
        else:
            self.play()

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def set_loop(self, loop: bool) -> None:
        self._loop = loop

    def go_to_frame(self, index: int) -> None:
        """Перейти к конкретному кадру."""
        if 0 <= index < len(self._frames):
            self._current_frame = index
            self.setPixmap(self._frames[index])
            self.frame_changed.emit(index)

    def _next_frame(self) -> None:
        """Переключить на следующий кадр."""
        if not self._frames:
            return

        self._current_frame += 1

        if self._current_frame >= len(self._frames):
            if self._loop:
                self._current_frame = 0
            else:
                self.pause()
                self.animation_finished.emit()
                return

        self.setPixmap(self._frames[self._current_frame])
        self.frame_changed.emit(self._current_frame)


class AnimatedPreviewControls(QWidget):
    """Контролы для анимированного превью."""

    def __init__(self, preview: AnimatedPreview, parent=None):
        super().__init__(parent)
        self._preview = preview
        self._setup_ui()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Кнопка play/pause
        self.play_btn = QPushButton("▶")
        self.play_btn.setMaximumWidth(30)
        self.play_btn.clicked.connect(self._toggle_play)

        # Кнопка stop
        self.stop_btn = QPushButton("■")
        self.stop_btn.setMaximumWidth(30)
        self.stop_btn.clicked.connect(self._preview.stop)

        # Слайдер скорости
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, 10)
        self.speed_slider.setValue(self._preview.fps)
        self.speed_slider.setMaximumWidth(80)
        self.speed_slider.valueChanged.connect(self._on_speed_changed)

        # Метка скорости
        self.speed_label = QLabel(f"{self._preview.fps} fps")
        self.speed_label.setMinimumWidth(40)

        # Метка кадра
        self.frame_label = QLabel("0/0")
        self.frame_label.setMinimumWidth(40)

        layout.addWidget(self.play_btn)
        layout.addWidget(self.stop_btn)
        layout.addWidget(self.speed_slider)
        layout.addWidget(self.speed_label)
        layout.addWidget(self.frame_label)
        layout.addStretch()

        # Подключить сигналы
        self._preview.frame_changed.connect(self._on_frame_changed)

    def _toggle_play(self):
        self._preview.toggle()
        self.play_btn.setText("⏸" if self._preview.is_playing() else "▶")

    def _on_speed_changed(self, value: int):
        self._preview.fps = value
        self.speed_label.setText(f"{value} fps")

    def _on_frame_changed(self, frame: int):
        total = self._preview.frame_count
        self.frame_label.setText(f"{frame + 1}/{total}")


def create_animated_preview_for_panel(panel) -> Optional[AnimatedPreview]:
    """
    Создать анимированный превью для текущих контуров панели.

    Args:
        panel: CVPanel с last_roi и last_contours

    Returns:
        AnimatedPreview или None
    """
    if panel.last_roi is None or not panel.last_contours:
        return None

    preview = AnimatedPreview()
    preview.generate_frames_from_contours(
        panel.last_roi, panel.last_contours, highlight_color=(0, 255, 0)
    )

    return preview
