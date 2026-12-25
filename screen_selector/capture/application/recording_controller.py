"""Controller for screen recording into frame sequences."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QCoreApplication, QObject, QRect, QTimer, Signal

from ..domain.statistics_manager import StatisticsManager
from screph_capture.contracts import CaptureBackendError
from .capture_start_gate import CaptureStartGate

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


class RecordingController(QObject):
    """Controls screen capture for frame-based modes."""

    recording_started = Signal()
    recording_starting = Signal()
    recording_start_aborted = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    recording_stopped = Signal()
    frame_captured = Signal(object)
    error_occurred = Signal(str)
    capture_failed = Signal(str)
    output_path_ready = Signal(str)

    def __init__(
        self,
        frame_manager: "FrameManager",
        statistics_manager: "StatisticsManager",
        capture_settings: "CaptureSettings",
        parent=None,
        *,
        window_session=None,
        window_usage=None,
        desktop_usage=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.statistics_manager = statistics_manager
        self.capture_settings = capture_settings
        self.window_capture_session = window_session
        self.window_capture_usage = window_usage
        self.desktop_capture_usage = desktop_usage
        self._recording_state = "stopped"
        self._session_output_dir: str | None = None
        self._storage_finalizing = False
        self._closed = False
        self._capture_timer: Optional[QTimer] = None
        self._image_sequence_processor = None
        self._current_processor = None
        self._capture_region = None
        self._start_gate = CaptureStartGate(self)
        self._setup_capture_timer()
        self._connect_signals()
        self.frame_manager.storage_failed.connect(self._on_storage_failed)
        self.frame_manager.storage_settled.connect(self._on_storage_settled)
        logger.info("RecordingController initialized")

    def _setup_capture_timer(self):
        self._capture_timer = QTimer(self)
        self._capture_timer.timeout.connect(self._capture_frame)
        self.capture_settings.fps_changed.connect(self._update_capture_interval)
        self._update_capture_interval(self.capture_settings.fps)

    def _connect_signals(self):
        self.capture_settings.fps_changed.connect(self.statistics_manager.set_target_fps)
        self.capture_settings.image_series_settings_changed.connect(
            self._on_image_series_settings_changed
        )

    def _update_capture_interval(self, fps: int):
        if self._closed:
            return
        interval_ms = max(1, int(1000 / max(1, fps)))
        if self._capture_timer:
            self._capture_timer.setInterval(interval_ms)
        if self._image_sequence_processor is not None:
            self.update_image_sequence_processor_settings()
        logger.debug("Capture interval updated: %sms (FPS %s)", interval_ms, fps)

    def _on_image_series_settings_changed(self, _settings):
        self.update_image_sequence_processor_settings()

    def _setup_processor(self):
        self._current_processor = self._get_image_sequence_processor()
        self._apply_capture_region_to_current_processor()

    def _get_image_sequence_processor(self):
        if self._image_sequence_processor is None:
            from ..modes.native_capture_processor import NativeCaptureProcessor

            image_sequence_settings = self._create_image_sequence_capture_settings()
            self._image_sequence_processor = NativeCaptureProcessor(
                image_sequence_settings,
                capture_settings=self.capture_settings,
                desktop_session=(self.desktop_capture_usage.lease(fps=image_sequence_settings.fps)
                                 if self.desktop_capture_usage is not None else None),
                window_session=self.window_capture_session,
                window_usage=self.window_capture_usage,
            )
            self._image_sequence_processor.error_occurred.connect(self.error_occurred.emit)
            logger.info("Image sequence processor created")
        return self._image_sequence_processor

    def _create_image_sequence_capture_settings(self):
        from ..modes.simple.simple_capture_processor import CaptureSettings as SimpleCaptureSettings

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
        if self._image_sequence_processor is not None:
            settings.output_dir = self._image_sequence_processor.settings.output_dir
        return settings

    def update_image_sequence_processor_settings(self):
        if self._closed:
            return
        try:
            new_settings = self._create_image_sequence_capture_settings()
            if self._image_sequence_processor is not None:
                self._image_sequence_processor.update_settings(new_settings)
            logger.info("Image sequence settings updated")
        except Exception as exc:
            logger.exception("Failed to update image sequence settings")
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка обновления настроек захвата: {exc}",
            ).format(exc=exc))

    def _configure_storage(self):
        buffer = self.capture_settings.buffer_settings
        image_series = self.capture_settings.image_series_settings
        self.frame_manager.configure_storage(
            memory_limit_mb=min(1024, max(1, int(buffer.size_mb))),
            fmt=image_series.format.upper(),
            quality=image_series.jpg_quality,
            compression_level=image_series.png_compression_level,
            strip_alpha=image_series.strip_alpha,
            grayscale=image_series.grayscale,
            channel=image_series.channel,
            filename_template=image_series.filename_template,
        )

    def set_capture_region(self, region):
        updated = QRect(region) if region is not None else None
        if updated is not None and self._current_processor is not None:
            self._current_processor.set_capture_region(QRect(updated))
        self._capture_region = updated
        logger.info("Capture region set: %s", region)

    def capture_region_snapshot(self):
        """Return the current logical Capture region for exact owner projection."""

        return QRect(self._capture_region) if self._capture_region is not None else None

    @property
    def capture_backend_id(self) -> str | None:
        return self._current_processor.desktop_backend_id if self._current_processor is not None else None

    def retry_capture(self, backend_id: str | None) -> None:
        if self._closed or self._recording_state != "stopped":
            return
        self._current_processor.select_retry_backend(backend_id)
        self.start_recording()

    def start_recording(self, *, replace_external=False):
        if self.frame_manager.has_external_source() and not replace_external:
            self.error_occurred.emit(self.tr("Подтвердите замену файлового таймлайна перед записью"))
            return
        if self._closed:
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Контроллер записи закрыт",
            ))
            return
        if self._storage_finalizing:
            self.error_occurred.emit(self.tr("Сохранение предыдущей записи ещё не завершено"))
            return
        if self._recording_state in {"starting", "recording"}:
            logger.warning("Recording already started")
            return
        if self._recording_state == "paused":
            self.resume_recording()
            return

        self._start_timeline_identity = (self.frame_manager.timeline_id, self.frame_manager.timeline_revision)

        try:
            if self._capture_region is None:
                self.error_occurred.emit(QCoreApplication.translate(
                    "CaptureMessages",
                    "Не выбрана область захвата",
                ))
                return

            self._session_output_dir = None
            self._setup_processor()

            self._recording_state = "starting"
            self.recording_starting.emit()
            if self._recording_state != "starting":
                return
            self._start_gate.start(
                lambda: self._current_processor.prepare_capture(self._capture_region),
                self._complete_start,
                self._fail_start,
            )
        except Exception as exc:
            self._fail_start(exc)

    def _complete_start(self):
        if (self.frame_manager.timeline_id, self.frame_manager.timeline_revision) != self._start_timeline_identity:
            self._fail_start(RuntimeError("Timeline changed during recording start"))
            return
        self._configure_storage()
        self._session_output_dir = str(self.frame_manager.begin_storage_series(
            output_dir=self._get_project_base_dir(), replace_frames=True,
        ))
        if self._recording_state != "starting":
            self._storage_finalizing = True
            self.frame_manager.finish_storage()
            return
        self._storage_finalizing = False
        self.output_path_ready.emit(self._session_output_dir)

        self.statistics_manager.start_recording_session(self.capture_settings.fps)
        self._recording_state = "recording"
        self._capture_timer.start()
        self.recording_started.emit()
        logger.info("Recording started")

    def _fail_start(self, exc):
        logger.error("Failed to start recording: %s", exc)
        self._start_gate.cancel()
        self._capture_timer.stop()
        self._recording_state = "stopped"
        if self._session_output_dir is not None:
            self._storage_finalizing = True
            self.frame_manager.finish_storage()
        if self._current_processor is not None:
            try:
                self._current_processor.stop_capture()
            except Exception:
                logger.exception(
                    "Failed to release capture backend after start failure"
                )
        self.recording_start_aborted.emit()
        signal = self.capture_failed if isinstance(exc, CaptureBackendError) else self.error_occurred
        signal.emit(QCoreApplication.translate(
            "CaptureMessages",
            "Ошибка при начале записи: {exc}",
        ).format(exc=exc))

    def pause_recording(self):
        if self._recording_state != "recording":
            logger.warning("Recording is not active")
            return
        try:
            if self._capture_timer.isActive():
                self._capture_timer.stop()
            self._recording_state = "paused"
            self.statistics_manager.pause_recording()
            self.recording_paused.emit()
            logger.info("Recording paused")
        except Exception as exc:
            logger.error("Failed to pause recording: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при приостановке записи: {exc}",
            ).format(exc=exc))

    def resume_recording(self):
        if self._recording_state != "paused":
            logger.warning("Recording is not paused")
            return
        try:
            self.statistics_manager.resume_recording()
            self._recording_state = "recording"
            self._capture_timer.start()
            self.recording_resumed.emit()
            logger.info("Recording resumed")
        except Exception as exc:
            logger.error("Failed to resume recording: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при возобновлении записи: {exc}",
            ).format(exc=exc))

    def stop_recording(self):
        if self._recording_state in {"stopped", "stopping"}:
            logger.warning("Recording already stopped")
            return
        try:
            was_starting = self._recording_state == "starting"
            self._start_gate.cancel()
            if self._capture_timer.isActive():
                self._capture_timer.stop()
            self._recording_state = "stopped" if was_starting else "stopping"
            if not was_starting:
                self._storage_finalizing = True
                self.frame_manager.finish_storage()
            if self._current_processor is not None:
                try:
                    self._current_processor.stop_capture()
                except Exception as exc:
                    logger.exception("Failed to release capture backend")
                    self.error_occurred.emit(
                        QCoreApplication.translate(
                            "CaptureMessages",
                            "Ошибка при освобождении backend захвата: {exc}",
                        ).format(exc=exc)
                    )
            if not was_starting:
                self.statistics_manager.stop_recording()
            else:
                self.recording_start_aborted.emit()
            logger.info("Recording stopped")
        except Exception as exc:
            logger.error("Failed to stop recording: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при остановке записи: {exc}",
            ).format(exc=exc))

    def _capture_frame(self):
        if self._recording_state != "recording":
            return
        try:
            frame = self._current_processor.capture_frame(self._capture_region)
            if frame is not None:
                self._process_captured_frame(frame)
        except Exception as exc:
            logger.error("Frame capture failed: %s", exc)
            self.stop_recording()
            signal = self.capture_failed if isinstance(exc, CaptureBackendError) else self.error_occurred
            signal.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при захвате кадра: {exc}",
            ).format(exc=exc))

    def _process_captured_frame(self, frame):
        if self._recording_state != "recording":
            return
        try:
            self.frame_manager.add_frame(
                frame,
                metadata=self._current_capture_frame_metadata(),
            )
            self.statistics_manager.add_frame(frame)
            self.frame_captured.emit(frame)

        except Exception as exc:
            logger.error("Failed to process captured frame: %s", exc)
            self.stop_recording()
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при обработке кадра: {exc}",
            ).format(exc=exc))

    def _current_capture_frame_metadata(self) -> dict:
        return self._current_processor.get_last_frame_context()

    def _on_storage_failed(self, message: str) -> None:
        if self._recording_state in {"recording", "paused"}:
            self.stop_recording()
            self.error_occurred.emit(self.tr("Ошибка сохранения кадра: {error}").format(error=message))
        elif self._storage_finalizing:
            self.error_occurred.emit(self.tr("Ошибка сохранения кадра: {error}").format(error=message))

    def _on_storage_settled(self) -> None:
        was_finalizing = self._storage_finalizing
        self._storage_finalizing = False
        if was_finalizing and self._recording_state == "stopping":
            self._recording_state = "stopped"
            self.recording_stopped.emit()

    def _apply_capture_region_to_current_processor(self):
        if not self._capture_region or not self._current_processor:
            return
        self._current_processor.set_capture_region(QRect(self._capture_region))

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

    def get_recording_output_dir(self) -> Optional[str]:
        return self._session_output_dir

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
        self._closed = True
        self._start_gate.cancel()
        try:
            if self._recording_state != "stopped":
                self.stop_recording()
            if self._capture_timer:
                self._capture_timer.stop()
            if self._image_sequence_processor:
                self._image_sequence_processor.cleanup()
                self._image_sequence_processor = None
            self._current_processor = None
            logger.info("RecordingController cleaned up")
        except Exception as exc:
            logger.error("Error cleaning RecordingController: %s", exc)
