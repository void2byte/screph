"""View wrapper around capture UI components."""

from __future__ import annotations

from ui_common import notifications

import logging
from typing import Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from screen_selector.shared.translation import TranslationManager

from .domain.capture_settings import CaptureSettings, CaptureScopeSettings
from .settings.settings_window import AdvancedSettingsWindow
from .ui import UIComponentsManager

logger = logging.getLogger(__name__)


class ScreenCaptureView(QObject):
    """Bridges the UI manager and controller-level signals."""

    fps_changed = Signal(int)
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    play_clicked = Signal()
    prev_frame_clicked = Signal()
    next_frame_clicked = Signal()
    first_frame_clicked = Signal()
    last_frame_clicked = Signal()
    timeline_changed = Signal(int)
    timeline_track_item_clicked = Signal(str, object)
    timeline_presentation_host_changed = Signal(object)
    timeline_selection_changed = Signal()
    timeline_clip_remove_requested = Signal(object)
    timeline_clip_describe_requested = Signal(object)
    timeline_clip_reorder_requested = Signal(object)
    timeline_media_clear_requested = Signal()
    timeline_frame_image_attach_requested = Signal(int, str)
    timeline_frame_layout_edit_requested = Signal(int, str)
    playback_speed_changed = Signal(float)
    loop_playback_toggled = Signal(bool)
    export_png_clicked = Signal()
    export_video_clicked = Signal()
    clear_frames_clicked = Signal()
    mode_changed = Signal(str)
    recording_strategy_changed = Signal(str)
    action_cv_delegate_changed = Signal(bool)
    action_cv_manual_run_requested = Signal()
    action_cv_cancel_requested = Signal()
    buffer_settings_clicked = Signal()
    advanced_settings_clicked = Signal()
    timeline_settings_clicked = Signal()
    # The project storage page of the main settings window (capture frame actions, timeline settings).
    storage_settings_clicked = Signal()
    settings_applied = Signal(dict)
    settings_saved = Signal(dict)
    open_folder_clicked = Signal()
    auto_save_toggled = Signal(bool)
    source_type_changed = Signal(str)
    camera_index_changed = Signal(int)
    source_path_changed = Signal(str)
    stream_url_changed = Signal(str)
    backend_changed = Signal(str)
    auto_start_stream_changed = Signal(bool)
    open_source_requested = Signal(str, object)
    cancel_import_requested = Signal()
    start_stream_requested = Signal()
    stop_stream_requested = Signal()
    clear_source_requested = Signal()
    delete_selected_frames_requested = Signal()
    capture_scope_changed = Signal(str)
    capture_scope_target_changed = Signal(dict)
    capture_scope_cursor_changed = Signal(bool)

    def __init__(self, parent_widget: QWidget, translation_manager: TranslationManager):
        super().__init__(parent_widget)
        self.parent_widget = parent_widget
        self.translation_manager = translation_manager
        self.ui_manager = UIComponentsManager(parent_widget, translation_manager)
        self._advanced_settings_window: Optional[AdvancedSettingsWindow] = None
        self.translation_manager.register_widget(self)
        self._connect_ui_signals()
        logger.info("ScreenCaptureView initialized")

    def retranslate_ui(self):
        self.ui_manager.retranslate_ui()

    def bind_clip_groups(self, controller) -> None:
        self.ui_manager.bind_clip_groups(controller)

    def set_compact_mode(self, enabled: bool = True):
        self.ui_manager.set_compact_mode(enabled)

    def cleanup(self):
        if self._advanced_settings_window is not None:
            self._advanced_settings_window.close()
            self._advanced_settings_window = None
        self.ui_manager.cleanup()

    def _connect_ui_signals(self):
        self.ui_manager.timeline_selection_changed.connect(
            self.timeline_selection_changed.emit
        )
        self.ui_manager.fps_changed.connect(self.fps_changed.emit)
        self.ui_manager.record_clicked.connect(self.record_clicked.emit)
        self.ui_manager.pause_clicked.connect(self.pause_clicked.emit)
        self.ui_manager.stop_clicked.connect(self.stop_clicked.emit)
        self.ui_manager.play_clicked.connect(self.play_clicked.emit)
        self.ui_manager.prev_frame_clicked.connect(self.prev_frame_clicked.emit)
        self.ui_manager.next_frame_clicked.connect(self.next_frame_clicked.emit)
        self.ui_manager.first_frame_clicked.connect(self.first_frame_clicked.emit)
        self.ui_manager.last_frame_clicked.connect(self.last_frame_clicked.emit)
        self.ui_manager.timeline_changed.connect(self.timeline_changed.emit)
        self.ui_manager.timeline_track_item_clicked.connect(
            self.timeline_track_item_clicked.emit
        )
        self.ui_manager.timeline_presentation_host_changed.connect(
            self.timeline_presentation_host_changed.emit
        )
        self.ui_manager.timeline_clip_remove_requested.connect(
            self.timeline_clip_remove_requested.emit
        )
        self.ui_manager.timeline_clip_describe_requested.connect(
            self.timeline_clip_describe_requested.emit
        )
        self.ui_manager.timeline_clip_reorder_requested.connect(
            self.timeline_clip_reorder_requested.emit
        )
        self.ui_manager.timeline_media_clear_requested.connect(
            self.timeline_media_clear_requested.emit
        )
        self.ui_manager.timeline_frame_image_attach_requested.connect(
            self.timeline_frame_image_attach_requested.emit
        )
        self.ui_manager.timeline_frame_layout_edit_requested.connect(
            self.timeline_frame_layout_edit_requested.emit
        )
        self.ui_manager.playback_speed_changed.connect(
            self.playback_speed_changed.emit
        )
        self.ui_manager.loop_playback_toggled.connect(
            self.loop_playback_toggled.emit
        )
        self.ui_manager.export_png_clicked.connect(self.export_png_clicked.emit)
        self.ui_manager.export_video_clicked.connect(self.export_video_clicked.emit)
        self.ui_manager.clear_frames_clicked.connect(self.clear_frames_clicked.emit)
        self.ui_manager.mode_changed.connect(self.mode_changed.emit)
        self.ui_manager.recording_strategy_changed.connect(
            self.recording_strategy_changed.emit
        )
        self.ui_manager.action_cv_delegate_changed.connect(
            self.action_cv_delegate_changed.emit
        )
        self.ui_manager.action_cv_manual_run_requested.connect(
            self.action_cv_manual_run_requested.emit
        )
        self.ui_manager.action_cv_cancel_requested.connect(
            self.action_cv_cancel_requested.emit
        )
        self.ui_manager.buffer_settings_clicked.connect(
            self.buffer_settings_clicked.emit
        )
        self.ui_manager.advanced_settings_clicked.connect(
            self.advanced_settings_clicked.emit
        )
        self.ui_manager.timeline_settings_clicked.connect(
            self.timeline_settings_clicked.emit
        )
        self.ui_manager.storage_settings_clicked.connect(
            self.storage_settings_clicked.emit
        )
        self.ui_manager.open_folder_clicked.connect(self.open_folder_clicked.emit)
        self.ui_manager.auto_save_toggled.connect(self.auto_save_toggled.emit)
        self.ui_manager.source_type_changed.connect(self.source_type_changed.emit)
        self.ui_manager.camera_index_changed.connect(self.camera_index_changed.emit)
        self.ui_manager.source_path_changed.connect(self.source_path_changed.emit)
        self.ui_manager.stream_url_changed.connect(self.stream_url_changed.emit)
        self.ui_manager.backend_changed.connect(self.backend_changed.emit)
        self.ui_manager.auto_start_stream_changed.connect(
            self.auto_start_stream_changed.emit
        )
        self.ui_manager.open_source_requested.connect(self.open_source_requested.emit)
        self.ui_manager.cancel_import_requested.connect(self.cancel_import_requested.emit)
        self.ui_manager.start_stream_requested.connect(
            self.start_stream_requested.emit
        )
        self.ui_manager.stop_stream_requested.connect(self.stop_stream_requested.emit)
        self.ui_manager.clear_source_requested.connect(
            self.clear_source_requested.emit
        )
        self.ui_manager.delete_selected_frames_requested.connect(
            self.delete_selected_frames_requested.emit
        )
        self.ui_manager.capture_scope_changed.connect(self.capture_scope_changed.emit)
        self.ui_manager.capture_scope_target_changed.connect(
            self.capture_scope_target_changed.emit
        )
        self.ui_manager.capture_scope_cursor_changed.connect(
            self.capture_scope_cursor_changed.emit
        )

    def setup_ui(self, layout: QVBoxLayout):
        layout.setContentsMargins(0, 0, 0, 0)
        self.ui_manager.setup_ui(layout)
        self.set_recording_state("stopped")
        self.set_playback_state(False)

    def set_recording_state(self, state: str):
        self.ui_manager.set_recording_state(state)

    def set_capture_scope_settings(self, settings: CaptureScopeSettings):
        self.ui_manager.set_capture_scope_settings(settings)

    def get_capture_scope_settings(self) -> Optional[CaptureScopeSettings]:
        return self.ui_manager.get_capture_scope_settings()

    def set_playback_state(self, playback_state):
        state = "playing" if playback_state is True else playback_state
        if playback_state is False:
            state = "stopped"
        self.ui_manager.set_playback_state(state)

    def refresh_timeline_implementation(self):
        self.ui_manager.refresh_timeline_implementation()

    def set_frame_bound_series_source(self, source: object | None) -> None:
        self.ui_manager.set_frame_bound_series_source(source)

    def refresh_frame_bound_series_markers(self) -> None:
        self.ui_manager.refresh_frame_bound_series_markers()

    def get_timeline_selection_snapshot(self):
        return self.ui_manager.get_timeline_selection_snapshot()

    def capture_timeline_edit_state(self):
        return self.ui_manager.capture_timeline_edit_state()

    def restore_timeline_edit_state(self, state):
        self.ui_manager.restore_timeline_edit_state(state)

    def set_timeline_edit_replaying(self, active):
        self.ui_manager.set_timeline_edit_replaying(active)

    def remap_timeline_reordered_frames(self, segments):
        self.ui_manager.remap_timeline_reordered_frames(segments)

    def get_timeline_presentation_host(self):
        return self.ui_manager.get_timeline_presentation_host()

    def mount_timeline_presentation(self, host: QWidget):
        return self.ui_manager.mount_timeline_presentation(host)

    def release_timeline_presentation(self, host: QWidget) -> None:
        self.ui_manager.release_timeline_presentation(host)

    def apply_timeline_selection_snapshot(self, snapshot):
        self.ui_manager.apply_timeline_selection_snapshot(snapshot)

    def count_timeline_frame_bound_data_in_ranges(self, ranges) -> dict[str, int]:
        return self.ui_manager.count_timeline_frame_bound_data_in_ranges(ranges)

    def remap_timeline_frame_bound_data_after_delete(
        self,
        ranges,
        *,
        bound_data_policy: str = "delete",
    ) -> None:
        self.ui_manager.remap_timeline_frame_bound_data_after_delete(
            ranges,
            bound_data_policy=bound_data_policy,
        )

    def update_timeline_position(self, frame_index: int):
        self.ui_manager.update_timeline_position(frame_index)

    def refresh_timeline_tracks(self):
        self.ui_manager.refresh_timeline_tracks()

    def update_timeline(self, current_frame: int, total_frames: int):
        self.ui_manager.update_timeline(current_frame, total_frames)

    def set_timeline_frame_context(self, text: str):
        self.ui_manager.set_timeline_frame_context(text)

    def update_preview(self, pixmap):
        self.ui_manager.update_preview(pixmap)

    def set_action_cv_candidate_overlay(self, overlay: object | None):
        self.ui_manager.set_action_cv_candidate_overlay(overlay)

    def clear_preview(self, text: Optional[str] = None):
        self.ui_manager.clear_preview(text)

    def show_preview_loading(self, text: str, *, keep_current: bool = True):
        self.ui_manager.show_preview_loading(text, keep_current=keep_current)

    def open_source_manager(self) -> bool:
        return self.ui_manager.open_source_manager()

    def update_frame_count_display(self, frame_count: int):
        self.ui_manager.update_frame_count_display(frame_count)

    def update_fps_display(self, fps: int):
        self.ui_manager.update_fps_display(fps)

    def update_capture_mode(self, mode: str):
        self.ui_manager.update_capture_mode(mode)

    def update_recording_strategy(self, strategy: str):
        self.ui_manager.update_recording_strategy(strategy)

    def set_action_cv_delegate_enabled(self, enabled: bool):
        self.ui_manager.set_action_cv_delegate_enabled(enabled)

    def set_action_cv_consumer_running(self, running: bool):
        self.ui_manager.set_action_cv_consumer_running(running)

    def set_action_cv_input_available(self, available: bool):
        self.ui_manager.set_action_cv_input_available(available)

    def set_source_type(self, source_type: str):
        self.ui_manager.set_source_type(source_type)

    def set_source_path(self, source_path: str):
        self.ui_manager.set_source_path(source_path)

    def set_active_project_context(
        self,
        project_file_path: str | None,
        project_name: str | None = "",
    ):
        self.ui_manager.set_active_project_context(project_file_path, project_name)

    def set_stream_url(self, stream_url: str):
        self.ui_manager.set_stream_url(stream_url)

    def set_camera_index(self, camera_index: int):
        self.ui_manager.set_camera_index(camera_index)

    def set_source_backend(self, backend: str):
        self.ui_manager.set_source_backend(backend)

    def set_auto_start_stream(self, enabled: bool):
        self.ui_manager.set_auto_start_stream(enabled)

    def set_source_status(self, message: str):
        self.ui_manager.set_source_status(message)

    def set_source_busy(self, busy: bool, message: str = ""):
        self.ui_manager.set_source_busy(busy, message)

    def set_stream_state(self, state: str):
        self.ui_manager.set_stream_state(state)

    def set_playback_speed(self, speed: float):
        self.ui_manager.set_playback_speed(speed)

    def set_loop_playback(self, enabled: bool):
        self.ui_manager.set_loop_playback(enabled)

    def set_auto_save(self, enabled: bool):
        self.ui_manager.set_auto_save(enabled)

    def update_statistics(self, stats: dict):
        self.ui_manager.update_statistics(stats)

    def update_memory_usage(self, memory_mb: float, is_warning: bool = False):
        self.ui_manager.update_memory_usage(memory_mb, is_warning)

    def update_buffer_info(self, buffer_info: dict):
        self.ui_manager.update_buffer_info(buffer_info)

    def show_export_progress(self, visible: bool = True):
        self.ui_manager.show_export_progress(visible)

    def update_export_progress(self, progress: int, maximum: int = 100):
        self.ui_manager.update_export_progress(progress, maximum)

    def show_export_finished_message(self, file_path: str, export_type: str):
        notifications.information(
            self.parent_widget,
            self.tr("Экспорт завершен"),
            self.tr("Файл сохранен: {file_path}").format(file_path=file_path),
        )
        logger.info("Export %s finished: %s", export_type, file_path)

    def show_error_message(self, error_message: str):
        logger.error("Capture error: %s", error_message)
        notifications.critical(
            self.parent_widget,
            self.tr("Ошибка"),
            error_message,
        )

    def show_warning_message(self, warning_message: str):
        notifications.warning(
            self.parent_widget,
            self.tr("Предупреждение"),
            warning_message,
        )

    def show_info_message(self, message: str):
        notifications.information(
            self.parent_widget,
            self.tr("Информация"),
            message,
        )

    def update_info_message(self, message: str):
        self.ui_manager.update_info_message(message)

    def update_output_path(self, path: str):
        self.ui_manager.update_output_path(path)

    def show_advanced_settings(
        self,
        capture_settings: CaptureSettings,
        *,
        initial_page: str = "",
    ):
        try:
            if self._advanced_settings_window is not None:
                settings_window = self._advanced_settings_window
                self._select_advanced_settings_page(settings_window, initial_page)
                settings_window.show()
                settings_window.raise_()
                settings_window.activateWindow()
                return

            settings_window = AdvancedSettingsWindow(
                capture_settings=capture_settings, parent=self.parent_widget
            )
            settings_window.setAttribute(Qt.WA_DeleteOnClose, True)
            settings_window.settings_applied.connect(self._on_settings_applied)
            settings_window.settings_saved.connect(self._on_settings_saved)
            settings_window.storage_settings_requested.connect(self.storage_settings_clicked.emit)
            settings_window.destroyed.connect(
                lambda *_: setattr(self, "_advanced_settings_window", None)
            )
            self._advanced_settings_window = settings_window
            self._select_advanced_settings_page(settings_window, initial_page)
            settings_window.show()
            settings_window.raise_()
            settings_window.activateWindow()
        except Exception as exc:
            logger.error("Failed to open advanced settings: %s", exc)
            self.show_error_message(
                self.tr(
                    "Не удалось открыть расширенные настройки: {error}"
                ).format(error=exc)
            )

    def _select_advanced_settings_page(
        self,
        settings_window: AdvancedSettingsWindow,
        initial_page: str,
    ) -> None:
        if not initial_page:
            return
        selector = getattr(settings_window, "select_settings_page", None)
        if callable(selector):
            selector(initial_page)

    def _on_settings_applied(self, settings: dict):
        logger.info("Capture settings applied")
        self.settings_applied.emit(settings)

    def _on_settings_saved(self, settings: dict):
        logger.info("Capture settings saved")
        self.settings_saved.emit(settings)
