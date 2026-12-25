"""
Animated preview of segments.

Shows each found segment highlighted in turn,
with speed control and pause.
"""

from typing import List, Optional
import numpy as np
import cv2

from PySide6.QtCore import QEvent, QTimer, Signal, Qt
from PySide6.QtWidgets import QWidget, QLabel, QHBoxLayout, QSlider, QPushButton
from PySide6.QtGui import QPixmap, QImage
from ui_common.icons import set_icon_text

from ..utils import get_logger

logger = get_logger(__name__)


class AnimatedPreview(QLabel):
    """
    Animated segment preview widget.

    Shows frames that highlight each segment in turn.

    Signals:
        frame_changed: The current frame changed (int)
        animation_finished: The animation completed a cycle
    """

    frame_changed = Signal(int)
    animation_finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._frames: List[QPixmap] = []
        self._current_frame = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._next_frame)
        self._fps = 2  # Frames per second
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
        """Set the animation frames."""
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
        Generate frames from contours.

        Args:
            base_image: Source image (BGR)
            contours: List of contours
            highlight_color: Highlight color (BGR)
            dim_factor: Darkening factor for inactive areas
        """
        if not contours:
            return

        frames = []
        h, w = base_image.shape[:2]

        for i, contour in enumerate(contours):
            # Create a frame with a darkened background
            frame = (base_image * dim_factor).astype(np.uint8)

            # Create a mask for the current contour
            mask = np.zeros((h, w), dtype=np.uint8)
            cv2.drawContours(mask, [contour], -1, 255, -1)

            # Apply the source image where the mask is
            frame[mask > 0] = base_image[mask > 0]

            # Draw the contour
            cv2.drawContours(frame, [contour], -1, highlight_color, 2)

            # Add the number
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

            # Convert to QPixmap
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
            pixmap = QPixmap.fromImage(qimg.copy())
            frames.append(pixmap)

        self.set_frames(frames)
        logger.debug(f"Generated {len(frames)} animation frames")

    def play(self) -> None:
        """Start the animation."""
        if not self._frames:
            return
        self._timer.start(1000 // self._fps)

    def pause(self) -> None:
        """Pause."""
        self._timer.stop()

    def stop(self) -> None:
        """Stop and reset."""
        self._timer.stop()
        self._current_frame = 0
        if self._frames:
            self.setPixmap(self._frames[0])

    def toggle(self) -> None:
        """Toggle play/pause."""
        if self._timer.isActive():
            self.pause()
        else:
            self.play()

    def is_playing(self) -> bool:
        return self._timer.isActive()

    def set_loop(self, loop: bool) -> None:
        self._loop = loop

    def go_to_frame(self, index: int) -> None:
        """Go to a specific frame."""
        if 0 <= index < len(self._frames):
            self._current_frame = index
            self.setPixmap(self._frames[index])
            self.frame_changed.emit(index)

    def _next_frame(self) -> None:
        """Switch to the next frame."""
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
    """Controls for the animated preview."""

    def __init__(self, preview: AnimatedPreview, parent=None):
        super().__init__(parent)
        self._preview = preview
        self._setup_ui()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        # Play/pause button
        self.play_btn = QPushButton()
        self.play_btn.setMaximumWidth(30)
        self.play_btn.clicked.connect(self._toggle_play)

        # Stop button
        self.stop_btn = QPushButton()
        self.stop_btn.setMaximumWidth(30)
        self.stop_btn.clicked.connect(self._preview.stop)
        self.stop_btn.clicked.connect(self.retranslate_ui)

        # Speed slider
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, 10)
        self.speed_slider.setValue(self._preview.fps)
        self.speed_slider.setMaximumWidth(80)
        self.speed_slider.valueChanged.connect(self._on_speed_changed)

        # Speed label
        self.speed_label = QLabel(f"{self._preview.fps} fps")
        self.speed_label.setMinimumWidth(40)

        # Frame label
        self.frame_label = QLabel("0/0")
        self.frame_label.setMinimumWidth(40)

        layout.addWidget(self.play_btn)
        layout.addWidget(self.stop_btn)
        layout.addWidget(self.speed_slider)
        layout.addWidget(self.speed_label)
        layout.addWidget(self.frame_label)
        layout.addStretch()

        # Connect signals
        self._preview.frame_changed.connect(self._on_frame_changed)
        self._preview.animation_finished.connect(self.retranslate_ui)
        self.retranslate_ui()

    def _toggle_play(self):
        self._preview.toggle()
        self.retranslate_ui()

    def retranslate_ui(self):
        playing = self._preview.is_playing()
        self.play_btn.setToolTip(self.tr("Пауза") if playing else self.tr("Воспроизвести"))
        self.stop_btn.setToolTip(self.tr("Остановить"))
        set_icon_text(self.play_btn, "", glyph="pause" if playing else "play")
        set_icon_text(self.stop_btn, "", glyph="stop")

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _on_speed_changed(self, value: int):
        self._preview.fps = value
        self.speed_label.setText(f"{value} fps")

    def _on_frame_changed(self, frame: int):
        total = self._preview.frame_count
        self.frame_label.setText(f"{frame + 1}/{total}")


def create_animated_preview_for_panel(panel) -> Optional[AnimatedPreview]:
    """
    Create an animated preview for the panel's current contours.

    Args:
        panel: CVPanel with last_roi and last_contours

    Returns:
        AnimatedPreview, or None
    """
    if panel.last_roi is None or not panel.last_contours:
        return None

    preview = AnimatedPreview()
    preview.generate_frames_from_contours(
        panel.last_roi, panel.last_contours, highlight_color=(0, 255, 0)
    )

    return preview
