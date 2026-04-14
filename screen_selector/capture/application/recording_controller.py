"""Controller for screen recording into frame sequences."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from ..domain.capture_settings import normalize_capture_mode_name
from ..domain.statistics_manager import StatisticsManager

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


class RecordingController(QObject):
    """Controls screen capture for frame-based modes."""

    recording_started = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    recording_stopped = Signal()
    frame_captured = Signal(object)
    error_occurred = Signal(str)
    output_path_ready = Signal(str)

    def __init__(
        self,
        frame_manager: "FrameManager",
        statistics_manager: "StatisticsManager",
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.statistics_manager = statistics_manager
        self.capture_settings = capture_settings
        self._recording_state = "stopped"
        self._capture_timer: Optional[QTimer] = None
        self._image_sequence_processor = None
        self._current_processor = None
        self._capture_region = None
        self._setup_capture_timer()
        self._connect_signals()
        logger.info("RecordingController initialized")

    @staticmethod
    def _normalize_mode_name(mode_name: str) -> str:
        return normalize_capture_mode_name(mode_name)

    def _setup_capture_timer(self):
        self._capture_timer = QTimer()
        self._capture_timer.timeout.connect(self._capture_frame)
        self.capture_settings.fps_changed.connect(self._update_capture_interval)
        self._update_capture_interval(self.capture_settings.fps)

    def _connect_signals(self):
        self.capture_settings.mode_changed.connect(self._on_mode_changed)
        self.capture_settings.fps_changed.connect(self.statistics_manager.set_target_fps)
        self.capture_settings.image_series_settings_changed.connect(
            self._on_image_series_settings_changed
        )

    def _update_capture_interval(self, fps: int):
        interval_ms = int(1000 / fps)
        if self._capture_timer:
            self._capture_timer.setInterval(interval_ms)
        logger.debug("Capture interval updated: %sms (FPS %s)", interval_ms, fps)

    def _on_mode_changed(self, mode_name: str):
        if self._recording_state != "stopped":
            logger.warning("Cannot change mode while recording")
            return
        normalized_mode = self._normalize_mode_name(mode_name)
        self._setup_processor_for_mode(normalized_mode)
        logger.info("Capture mode switched to %s", normalized_mode)

    def _on_image_series_settings_changed(self, _settings):
        self.update_image_sequence_processor_settings()

    def _setup_processor_for_mode(self, mode_name: str):
        try:
            normalized_mode = self._normalize_mode_name(mode_name)
            if normalized_mode not in {"ram_images", "disk_images"}:
                logger.error("Unknown capture mode: %s", normalized_mode)
                normalized_mode = "ram_images"

            self._current_processor = self._get_image_sequence_processor()
            if normalized_mode == "disk_images":
                self._apply_project_output_dir_to_image_sequence_processor()

            self._apply_capture_region_to_current_processor()
        except Exception as exc:
            logger.error("Failed to configure processor for %s: %s", mode_name, exc)
            self.error_occurred.emit(f"Ошибка настройки режима захвата: {exc}")

    def _get_image_sequence_processor(self):
        if self._image_sequence_processor is None:
            try:
                from ..modes.simple.simple_capture_processor import SimpleCaptureProcessor

                image_sequence_settings = self._create_image_sequence_capture_settings()
                self._image_sequence_processor = SimpleCaptureProcessor(
                    image_sequence_settings
                )
                logger.info("Image sequence processor created")
            except ImportError as exc:
                logger.error("Failed to import SimpleCaptureProcessor: %s", exc)
                raise
        return self._image_sequence_processor

    def _create_image_sequence_capture_settings(self):
        try:
            from ..modes.simple.simple_capture_processor import (
                CaptureSettings as SimpleCaptureSettings,
            )

            settings = SimpleCaptureSettings()
            image_series = self.capture_settings.image_series_settings
            settings.fps = self.capture_settings.fps
            settings.quality = image_series.jpg_quality
            settings.format = image_series.format.upper()
            settings.max_frames = image_series.max_frames
            settings.auto_cleanup = image_series.auto_cleanup
            settings.compression_level = image_series.png_compression_level
            settings.grayscale = image_series.grayscale
            settings.channel = image_series.channel
            settings.strip_alpha = image_series.strip_alpha
            settings.filename_template = image_series.filename_template
            return settings
        except Exception as exc:
            logger.error("Failed to create image sequence settings: %s", exc)
            from ..modes.simple.simple_capture_processor import (
                CaptureSettings as SimpleCaptureSettings,
            )

            return SimpleCaptureSettings()

    def update_image_sequence_processor_settings(self):
        try:
            new_settings = self._create_image_sequence_capture_settings()
            if self._image_sequence_processor is not None:
                if hasattr(self._image_sequence_processor, "update_settings"):
                    self._image_sequence_processor.update_settings(new_settings)
                else:
                    self._image_sequence_processor.settings = new_settings
                    if (
                        self._image_sequence_processor.is_capturing
                        and not self._image_sequence_processor.is_paused
                    ):
                        interval_ms = int(1000 / new_settings.fps)
                        self._image_sequence_processor.capture_timer.setInterval(
                            interval_ms
                        )
            current_mode = self._normalize_mode_name(self.capture_settings.current_mode)
            if current_mode == "ram_images":
                self._apply_ram_storage_settings()
            elif current_mode == "disk_images":
                self._apply_project_output_dir_to_image_sequence_processor()
            logger.info("Image sequence settings updated")
        except Exception as exc:
            logger.error("Failed to update image sequence settings: %s", exc)

    def _apply_ram_storage_settings(self):
        buffer = self.capture_settings.buffer_settings
        image_series = self.capture_settings.image_series_settings
        cache_mb = min(256, max(64, int(buffer.size_mb)))
        self.frame_manager.configure_ram_storage(
            True,
            size_mb=buffer.size_mb,
            auto_flush=buffer.auto_flush,
            flush_threshold=buffer.flush_threshold,
            fmt=image_series.format.upper(),
            quality=image_series.jpg_quality,
            compression_level=image_series.png_compression_level,
            strip_alpha=image_series.strip_alpha,
            grayscale=image_series.grayscale,
            channel=image_series.channel,
            cache_size_mb=cache_mb,
        )

    def set_capture_region(self, region):
        self._capture_region = region
        self._apply_capture_region_to_current_processor()
        logger.info("Capture region set: %s", region)

    def start_recording(self):
        if self._recording_state == "recording":
            logger.warning("Recording already started")
            return

        try:
            if self._capture_region is None:
                self.error_occurred.emit("Не выбрана область захвата")
                return

            current_mode = self._normalize_mode_name(self.capture_settings.current_mode)
            self._setup_processor_for_mode(current_mode)

            if current_mode == "ram_images":
                self._apply_ram_storage_settings()
            else:
                self.frame_manager.configure_ram_storage(
                    False,
                    size_mb=0,
                    auto_flush=True,
                    flush_threshold=0.8,
                )

            if self._current_processor is None:
                self.error_occurred.emit("Не удалось инициализировать процессор захвата")
                return

            if self._recording_state == "stopped":
                self.frame_manager.clear_external_source()
                self.frame_manager.clear_frames()

            if current_mode == "disk_images":
                project_dir = self._get_project_base_dir()
                if project_dir:
                    self.output_path_ready.emit(project_dir)

            self.statistics_manager.start_recording_session(self.capture_settings.fps)
            self._capture_timer.start()
            self._recording_state = "recording"
            self.recording_started.emit()
            logger.info("Recording started in %s mode", current_mode)
        except Exception as exc:
            logger.error("Failed to start recording: %s", exc)
            self.error_occurred.emit(f"Ошибка при начале записи: {exc}")

    def pause_recording(self):
        if self._recording_state != "recording":
            logger.warning("Recording is not active")
            return
        try:
            if self._capture_timer.isActive():
                self._capture_timer.stop()
            if hasattr(self._current_processor, "pause_capture"):
                self._current_processor.pause_capture()
            self.statistics_manager.pause_recording()
            self._recording_state = "paused"
            self.recording_paused.emit()
            logger.info("Recording paused")
        except Exception as exc:
            logger.error("Failed to pause recording: %s", exc)
            self.error_occurred.emit(f"Ошибка при приостановке записи: {exc}")

    def resume_recording(self):
        if self._recording_state != "paused":
            logger.warning("Recording is not paused")
            return
        try:
            self._capture_timer.start()
            if hasattr(self._current_processor, "resume_capture"):
                self._current_processor.resume_capture()
            self.statistics_manager.resume_recording()
            self._recording_state = "recording"
            self.recording_resumed.emit()
            logger.info("Recording resumed")
        except Exception as exc:
            logger.error("Failed to resume recording: %s", exc)
            self.error_occurred.emit(f"Ошибка при возобновлении записи: {exc}")

    def stop_recording(self):
        if self._recording_state == "stopped":
            logger.warning("Recording already stopped")
            return
        try:
            if self._capture_timer.isActive():
                self._capture_timer.stop()
            if hasattr(self._current_processor, "stop_capture"):
                self._current_processor.stop_capture()
            self.statistics_manager.stop_recording()
            self._recording_state = "stopped"
            self.recording_stopped.emit()
            logger.info("Recording stopped")
        except Exception as exc:
            logger.error("Failed to stop recording: %s", exc)
            self.error_occurred.emit(f"Ошибка при остановке записи: {exc}")

    def _capture_frame(self):
        if self._recording_state != "recording":
            return
        try:
            if self._current_processor and hasattr(self._current_processor, "capture_frame"):
                frame = self._current_processor.capture_frame(self._capture_region)
                if frame is not None:
                    self._process_captured_frame(frame)
            else:
                logger.error("Current processor does not support capture_frame")
        except Exception as exc:
            logger.error("Frame capture failed: %s", exc)
            self.error_occurred.emit(f"Ошибка при захвате кадра: {exc}")

    def _process_captured_frame(self, frame):
        try:
            current_mode = self._normalize_mode_name(self.capture_settings.current_mode)
            self.frame_manager.add_frame(frame)
            self.statistics_manager.add_frame(frame)
            self.frame_captured.emit(frame)

            if current_mode == "disk_images" and hasattr(
                self._current_processor, "save_frame"
            ):
                self._current_processor.save_frame(frame)
        except Exception as exc:
            logger.error("Failed to process captured frame: %s", exc)
            self.error_occurred.emit(f"Ошибка при обработке кадра: {exc}")

    def _apply_project_output_dir_to_image_sequence_processor(self):
        try:
            if self._image_sequence_processor is None:
                return
            project_dir = self._get_project_base_dir()
            if not project_dir:
                return
            settings = self._image_sequence_processor.settings
            settings.output_dir = project_dir
            if hasattr(self._image_sequence_processor, "update_settings"):
                self._image_sequence_processor.update_settings(settings)
        except Exception as exc:
            logger.error("Failed to set project output dir: %s", exc)

    def _apply_capture_region_to_current_processor(self):
        if not self._capture_region or not self._current_processor:
            return
        try:
            if hasattr(self._current_processor, "set_capture_region"):
                try:
                    self._current_processor.set_capture_region(self._capture_region)
                except Exception:
                    region = (
                        self._capture_region.x(),
                        self._capture_region.y(),
                        self._capture_region.width(),
                        self._capture_region.height(),
                    )
                    self._current_processor.set_capture_region(region)
            elif hasattr(self._current_processor, "capturer") and hasattr(
                self._current_processor.capturer, "set_capture_region"
            ):
                region = (
                    self._capture_region.x(),
                    self._capture_region.y(),
                    self._capture_region.width(),
                    self._capture_region.height(),
                )
                self._current_processor.capturer.set_capture_region(region)
        except Exception as exc:
            logger.error("Failed to apply capture region: %s", exc)

    def _get_project_base_dir(self) -> Optional[str]:
        widget = self.parent()
        while widget:
            canvas_controller = getattr(widget, "canvas_controller", None)
            if canvas_controller:
                path = getattr(canvas_controller, "current_project_file_path", None)
                if path and os.path.exists(path):
                    return os.path.dirname(path)
            widget = widget.parent()
        return None

    @property
    def recording_state(self) -> str:
        return self._recording_state

    @property
    def is_recording(self) -> bool:
        return self._recording_state == "recording"

    @property
    def is_paused(self) -> bool:
        return self._recording_state == "paused"

    def get_current_processor(self):
        return self._current_processor

    def cleanup(self):
        try:
            if self._recording_state != "stopped":
                self.stop_recording()
            if self._capture_timer:
                self._capture_timer.stop()
                self._capture_timer = None
            if self._image_sequence_processor:
                if hasattr(self._image_sequence_processor, "cleanup"):
                    self._image_sequence_processor.cleanup()
                self._image_sequence_processor = None
            self._current_processor = None
            logger.info("RecordingController cleaned up")
        except Exception as exc:
            logger.error("Error cleaning RecordingController: %s", exc)
