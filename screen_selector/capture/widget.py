"""Top-level capture widget built on the MVC capture stack."""

from __future__ import annotations

import logging
from typing import List, Optional

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.application_shutdown import application_shutdown_barrier
from screen_selector.shared.translation import TranslationManager

from .application.temporal_source_service import CaptureTemporalSourceService
from .controller import ScreenCaptureController

logger = logging.getLogger(__name__)


class ScreenCaptureWidget(QWidget):
    """Public capture widget API."""

    frame_captured = Signal(object)
    frame_selected = Signal(int)
    media_import_state_changed = Signal(object)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)
    timeline_track_item_clicked = Signal(str, object)
    timeline_presentation_host_changed = Signal(object)
    timeline_selection_changed = Signal()
    # The host opens the main settings window at "Project storage".
    storage_settings_requested = Signal()

    def __init__(
        self,
        translation_manager: TranslationManager,
        parent=None,
        *,
        settings_manager=None,
    ):
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.controller = ScreenCaptureController(
            self,
            self.translation_manager,
            settings_manager=settings_manager,
        )
        self._temporal_source_service: CaptureTemporalSourceService | None = None
        self._source_snapshot_service = None
        self._source_provider = None
        self._scroll_area: Optional[QScrollArea] = None
        self._content_widget: Optional[QWidget] = None
        self._compact_mode = False
        self.translation_manager.register_widget(self)
        self._connect_signals()
        self._setup_ui()
        self.set_compact_mode(True)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)
        from .plugin_host import install_capture_plugins
        install_capture_plugins(self)
        logger.info("ScreenCaptureWidget initialized")

    def active_task_descriptions(self) -> list[str]:
        controller = self.controller
        descriptions = []
        recording = (controller.recording_controller, controller.action_sequence_controller,
                     controller.source_controller)
        if any(owner.recording_state in {"starting", "recording", "paused", "stopping"}
               for owner in recording):
            descriptions.append(self.tr("Запись захвата будет остановлена; приложение дождётся сохранения принятых кадров."))
        if controller.export_controller.is_exporting:
            descriptions.append(self.tr("Экспорт кадров будет отменён; незавершённый экспорт не станет готовым результатом."))
        if controller.action_cv_consumer_controller.is_running:
            descriptions.append(self.tr("CV-разметка действий будет отменена; приложение дождётся завершения обработки."))
        if controller._video_cut_jobs.is_running:
            descriptions.append(self.tr("Нарезка видео будет отменена; незавершённые фрагменты не станут готовым результатом."))
        return descriptions

    def retranslate_ui(self):
        self.controller.retranslate_ui()

    def _connect_signals(self):
        self.controller.view.storage_settings_clicked.connect(self.storage_settings_requested.emit)
        self.controller.timeline_selection_changed.connect(self.timeline_selection_changed.emit)
        self.controller.frame_captured.connect(self.frame_captured.emit)
        self.controller.frame_selected.connect(self.frame_selected.emit)
        self.controller.media_import_state_changed.connect(self.media_import_state_changed.emit)
        self.controller.recording_started.connect(self.recording_started.emit)
        self.controller.recording_stopped.connect(self.recording_stopped.emit)
        self.controller.recording_paused.connect(self.recording_paused.emit)
        self.controller.recording_resumed.connect(self.recording_resumed.emit)
        self.controller.export_finished.connect(self.export_finished.emit)
        self.controller.error_occurred.connect(self.error_occurred.emit)
        self.controller.timeline_track_item_clicked.connect(
            self.timeline_track_item_clicked.emit
        )
        timeline_host_changed = getattr(
            self.controller,
            "timeline_presentation_host_changed",
            None,
        )
        if hasattr(timeline_host_changed, "connect"):
            timeline_host_changed.connect(
                self.timeline_presentation_host_changed.emit
            )

    def _setup_ui(self):
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self._scroll_area = QScrollArea(self)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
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
        self.controller.view.bind_clip_groups(self.controller)
        self._scroll_area.setWidget(self._content_widget)
        install_scroll_area_content_guard(self._scroll_area, self._content_widget)
        outer_layout.addWidget(self._scroll_area)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self.controller.set_compact_mode(self._compact_mode)

    @property
    def compact_mode(self) -> bool:
        return self._compact_mode

    @property
    def temporal_source_service(self) -> CaptureTemporalSourceService:
        """Return the Capture-owned temporal input boundary used by core CV."""
        if self._temporal_source_service is None:
            model = getattr(self.controller, "model", None)
            frame_manager = getattr(model, "frame_manager", None)
            if frame_manager is None:
                raise RuntimeError(
                    "ScreenCaptureController has no frame manager for temporal CV."
                )
            self._temporal_source_service = CaptureTemporalSourceService(frame_manager)
        return self._temporal_source_service

    def source_snapshot(self):
        """Freeze the current Capture selection as an exact SourceSpec."""

        if self._source_snapshot_service is None:
            from .application.source_resolver import (
                CaptureSourceSnapshotService,
            )

            model = getattr(self.controller, "model", None)
            frame_manager = getattr(model, "frame_manager", None)
            capture_settings = getattr(model, "capture_settings", None)
            recording = getattr(self.controller, "recording_controller", None)
            if frame_manager is None or capture_settings is None or recording is None:
                raise RuntimeError(
                    "Screen Capture has no exact source state."
                )
            self._source_snapshot_service = (
                CaptureSourceSnapshotService(
                    frame_manager=frame_manager,
                    capture_settings=capture_settings,
                    capture_region_provider=recording.capture_region_snapshot,
                    recording_state_provider=lambda: recording.recording_state,
                    window_session=self.controller.window_capture_session,
                )
            )
        return self._source_snapshot_service.snapshot_current()

    def source_provider(self):
        """Share the original Capture window authority and acquisition leases."""
        if self._source_provider is None:
            from .application.source_provider import CaptureSourceProvider
            self._source_provider = CaptureSourceProvider(
                window_session=self.controller.window_capture_session,
                window_usage=self.controller.window_capture_usage,
            )
        return self._source_provider

    def start_recording(self) -> bool:
        return self.controller.start_recording()

    def recording_state(self) -> str:
        """Return the source-aware recording owner state, without starting capture."""
        return self.controller.recording_state()

    def stop_recording(self) -> bool:
        return self.controller.stop_recording()

    def pause_recording(self) -> bool:
        return self.controller.pause_recording()

    def resume_recording(self) -> bool:
        return self.controller.resume_recording()

    def go_to_frame(self, frame_index: int):
        self.controller.go_to_frame(frame_index)

    def show_current_frame(self) -> bool:
        return self.controller.show_current_frame()

    def add_initial_frame(self, pixmap: QPixmap, *, metadata: dict | None = None) -> bool:
        return self.controller.add_initial_frame(pixmap, metadata=metadata)

    def is_media_import_pending(self) -> bool:
        return self.controller.has_pending_media_import()

    def add_captured_frame(self, pixmap: QPixmap, *, metadata: dict | None = None,
                           replace_external: bool = False) -> bool:
        return self.controller.add_captured_frame(pixmap, metadata=metadata, replace_external=replace_external)

    def add_derived_frame(self, image, *, metadata: dict | None = None) -> bool:
        return self.controller.add_derived_frame(image, metadata=metadata)

    def current_frame_ref(self) -> str:
        """Authored ``asset@revision:ordinal`` of the selected frame, or ""."""
        manager = self.controller.model.frame_manager
        if manager.get_frame_count() <= 0:
            return ""
        ref = manager.timeline_mapping_service().resolve_placement(manager.current_frame).source_frame_ref
        ordinal = "" if ref.source_frame_ordinal is None else int(ref.source_frame_ordinal)
        return f"{ref.asset_id}@{ref.asset_revision_id}:{ordinal}"

    def accepts_derived_frame(self) -> bool:
        """Whether an edited still can be appended right now."""
        controller = self.controller
        return not (
            self.is_acquiring_frames()
            or controller.has_pending_media_import()
            or controller.model.frame_manager.has_external_source()
        )

    def restore_project_timeline_state(self, state) -> bool:
        return self.controller.restore_project_timeline_state(state)

    def is_project_timeline_restored(self) -> bool:
        return self.controller.is_project_timeline_restored()

    def report_project_timeline_restore_failure(self, message: str) -> None:
        self.controller.report_project_timeline_restore_failure(message)

    def is_acquiring_frames(self) -> bool:
        return bool(
            self.is_recording() or self.is_paused()
            or self.controller.source_controller.is_stream_active
        )

    def refresh_timeline_implementation(self):
        self.controller.refresh_timeline_implementation()

    def set_frame_bound_series_source(self, source: object | None) -> None:
        self.controller.set_frame_bound_series_source(source)

    def refresh_frame_bound_series_markers(self) -> None:
        self.controller.refresh_frame_bound_series_markers()

    def set_active_project_context(
        self,
        project_file_path: str | None,
        project_name: str | None = "",
    ) -> None:
        self.controller.set_active_project_context(project_file_path, project_name)

    def show_advanced_settings(self, *, initial_page: str = "") -> None:
        self.controller.show_advanced_settings(initial_page=initial_page)

    def open_source_manager(self) -> bool:
        return self.controller.open_source_manager()

    def is_recording(self) -> bool:
        return self.controller.is_recording()

    def is_paused(self) -> bool:
        return self.controller.is_paused()

    def get_frame_count(self) -> int:
        return self.controller.get_frame_count()

    def get_current_frame(self) -> Optional[QPixmap]:
        return self.controller.get_current_frame()

    def get_current_frame_number(self) -> int:
        return self.controller.get_current_frame_number()

    def get_current_frame_metadata(self) -> dict:
        return self.controller.get_current_frame_metadata()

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

    def clear_project_timeline(self) -> None:
        self.controller.clear_project_timeline()

    def delete_selected_frames(self, *, confirm: bool = True) -> int:
        return self.controller.delete_selected_frames(confirm=confirm)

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

    def auto_save_recording_before_close(self, *, closing_window: QWidget) -> tuple[bool, str]:
        return self.controller.auto_save_recording_before_close(closing_window=closing_window)

    def get_timeline_selection_snapshot(self):
        return self.controller.get_timeline_selection_snapshot()

    def get_selected_timeline_frame_ranges(self) -> tuple[tuple[int, int], ...]:
        return self.controller.get_selected_timeline_frame_ranges()

    def get_selected_timeline_source_ranges(self):
        return self.controller.get_selected_timeline_source_ranges()

    def get_timeline_presentation_host(self):
        """Return the shared Advanced Timeline provider/gesture host."""

        return self.controller.get_timeline_presentation_host()

    def mount_timeline_presentation(self, host: QWidget):
        """Show the one Capture-owned Timeline in the supplied UI host."""

        return self.controller.mount_timeline_presentation(host)

    def release_timeline_presentation(self, host: QWidget) -> None:
        """Return the Timeline from an external host to Capture."""

        self.controller.release_timeline_presentation(host)

    def get_selected_timeline_track_item(self):
        return self.controller.get_selected_timeline_track_item()

    def get_action_cv_frame_highlights(self) -> dict[int, dict[str, object]]:
        return self.controller.get_action_cv_frame_highlights()

    def get_action_cv_overlay_for_frame(self, frame_index: int) -> dict[str, object]:
        return self.controller.get_action_cv_overlay_for_frame(frame_index)

    def get_action_cv_recording_dir(self) -> Optional[str]:
        return self.controller.get_action_cv_recording_dir()

    def set_action_cv_status_projection(self, projection: object | None) -> None:
        self.controller.set_action_cv_status_projection(projection)

    def retry_action_cv_consumer(
        self,
        recording_dir: str | None = None,
        *,
        action_id: str = "",
        action_ids: tuple[str, ...] | list[str] = (),
    ) -> bool:
        return self.controller.retry_action_cv_consumer(
            recording_dir,
            action_id=action_id,
            action_ids=action_ids,
        )

    def cancel_action_cv_consumer(self) -> bool:
        return self.controller.cancel_action_cv_consumer()

    def apply_timeline_selection_snapshot(self, snapshot) -> None:
        self.controller.apply_timeline_selection_snapshot(snapshot)

    def get_project_timeline_state(self) -> dict[str, object] | None:
        return self.controller.get_project_timeline_state()

    def start_live_source(self) -> bool:
        return self.controller.start_live_source()

    def stop_live_source(self) -> bool:
        return self.controller.stop_live_source()

    def import_media_sources(
        self,
        source_paths: object,
        *,
        append: bool = False,
        focus_frame_index: int | None = None,
        timeline_id: str | None = None,
        timeline_revision: int | None = None,
    ) -> bool:
        return self.controller.import_media_sources(
            source_paths,
            append=append,
            focus_frame_index=focus_frame_index,
            timeline_id=timeline_id,
            timeline_revision=timeline_revision,
        )

    def has_pending_media_import(self) -> bool:
        return self.controller.has_pending_media_import()

    def pending_media_import_summary(self) -> str:
        return self.controller.pending_media_import_summary()

    def wait_for_pending_media_import_before_close(
        self,
        *,
        timeout_ms: int = 60_000,
    ) -> bool:
        return self.controller.wait_for_pending_media_import_before_close(
            timeout_ms=timeout_ms,
        )

    def cancel_pending_media_import_before_close(
        self,
        *,
        timeout_ms: int = 5_000,
    ) -> bool:
        return self.controller.cancel_pending_media_import_before_close(
            timeout_ms=timeout_ms,
        )

    def cleanup(self):
        host = getattr(self, "workspace_plugin_host", None)
        if host is not None and not host._drained:
            host.shutdown(self.cleanup)
            return
        try:
            self.controller.cleanup()
            logger.info("ScreenCaptureWidget cleaned up")
        except Exception as exc:
            logger.error("Error cleaning ScreenCaptureWidget: %s", exc)

    def closeEvent(self, event):
        from application_plugins.workspace_host import close_workspace_plugins
        if not close_workspace_plugins(self, event):
            return
        self.cleanup()
        super().closeEvent(event)
