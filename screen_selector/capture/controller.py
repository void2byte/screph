"""Контроллер для виджета захвата."""

from __future__ import annotations

import logging
from typing import List, Optional

import numpy as np
from PySide6.QtCore import QObject, QRect, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.shared.translation import TranslationManager

from .application.export_controller import ExportFramesRequest, FrameExportSelection
from .application import (
    CaptureModeController,
    ExportController,
    PlaybackController,
    RecordingController,
    SourceController,
)
from .model import ScreenCaptureModel
from .view import ScreenCaptureView

logger = logging.getLogger(__name__)


class ScreenCaptureController(QObject):
    """Главный контроллер capture widget."""

    frame_captured = Signal(object)  # QPixmap
    frame_selected = Signal(int)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)

    LIVE_SOURCE_TYPES = {"camera", "stream"}

    def __init__(self, parent_widget: QWidget, translation_manager: TranslationManager):
        super().__init__(parent_widget)
        self.parent_widget = parent_widget
        self.translation_manager = translation_manager
        self.model = ScreenCaptureModel(self)
        self.view = ScreenCaptureView(parent_widget, self.translation_manager)
        self._last_output_path: Optional[str] = None
        self._init_controllers()
        self._connect_signals()
        logger.info("ScreenCaptureController инициализирован")

    def retranslate_ui(self):
        self.view.retranslate_ui()

    def set_compact_mode(self, enabled: bool = True) -> None:
        self.view.set_compact_mode(enabled)

    def tr(self, text: str) -> str:
        return self.translation_manager.translate(text)

    def _init_controllers(self):
        self.recording_controller = RecordingController(
            self.model.frame_manager,
            self.model.statistics_manager,
            self.model.capture_settings,
            self.parent_widget,
        )
        self.playback_controller = PlaybackController(
            self.model.frame_manager,
            self.model.capture_settings,
            self.parent_widget,
        )
        self.export_controller = ExportController(
            self.model.frame_manager,
            self.model.capture_settings,
            self.parent_widget,
        )
        self.capture_mode_controller = CaptureModeController(
            self.model.capture_settings,
            self.parent_widget,
        )
        self.source_controller = SourceController(
            self.model.frame_manager,
            self.model.capture_settings,
            self.parent_widget,
        )

    def _connect_signals(self):
        self.view.fps_changed.connect(self._on_fps_changed)
        self.view.record_clicked.connect(self._on_record_clicked)
        self.view.pause_clicked.connect(self._on_pause_clicked)
        self.view.stop_clicked.connect(self._on_stop_clicked)
        self.view.play_clicked.connect(self._on_play_clicked)
        self.view.prev_frame_clicked.connect(self._on_prev_frame_clicked)
        self.view.next_frame_clicked.connect(self._on_next_frame_clicked)
        self.view.first_frame_clicked.connect(self._on_first_frame_clicked)
        self.view.last_frame_clicked.connect(self._on_last_frame_clicked)
        self.view.timeline_changed.connect(self._on_timeline_changed)
        self.view.playback_speed_changed.connect(self._on_playback_speed_changed)
        self.view.loop_playback_toggled.connect(self._on_loop_playback_toggled)
        self.view.export_png_clicked.connect(self._on_export_png_clicked)
        self.view.clear_frames_clicked.connect(self._on_clear_frames_clicked)
        self.view.mode_changed.connect(self._on_mode_changed)
        self.view.buffer_settings_clicked.connect(self._on_buffer_settings_clicked)
        self.view.advanced_settings_clicked.connect(self._on_advanced_settings_clicked)
        self.view.open_folder_clicked.connect(self._on_open_folder_clicked)
        self.view.auto_save_toggled.connect(self._on_auto_save_toggled)
        self.view.source_type_changed.connect(self._on_source_type_changed)
        self.view.camera_index_changed.connect(self._on_camera_index_changed)
        self.view.source_path_changed.connect(self._on_source_path_changed)
        self.view.stream_url_changed.connect(self._on_stream_url_changed)
        self.view.backend_changed.connect(self._on_backend_changed)
        self.view.auto_start_stream_changed.connect(
            self._on_auto_start_stream_changed
        )
        self.view.open_source_requested.connect(self._on_open_source_requested)
        self.view.start_stream_requested.connect(self._on_start_stream_requested)
        self.view.stop_stream_requested.connect(self._on_stop_stream_requested)
        self.view.clear_source_requested.connect(self._on_clear_source_requested)

        self.model.frame_added.connect(self._on_frame_added)
        self.model.frames_cleared.connect(self._on_frames_cleared)
        self.model.frame_count_changed.connect(self._on_frame_count_changed)
        self.model.current_frame_changed.connect(self._on_current_frame_changed)
        self.model.fps_changed.connect(self.view.update_fps_display)
        self.model.capture_mode_changed.connect(self._on_capture_mode_changed)
        self.model.statistics_updated.connect(self.view.update_statistics)
        self.model.memory_updated.connect(self.view.update_memory_usage)
        self.model.capture_settings.playback_settings_changed.connect(
            self._on_playback_settings_updated
        )
        self.model.capture_settings.source_settings_changed.connect(
            self._on_source_settings_updated
        )

        self.recording_controller.recording_started.connect(self._on_recording_started)
        self.recording_controller.recording_stopped.connect(self._on_recording_stopped)
        self.recording_controller.recording_paused.connect(self._on_recording_paused)
        self.recording_controller.recording_resumed.connect(self._on_recording_resumed)
        self.recording_controller.frame_captured.connect(self._on_frame_captured)
        self.recording_controller.error_occurred.connect(self._on_error)
        self.recording_controller.output_path_ready.connect(self._on_output_path_ready)

        self.source_controller.recording_started.connect(self._on_recording_started)
        self.source_controller.recording_stopped.connect(self._on_recording_stopped)
        self.source_controller.recording_paused.connect(self._on_recording_paused)
        self.source_controller.recording_resumed.connect(self._on_recording_resumed)
        self.source_controller.frame_captured.connect(self._on_frame_captured)
        self.source_controller.preview_updated.connect(self.view.update_preview)
        self.source_controller.source_status_changed.connect(self.view.set_source_status)
        self.source_controller.source_loaded.connect(self._on_external_source_loaded)
        self.source_controller.source_type_changed.connect(self.view.set_source_type)
        self.source_controller.stream_started.connect(lambda: self.view.set_stream_state(True))
        self.source_controller.stream_stopped.connect(self._on_stream_stopped)
        self.source_controller.error_occurred.connect(self._on_error)

        self.playback_controller.playback_started.connect(
            lambda: self.view.set_playback_state("playing")
        )
        self.playback_controller.playback_stopped.connect(
            lambda: self.view.set_playback_state("stopped")
        )
        self.playback_controller.frame_changed.connect(self._on_playback_frame_changed)
        self.playback_controller.error_occurred.connect(self._on_error)

        self.export_controller.export_started.connect(self.view.show_export_progress)
        self.export_controller.export_progress.connect(self.view.update_export_progress)
        self.export_controller.export_finished.connect(self._on_export_finished)
        self.export_controller.error_occurred.connect(self._on_error)

        self.capture_mode_controller.mode_changed.connect(
            self._on_capture_mode_changed_internal
        )
        self.capture_mode_controller.buffer_settings_updated.connect(
            self.view.update_buffer_info
        )
        self.capture_mode_controller.error_occurred.connect(self._on_error)

        self.recording_controller.frame_captured.connect(self.frame_captured.emit)
        self.source_controller.frame_captured.connect(self.frame_captured.emit)
        self.recording_controller.recording_started.connect(self.recording_started.emit)
        self.source_controller.recording_started.connect(self.recording_started.emit)
        self.recording_controller.recording_stopped.connect(self.recording_stopped.emit)
        self.source_controller.recording_stopped.connect(self.recording_stopped.emit)
        self.recording_controller.recording_paused.connect(self.recording_paused.emit)
        self.source_controller.recording_paused.connect(self.recording_paused.emit)
        self.recording_controller.recording_resumed.connect(self.recording_resumed.emit)
        self.source_controller.recording_resumed.connect(self.recording_resumed.emit)
        self.export_controller.export_finished.connect(
            lambda success, message: self.export_finished.emit(message) if success else None
        )

    def _init_state(self):
        self.view.update_fps_display(self.model.get_fps())
        self.view.update_capture_mode(self.model.get_capture_mode())
        self.view.set_auto_save(self.model.capture_settings.auto_save)
        self._on_playback_settings_updated(self.model.capture_settings.playback_settings)
        self._on_source_settings_updated(self.model.capture_settings.source_settings)
        self.view.set_source_status(self.source_controller.describe_source())
        self.view.set_stream_state(False)
        self._set_default_capture_region()
        self._sync_preview_to_current_frame()

    def setup_ui(self, layout):
        self.view.setup_ui(layout)
        self._init_state()

    def refresh_timeline_implementation(self):
        self.view.refresh_timeline_implementation()

    def _current_source_type(self) -> str:
        return self.model.capture_settings.source_settings.source_type

    def _is_live_source(self) -> bool:
        return self._current_source_type() in self.LIVE_SOURCE_TYPES

    def _is_screen_source(self) -> bool:
        return self._current_source_type() == "screen"

    def _on_fps_changed(self, fps: int):
        self.model.set_fps(fps)

    def _on_record_clicked(self):
        if self.is_recording():
            if self.is_paused():
                self.resume_recording()
            else:
                self.pause_recording()
            return
        self.start_recording()

    def _on_pause_clicked(self):
        self.pause_recording()

    def _on_stop_clicked(self):
        self.stop_recording()

    def _on_play_clicked(self):
        self.playback_controller.toggle_playback()

    def _on_prev_frame_clicked(self):
        self.playback_controller.prev_frame()

    def _on_next_frame_clicked(self):
        self.playback_controller.next_frame()

    def _on_first_frame_clicked(self):
        self.playback_controller.first_frame()

    def _on_last_frame_clicked(self):
        self.playback_controller.last_frame()

    def _on_timeline_changed(self, frame_index: int):
        self.playback_controller.go_to_frame(frame_index)

    def _on_playback_speed_changed(self, speed: float):
        self.model.capture_settings.update_playback_settings(speed=speed)

    def _on_loop_playback_toggled(self, enabled: bool):
        self.model.capture_settings.update_playback_settings(loop=enabled)

    def _on_export_png_clicked(self):
        self.export_controller.export_png(request=self._build_export_request())

    def _build_export_request(self) -> ExportFramesRequest:
        snapshot = self.view.get_timeline_selection_snapshot()
        committed_selections = tuple(getattr(snapshot, "selections", ()) or ())
        export_selections = []
        for selection in committed_selections:
            interval = getattr(selection, "interval", None)
            if interval is None:
                continue
            export_selections.append(
                FrameExportSelection(
                    start_frame=int(getattr(interval, "normalized_start_frame", 0)),
                    end_frame=int(getattr(interval, "normalized_end_frame", 0)),
                    selection_id=str(getattr(selection, "selection_id", "")),
                    source=str(getattr(selection, "source", "timeline")),
                    label=str(getattr(selection, "label", "") or ""),
                    tags=tuple(getattr(selection, "tags", ()) or ()),
                    note=str(getattr(selection, "note", "") or ""),
                )
            )

        if export_selections:
            return ExportFramesRequest(selections=tuple(export_selections))

        active = getattr(snapshot, "active", None)
        interval = getattr(active, "interval", None)
        if interval is None or bool(getattr(active, "is_draft", False)):
            return ExportFramesRequest()
        return ExportFramesRequest(
            selection=FrameExportSelection(
                start_frame=int(getattr(interval, "normalized_start_frame", 0)),
                end_frame=int(getattr(interval, "normalized_end_frame", 0)),
                selection_id=str(getattr(active, "selection_id", "")),
                source=str(getattr(active, "source", "timeline")),
                label=str(getattr(active, "label", "") or ""),
                tags=tuple(getattr(active, "tags", ()) or ()),
                note=str(getattr(active, "note", "") or ""),
            )
        )

    def get_timeline_selection_snapshot(self):
        return self.view.get_timeline_selection_snapshot()

    def apply_timeline_selection_snapshot(self, snapshot) -> None:
        self.view.apply_timeline_selection_snapshot(snapshot)

    def _on_clear_frames_clicked(self):
        self.model.clear_frames()

    def _on_mode_changed(self, mode: str):
        self.capture_mode_controller.switch_to_mode(mode)

    def _on_buffer_settings_clicked(self):
        self.capture_mode_controller.show_buffer_settings_dialog(self.parent_widget)

    def _on_advanced_settings_clicked(self):
        self.view.show_advanced_settings(self.model.capture_settings)

    def _on_auto_save_toggled(self, enabled: bool):
        self.model.capture_settings.auto_save = enabled

    def _on_source_type_changed(self, source_type: str):
        self.model.capture_settings.update_source_settings(source_type=source_type)

    def _on_camera_index_changed(self, camera_index: int):
        self.model.capture_settings.update_source_settings(camera_index=camera_index)

    def _on_source_path_changed(self, source_path: str):
        self.model.capture_settings.update_source_settings(source_path=source_path)

    def _on_stream_url_changed(self, stream_url: str):
        self.model.capture_settings.update_source_settings(stream_url=stream_url)

    def _on_backend_changed(self, backend: str):
        self.model.capture_settings.update_source_settings(backend=backend)

    def _on_auto_start_stream_changed(self, enabled: bool):
        self.model.capture_settings.update_source_settings(auto_start_stream=enabled)

    def _on_open_source_requested(self, source_type: str, source_path: str):
        self.playback_controller.stop_playback()
        self.model.capture_settings.update_source_settings(
            source_type=source_type,
            source_path=source_path,
        )
        if source_type == "video_file":
            self.source_controller.open_video_file(source_path)
        elif source_type == "image_sequence":
            self.source_controller.open_image_sequence(source_path)

    def _on_start_stream_requested(self):
        if self._current_source_type() not in self.LIVE_SOURCE_TYPES:
            self.view.show_warning_message(
                self.tr("Для live-старта выберите камеру или поток / URL")
            )
            return
        self.source_controller.start_live_source()

    def _on_stop_stream_requested(self):
        self.source_controller.stop_live_source()
        self._sync_preview_to_current_frame()

    def _on_clear_source_requested(self):
        self.playback_controller.stop_playback()
        self.source_controller.stop_live_source()
        self.model.clear_frames()
        self.model.capture_settings.update_source_settings(
            source_type="screen",
            source_path="",
            stream_url="",
        )
        self.view.clear_preview()

    def _on_frame_added(self, _frame_index: int):
        self.view.update_frame_count_display(self.model.get_frame_count())

    def _on_frames_cleared(self):
        self.view.update_timeline(0, 0)
        self.view.update_frame_count_display(0)
        if not self.source_controller.is_stream_active:
            self.view.clear_preview()
        logger.info("Кадры очищены")

    def _on_frame_count_changed(self, frame_count: int):
        if frame_count <= 0:
            self.view.update_timeline(0, 0)
            if not self.source_controller.is_stream_active:
                self.view.clear_preview()
            return

        if self.model.frame_manager.has_external_source():
            current_frame = 0
        else:
            current_frame = max(0, frame_count - 1)

        self.view.update_timeline(current_frame, frame_count)
        self.model.set_current_frame(current_frame)
        logger.debug("Количество кадров изменено: %s", frame_count)

    def _on_current_frame_changed(self, frame_index: int):
        self.view.update_timeline_position(frame_index)
        self.frame_selected.emit(frame_index)
        if not self.source_controller.is_stream_active:
            self._sync_preview_to_current_frame()

    def _on_capture_mode_changed(self, _old_mode: str, new_mode: str):
        self.view.update_capture_mode(new_mode)

    def _on_recording_started(self):
        self.view.set_recording_state("recording")
        if not self._is_screen_source():
            self.model.start_recording_session()

    def _on_recording_stopped(self):
        self.view.set_recording_state("stopped")
        if not self._is_screen_source():
            self.model.end_recording_session()
        if not self.source_controller.is_stream_active:
            self._sync_preview_to_current_frame()

    def _on_recording_paused(self):
        self.view.set_recording_state("paused")
        if not self._is_screen_source():
            self.model.pause_recording_session()

    def _on_recording_resumed(self):
        self.view.set_recording_state("recording")
        if not self._is_screen_source():
            self.model.resume_recording_session()

    def _on_frame_captured(self, frame: QPixmap):
        self.model.update_frame_stats(frame)
        self.view.update_preview(frame)

    def _on_playback_frame_changed(self, frame_index: int):
        self.model.set_current_frame(frame_index)

    def _on_export_finished(self, success: bool, message: str):
        self.view.show_export_progress(False)
        if success:
            self.view.show_info_message(message)
        else:
            self.view.show_warning_message(message)

    def _on_external_source_loaded(self, source_path: str, frame_count: int):
        self._last_output_path = source_path
        self.view.update_output_path(source_path)
        self.view.update_timeline(0, frame_count)
        self.model.set_current_frame(0)
        self._sync_preview_to_current_frame()

    def _on_stream_stopped(self):
        self.view.set_stream_state(False)
        if self.model.get_frame_count() > 0:
            self._sync_preview_to_current_frame()

    def _on_capture_mode_changed_internal(self, _old_mode: str, new_mode: str):
        self.model.set_capture_mode(new_mode)

    def _on_playback_settings_updated(self, playback_settings):
        self.playback_controller.set_playback_speed(playback_settings.speed)
        self.playback_controller.set_loop_playback(playback_settings.loop)
        self.view.set_playback_speed(playback_settings.speed)
        self.view.set_loop_playback(playback_settings.loop)

    def _on_source_settings_updated(self, source_settings):
        self.view.set_source_type(source_settings.source_type)
        self.view.set_source_path(source_settings.source_path)
        self.view.set_stream_url(source_settings.stream_url)
        self.view.set_camera_index(source_settings.camera_index)
        self.view.set_source_backend(source_settings.backend)
        self.view.set_auto_start_stream(source_settings.auto_start_stream)
        self.view.set_source_status(self.source_controller.describe_source(source_settings))

    def _on_output_path_ready(self, output_path: str):
        self._last_output_path = output_path
        self.view.update_output_path(output_path)

    def _on_open_folder_clicked(self):
        if self._last_output_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._last_output_path))

    def _on_error(self, error_message: str):
        self.view.show_error_message(error_message)
        self.error_occurred.emit(error_message)

    def _sync_preview_to_current_frame(self):
        frame = self.model.get_current_frame()
        if frame is None or frame.isNull():
            self.view.clear_preview()
        else:
            self.view.update_preview(frame)

    def _set_default_capture_region(self):
        try:
            screen = QApplication.primaryScreen()
            if not screen:
                return
            geometry = screen.geometry()
            capture_region = QRect(
                geometry.x(),
                geometry.y(),
                geometry.width(),
                geometry.height(),
            )
            self.recording_controller.set_capture_region(capture_region)
        except Exception as exc:
            logger.error("Ошибка при установке области захвата по умолчанию: %s", exc)

    def start_recording(self) -> bool:
        if self._is_screen_source():
            self.recording_controller.start_recording()
            return self.recording_controller.is_recording
        if self._is_live_source():
            return self.source_controller.start_recording()
        self.view.show_warning_message(
            self.tr("Для видеофайла и папки кадров доступно воспроизведение, а не запись")
        )
        return False

    def stop_recording(self) -> bool:
        if self._is_screen_source():
            self.recording_controller.stop_recording()
            return not self.recording_controller.is_recording
        if self._is_live_source():
            return self.source_controller.stop_recording()
        return False

    def pause_recording(self) -> bool:
        if self._is_screen_source():
            self.recording_controller.pause_recording()
            return self.recording_controller.is_paused
        if self._is_live_source():
            return self.source_controller.pause_recording()
        return False

    def resume_recording(self) -> bool:
        if self._is_screen_source():
            self.recording_controller.resume_recording()
            return self.recording_controller.is_recording
        if self._is_live_source():
            return self.source_controller.resume_recording()
        return False

    def go_to_frame(self, frame_index: int):
        self.playback_controller.go_to_frame(frame_index)

    def is_recording(self) -> bool:
        if self._is_live_source():
            return self.source_controller.is_recording
        return self.recording_controller.is_recording

    def is_paused(self) -> bool:
        if self._is_live_source():
            return self.source_controller.is_paused
        return self.recording_controller.is_paused

    def get_frame_count(self) -> int:
        return self.model.get_frame_count()

    def get_current_frame(self) -> Optional[QPixmap]:
        return self.model.get_current_frame()

    def get_frame(self, index: int) -> Optional[QPixmap]:
        return self.model.get_frame(index)

    def get_frame_array(
        self, index: int, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.model.get_frame_array(index, color_format)

    def get_current_frame_array(
        self, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.model.get_current_frame_array(color_format)

    def get_frames_array(
        self,
        start: int = 0,
        end: Optional[int] = None,
        step: int = 1,
        color_format: str = "bgr",
    ) -> List[np.ndarray]:
        return self.model.get_frames_array(start, end, step, color_format)

    def get_current_frame_number(self) -> int:
        return self.model.get_current_frame_number()

    def clear_frames(self):
        self.model.clear_frames()

    def set_fps(self, fps: int):
        self.model.set_fps(fps)

    def get_fps(self) -> int:
        return self.model.get_fps()

    def set_capture_mode(self, mode: str) -> bool:
        return self.capture_mode_controller.switch_to_mode(mode)

    def get_capture_mode(self) -> str:
        return self.model.get_capture_mode()

    def export_frames_png(self, directory: str) -> bool:
        return self.export_controller.export_png(directory)

    def start_live_source(self) -> bool:
        return self.source_controller.start_live_source()

    def stop_live_source(self) -> bool:
        return self.source_controller.stop_live_source()

    def get_recording_duration(self) -> float:
        return self.model.get_recording_duration()

    def get_statistics(self) -> dict:
        return self.model.get_statistics()

    def cleanup(self):
        try:
            if self.recording_controller.is_recording:
                self.recording_controller.stop_recording()
            if self.source_controller.is_recording or self.source_controller.is_stream_active:
                self.source_controller.stop_live_source()
            if self.playback_controller.is_playing:
                self.playback_controller.stop_playback()

            self.recording_controller.cleanup()
            self.source_controller.cleanup()
            self.playback_controller.cleanup()
            self.export_controller.cleanup()
            self.capture_mode_controller.cleanup()
            self.view.cleanup()
            self.model.cleanup()
            logger.info("ScreenCaptureController очищен")
        except Exception as exc:
            logger.error("Ошибка при очистке ScreenCaptureController: %s", exc)
