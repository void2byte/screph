"""Контроллер источников захвата через OpenCV и импорта кадров с диска."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFileDialog

if TYPE_CHECKING:
    from ..domain.capture_settings import CaptureSettings, SourceSettings
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)


class SourceController(QObject):
    """Управляет источниками кадров кроме прямого screen capture."""

    preview_updated = Signal(object)  # QPixmap
    source_status_changed = Signal(str)
    source_loaded = Signal(str, int)  # source_path, frame_count
    source_type_changed = Signal(str)
    stream_started = Signal()
    stream_stopped = Signal()
    recording_started = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    recording_stopped = Signal()
    frame_captured = Signal(object)  # QPixmap
    error_occurred = Signal(str)

    LIVE_SOURCE_TYPES = {"camera", "stream"}

    def __init__(
        self,
        frame_manager: "FrameManager",
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.frame_manager = frame_manager
        self.capture_settings = capture_settings
        self._capture = None
        self._capture_timer: Optional[QTimer] = None
        self._stream_state = "stopped"
        self._recording_state = "stopped"
        self._last_preview: Optional[QPixmap] = None
        self._last_source_type = self.capture_settings.source_settings.source_type
        self._last_open_directory = os.getcwd()

        self._setup_timer()
        self._connect_signals()
        self._announce_source_state(self.capture_settings.source_settings)

    def _setup_timer(self) -> None:
        self._capture_timer = QTimer(self)
        self._capture_timer.timeout.connect(self._read_stream_frame)
        self._update_timer_interval(self.capture_settings.fps)

    def _connect_signals(self) -> None:
        self.capture_settings.fps_changed.connect(self._update_timer_interval)
        self.capture_settings.source_settings_changed.connect(
            self._on_source_settings_changed
        )

    def _update_timer_interval(self, fps: int) -> None:
        interval_ms = max(1, int(1000 / max(1, int(fps))))
        if self._capture_timer is not None:
            self._capture_timer.setInterval(interval_ms)

    def _on_source_settings_changed(self, source_settings: "SourceSettings") -> None:
        current_source_type = source_settings.source_type
        if current_source_type != self._last_source_type:
            self.source_type_changed.emit(current_source_type)
            if (
                self.is_stream_active
                and current_source_type not in self.LIVE_SOURCE_TYPES
            ):
                self.stop_live_source()
        self._last_source_type = current_source_type
        self._announce_source_state(source_settings)

    def _announce_source_state(self, source_settings: "SourceSettings") -> None:
        description = self.describe_source(source_settings)
        self.source_status_changed.emit(description)

    def describe_source(self, source_settings: Optional["SourceSettings"] = None) -> str:
        settings = source_settings or self.capture_settings.source_settings
        source_type = settings.source_type
        if source_type == "screen":
            return "Источник: экран"
        if source_type == "camera":
            return f"Источник: камера #{settings.camera_index}"
        if source_type == "video_file":
            path = settings.source_path or "не выбран"
            return f"Источник: видеофайл {path}"
        if source_type == "image_sequence":
            path = settings.source_path or "не выбрана"
            return f"Источник: папка кадров {path}"
        if source_type == "stream":
            url = settings.stream_url or "не указан"
            return f"Источник: поток {url}"
        return "Источник не выбран"

    def _resolve_backend(self, backend_name: str):
        import cv2

        normalized = str(backend_name or "auto").strip().lower()
        mapping = {
            "auto": cv2.CAP_ANY,
            "msmf": getattr(cv2, "CAP_MSMF", cv2.CAP_ANY),
            "dshow": getattr(cv2, "CAP_DSHOW", cv2.CAP_ANY),
            "ffmpeg": getattr(cv2, "CAP_FFMPEG", cv2.CAP_ANY),
            "gstreamer": getattr(cv2, "CAP_GSTREAMER", cv2.CAP_ANY),
        }
        return mapping.get(normalized, cv2.CAP_ANY)

    def _open_live_capture(self):
        import cv2

        settings = self.capture_settings.source_settings
        backend = self._resolve_backend(settings.backend)
        if settings.source_type == "camera":
            target = int(settings.camera_index)
        elif settings.source_type == "stream":
            target = settings.stream_url.strip()
            if not target:
                raise ValueError("Не указан URL потока")
        else:
            raise ValueError("Текущий источник не поддерживает live-запуск")

        capture = (
            cv2.VideoCapture(target)
            if backend == cv2.CAP_ANY
            else cv2.VideoCapture(target, backend)
        )
        if not capture or not capture.isOpened():
            raise RuntimeError("Не удалось открыть источник через OpenCV")
        return capture

    def _frame_to_pixmap(self, frame) -> Optional[QPixmap]:
        if frame is None:
            return None

        import cv2

        if len(frame.shape) == 2:
            qimage = QImage(
                frame.data,
                frame.shape[1],
                frame.shape[0],
                frame.strides[0],
                QImage.Format_Grayscale8,
            ).copy()
            return QPixmap.fromImage(qimage)

        rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        qimage = QImage(
            rgb_frame.data,
            rgb_frame.shape[1],
            rgb_frame.shape[0],
            rgb_frame.strides[0],
            QImage.Format_RGB888,
        ).copy()
        return QPixmap.fromImage(qimage)

    def _emit_preview_from_frame(self, frame) -> Optional[QPixmap]:
        pixmap = self._frame_to_pixmap(frame)
        if pixmap is None or pixmap.isNull():
            return None
        self._last_preview = pixmap
        self.preview_updated.emit(pixmap)
        if self._recording_state == "recording":
            self.frame_manager.add_frame(pixmap)
            self.frame_captured.emit(pixmap)
        return pixmap

    def _read_stream_frame(self) -> None:
        if self._capture is None or self._stream_state != "playing":
            return
        ok, frame = self._capture.read()
        if not ok or frame is None:
            self.error_occurred.emit("Не удалось прочитать кадр из live-источника")
            self.stop_live_source()
            return
        self._emit_preview_from_frame(frame)

    def open_video_file(self, file_path: Optional[str] = None) -> bool:
        try:
            if not file_path:
                file_path, _ = QFileDialog.getOpenFileName(
                    None,
                    "Открыть видео",
                    self._last_open_directory,
                    (
                        "Видео (*.mkv *.avi *.mp4 *.mov *.m4v *.webm *.mpeg *.mpg);;"
                        "Все файлы (*)"
                    ),
                )
            if not file_path:
                return False
            self._last_open_directory = os.path.dirname(file_path) or self._last_open_directory
            self.capture_settings.update_source_settings(
                source_type="video_file",
                source_path=file_path,
            )
            return self._load_external_source(file_path)
        except Exception as exc:
            logger.error("Ошибка при открытии видео: %s", exc)
            self.error_occurred.emit(f"Ошибка при открытии видео: {exc}")
            return False

    def open_image_sequence(self, directory: Optional[str] = None) -> bool:
        try:
            if not directory:
                directory = QFileDialog.getExistingDirectory(
                    None,
                    "Открыть папку кадров",
                    self._last_open_directory,
                )
            if not directory:
                return False
            self._last_open_directory = directory
            self.capture_settings.update_source_settings(
                source_type="image_sequence",
                source_path=directory,
            )
            return self._load_external_source(directory)
        except Exception as exc:
            logger.error("Ошибка при открытии папки кадров: %s", exc)
            self.error_occurred.emit(f"Ошибка при открытии папки кадров: {exc}")
            return False

    def _load_external_source(self, source_path: str) -> bool:
        self.stop_live_source()
        buffer_settings = self.capture_settings.buffer_settings
        loaded = self.frame_manager.set_external_source(
            source_path,
            buffer_settings.size_mb,
            buffer_settings.auto_flush,
            buffer_settings.flush_threshold,
        )
        if not loaded:
            self.error_occurred.emit("Не удалось подключить источник кадров")
            return False

        frame_count = self.frame_manager.get_frame_count()
        if frame_count > 0:
            first_frame = self.frame_manager.get_frame(0)
            if first_frame is not None and not first_frame.isNull():
                self._last_preview = first_frame
                self.preview_updated.emit(first_frame)
        self.source_loaded.emit(source_path, frame_count)
        self.source_status_changed.emit(self.describe_source())
        return True

    def start_live_source(self) -> bool:
        settings = self.capture_settings.source_settings
        if settings.source_type not in self.LIVE_SOURCE_TYPES:
            self.error_occurred.emit("Live-запуск доступен только для камеры и URL-потока")
            return False
        if self.is_stream_active:
            return True

        try:
            self._capture = self._open_live_capture()
            ok, frame = self._capture.read()
            if not ok or frame is None:
                raise RuntimeError("Источник открыт, но не возвращает кадры")
            self._stream_state = "playing"
            self._emit_preview_from_frame(frame)
            if self._capture_timer is not None:
                self._capture_timer.start()
            self.stream_started.emit()
            self.source_status_changed.emit(self.describe_source())
            return True
        except Exception as exc:
            logger.error("Ошибка при запуске live-источника: %s", exc)
            self._release_capture()
            self.error_occurred.emit(f"Ошибка при запуске live-источника: {exc}")
            return False

    def stop_live_source(self) -> bool:
        was_active = self.is_stream_active
        if self._capture_timer is not None:
            self._capture_timer.stop()
        self._stream_state = "stopped"
        self._release_capture()
        if self._recording_state != "stopped":
            self._recording_state = "stopped"
            self.recording_stopped.emit()
        if was_active:
            self.stream_stopped.emit()
            self.source_status_changed.emit(self.describe_source())
        return was_active

    def _release_capture(self) -> None:
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                pass
            self._capture = None

    def start_recording(self) -> bool:
        settings = self.capture_settings.source_settings
        if settings.source_type not in self.LIVE_SOURCE_TYPES:
            self.error_occurred.emit("Запись доступна только для экрана, камеры и URL-потока")
            return False
        if self._recording_state == "recording":
            return True

        if self._recording_state == "stopped":
            self.frame_manager.clear_frames()

        if not self.start_live_source():
            return False

        self._recording_state = "recording"
        self.recording_started.emit()
        return True

    def pause_recording(self) -> bool:
        if self._recording_state != "recording":
            return False
        self._recording_state = "paused"
        self.recording_paused.emit()
        return True

    def resume_recording(self) -> bool:
        if self._recording_state != "paused":
            return False
        if not self.start_live_source():
            return False
        self._recording_state = "recording"
        self.recording_resumed.emit()
        return True

    def stop_recording(self) -> bool:
        if self._recording_state == "stopped":
            return False
        self._recording_state = "stopped"
        self.recording_stopped.emit()
        return True

    def show_current_preview(self) -> None:
        if self._last_preview is not None and not self._last_preview.isNull():
            self.preview_updated.emit(self._last_preview)

    @property
    def is_stream_active(self) -> bool:
        return self._stream_state == "playing"

    @property
    def is_recording(self) -> bool:
        return self._recording_state == "recording"

    @property
    def is_paused(self) -> bool:
        return self._recording_state == "paused"

    def cleanup(self) -> None:
        self.stop_live_source()
        if self._capture_timer is not None:
            self._capture_timer.stop()
            self._capture_timer = None
