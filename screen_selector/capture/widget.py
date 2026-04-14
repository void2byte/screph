"""Top-level capture widget built on the MVC capture stack."""

from __future__ import annotations

import logging
from typing import List, Optional

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from screen_selector.shared.translation import TranslationManager

from .controller import ScreenCaptureController

logger = logging.getLogger(__name__)


class ScreenCaptureWidget(QWidget):
    """Public capture widget API."""

    frame_captured = Signal(object)
    frame_selected = Signal(int)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, translation_manager: TranslationManager, parent=None):
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.controller = ScreenCaptureController(self, self.translation_manager)
        self._scroll_area: Optional[QScrollArea] = None
        self._content_widget: Optional[QWidget] = None
        self._compact_mode = False
        self.translation_manager.register_widget(self)
        self._connect_signals()
        self._setup_ui()
        self.set_compact_mode(True)
        logger.info("ScreenCaptureWidget initialized")

    def retranslate_ui(self):
        self.controller.retranslate_ui()

    def tr(self, text):
        return self.translation_manager.translate(text)

    def _connect_signals(self):
        self.controller.frame_captured.connect(self.frame_captured.emit)
        self.controller.frame_selected.connect(self.frame_selected.emit)
        self.controller.recording_started.connect(self.recording_started.emit)
        self.controller.recording_stopped.connect(self.recording_stopped.emit)
        self.controller.recording_paused.connect(self.recording_paused.emit)
        self.controller.recording_resumed.connect(self.recording_resumed.emit)
        self.controller.export_finished.connect(self.export_finished.emit)
        self.controller.error_occurred.connect(self.error_occurred.emit)

    def _setup_ui(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self._scroll_area = QScrollArea(self)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        self._content_widget = QWidget(self._scroll_area)
        content_layout = QHBoxLayout(self._content_widget)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        self.controller.setup_ui(content_layout)
        self._scroll_area.setWidget(self._content_widget)
        outer_layout.addWidget(self._scroll_area)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self.controller.set_compact_mode(self._compact_mode)

    @property
    def compact_mode(self) -> bool:
        return self._compact_mode

    def start_recording(self) -> bool:
        return self.controller.start_recording()

    def stop_recording(self) -> bool:
        return self.controller.stop_recording()

    def pause_recording(self) -> bool:
        return self.controller.pause_recording()

    def resume_recording(self) -> bool:
        return self.controller.resume_recording()

    def go_to_frame(self, frame_index: int):
        self.controller.go_to_frame(frame_index)

    def refresh_timeline_implementation(self):
        self.controller.refresh_timeline_implementation()

    def is_recording(self) -> bool:
        return self.controller.is_recording()

    def get_frame_count(self) -> int:
        return self.controller.get_frame_count()

    def get_current_frame(self) -> Optional[QPixmap]:
        return self.controller.get_current_frame()

    def get_frame(self, index: int) -> Optional[QPixmap]:
        return self.controller.get_frame(index)

    def get_frame_array(
        self, index: int, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.controller.get_frame_array(index, color_format)

    def get_current_frame_array(
        self, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.controller.get_current_frame_array(color_format)

    def get_frames_array(
        self,
        start: int = 0,
        end: Optional[int] = None,
        step: int = 1,
        color_format: str = "bgr",
    ) -> List[np.ndarray]:
        return self.controller.get_frames_array(start, end, step, color_format)

    def clear_frames(self):
        self.controller.clear_frames()

    def set_fps(self, fps: int):
        self.controller.set_fps(fps)

    def get_fps(self) -> int:
        return self.controller.get_fps()

    def set_capture_mode(self, mode: str) -> bool:
        return self.controller.set_capture_mode(mode)

    def get_capture_mode(self) -> str:
        return self.controller.get_capture_mode()

    def export_frames_png(self, directory: str) -> bool:
        return self.controller.export_frames_png(directory)

    def get_timeline_selection_snapshot(self):
        return self.controller.get_timeline_selection_snapshot()

    def apply_timeline_selection_snapshot(self, snapshot) -> None:
        self.controller.apply_timeline_selection_snapshot(snapshot)

    def start_live_source(self) -> bool:
        return self.controller.start_live_source()

    def stop_live_source(self) -> bool:
        return self.controller.stop_live_source()

    def cleanup(self):
        try:
            self.controller.cleanup()
            logger.info("ScreenCaptureWidget cleaned up")
        except Exception as exc:
            logger.error("Error cleaning ScreenCaptureWidget: %s", exc)

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)
