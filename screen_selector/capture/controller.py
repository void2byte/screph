"""Controller for the capture widget."""

from __future__ import annotations

import logging
import time
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import numpy as np
from PySide6.QtCore import QCoreApplication, QObject, QRect, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QInputDialog,
    QMessageBox,
    QProgressDialog,
    QWidget,
)

from screen_selector.shared.translation import TranslationManager
from vision.auto_tune.config import (
    AutoTuneConfig,
    CV_VLM_DEFAULT_TIMEOUT_MINUTES,
    CV_VLM_MAX_TIMEOUT_MINUTES,
    CV_VLM_MIN_TIMEOUT_MINUTES,
)

from .application.action_cv_consumer_controller import ActionCvConsumerController
from .application.temporal_source_service import CaptureTemporalSourceService
from .application.action_sequence_capture_controller import (
    ActionSequenceCaptureController,
)
from .application.capture_mode_controller import CaptureModeController
from .application.export_controller import (
    ExportController,
    ExportFramesRequest,
    FrameExportSelection,
)
from .application.playback_controller import PlaybackController
from .application.recording_controller import RecordingController
from .application.capture_recovery import CaptureRecoveryCoordinator
from .application.source_controller import SourceController
from .application.timeline_edit_planner import (
    TimelineDeletePlan,
    TimelineSourceDeleteSegment,
)
from .application.timeline_editing import (
    allow_timeline_edit,
    delete_selected_frames,
    delete_media_clip,
    timeline_revision,
)
from .application.timeline_edit_history import CaptureTimelineEditHistory
from .application.video_cut_editor import (
    VideoCutBatchItem,
    VideoCutBatchResult,
    VideoCutRange,
    VideoCutRequest,
)
from .application.video_cut_jobs import VideoCutBatchJobController
from .application.user_action_recorder import UserActionRecorder
from screph_capture.window_provider_factory import create_window_capture_session
from .application.window_capture_registry import window_capture_registry
from screph_capture.window_capture_usage import WindowCaptureUsage
from screph_capture.desktop_capture_usage import DesktopCaptureUsage
from screph_capture.desktop_capture_session import DesktopCaptureSession
from screen_selector.cv.action_consumer import (
    ActionCvConsumerRunConfig,
    build_action_cv_status,
)
from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_ASK,
    FRAME_BOUND_DELETE_POLICY_DELETE,
    FRAME_BOUND_DELETE_POLICY_DETACH,
    FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
    normalize_frame_bound_delete_policy,
)
from utils.app_paths import get_runtime_file
from screph_process.platform_support import (
    supports_action_recording,
    supports_live_source_capture,
    supports_screen_capture,
)
from .domain.project_timeline_state import normalize_project_timeline_state
from .domain.external_sources import (
    MediaSourceSpec,
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    media_source_spec_from_path,
    normalize_media_source_specs,
    supported_images_from_directory,
)
from .domain.media_source_history import (
    GLOBAL_MEDIA_SOURCE_PROJECT_KEY,
    MediaSourceHistoryStore,
    media_source_project_key,
    media_source_project_label,
)
from .model import ScreenCaptureModel
from .view import ScreenCaptureView

logger = logging.getLogger(__name__)
_FRAME_SWITCH_SLOW_MS = 120.0
_PREVIEW_SYNC_SLOW_MS = 120.0


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


class _ActionCvLiveFrameSnapshotProvider:
    def __init__(self, frames: dict[int, QImage]) -> None:
        self._frames = dict(frames)

    def get_frame(self, frame_index: int) -> QImage | None:
        frame = self._frames.get(int(frame_index))
        return frame.copy() if frame is not None and not frame.isNull() else None


@dataclass(slots=True)
class _VideoCutBatchContext:
    job_id: int
    source_specs: list[MediaSourceSpec]
    source_specs_by_key: dict[str, MediaSourceSpec]
    delete_plan: TimelineDeletePlan
    first_frame: int
    total_output_frames: int
    timeline_id: str
    timeline_revision: int
    bound_data_delete_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE
    cancel_requested: bool = False


class ScreenCaptureController(QObject):
    """Main controller of the capture widget."""

    frame_captured = Signal(object)  # QPixmap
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
    clip_groups_changed = Signal()
    active_clip_group_changed = Signal(str)
    clip_group_branch_requested = Signal(str)
    timeline_clip_remove_requested = Signal(object)
    timeline_clip_reorder_requested = Signal(object)

    LIVE_SOURCE_TYPES = {"camera", "stream"}

    def __init__(
        self,
        parent_widget: QWidget,
        translation_manager: TranslationManager,
        *,
        settings_manager=None,
        window_session=None,
    ):
        super().__init__(parent_widget)
        self.parent_widget = parent_widget
        self.translation_manager = translation_manager
        self.settings_manager = settings_manager
        self.model = ScreenCaptureModel(self, settings_manager=settings_manager)
        self.window_capture_session = window_session or create_window_capture_session()
        self.window_capture_usage = WindowCaptureUsage(self.window_capture_session)
        self.desktop_capture_usage = DesktopCaptureUsage(DesktopCaptureSession())
        self.destroyed.connect(self.desktop_capture_usage.request_close)
        for signal in (self.model.capture_settings.capture_scope_settings_changed,
                       self.model.capture_settings.source_settings_changed,
                       self.model.capture_settings.fps_changed):
            signal.connect(self.desktop_capture_usage.invalidate)
        self._window_registry = window_capture_registry()
        self._window_registry.retain(self.window_capture_session, owner=self)
        self._window_scope_mode = self.model.capture_settings.capture_scope_settings.mode
        self._explicit_window_selection_revision = None
        self.view = ScreenCaptureView(parent_widget, self.translation_manager)
        self._last_output_path: Optional[str] = None
        self._selected_timeline_track_item: dict[str, object] = {}
        self._selected_timeline_track_revision = None
        self._media_source_history_store = MediaSourceHistoryStore()
        self._active_media_project_key = GLOBAL_MEDIA_SOURCE_PROJECT_KEY
        self._active_media_project_label = media_source_project_label(None, "")
        self._active_media_project_from_canvas = False
        self._cleanup_started = False
        self._capture_recovery = CaptureRecoveryCoordinator(self)
        self._action_cv_wait_check_minutes = CV_VLM_DEFAULT_TIMEOUT_MINUTES
        self._action_cv_wait_prompt_active = False
        self._action_cv_wait_dialog = None
        self._action_cv_wait_timer = QTimer(self)
        self._action_cv_wait_timer.setSingleShot(True)
        self._action_cv_wait_timer.timeout.connect(self._show_action_cv_wait_prompt)
        self._pending_preview_frame_index: int | None = None
        self._video_cut_job_id = 0
        self._video_cut_jobs = VideoCutBatchJobController(self)
        self._video_cut_jobs.progress_changed.connect(self._on_video_cut_batch_progress)
        self._video_cut_jobs.finished.connect(self._on_video_cut_batch_finished)
        self._video_cut_context: _VideoCutBatchContext | None = None
        self._video_cut_progress_dialog: QProgressDialog | None = None
        self._video_cut_started_at: float | None = None
        self._video_cut_last_progress_at: float | None = None
        self._video_cut_last_progress_payload: dict[str, object] = {}
        self._video_cut_monitor_timer = QTimer(self)
        self._video_cut_monitor_timer.setInterval(2_000)
        self._video_cut_monitor_timer.timeout.connect(self._monitor_video_cut_progress)
        self._preview_sync_timer = QTimer(self)
        self._preview_sync_timer.setSingleShot(True)
        self._preview_sync_timer.timeout.connect(self._flush_pending_preview_sync)
        self._pending_preview_scheduled_at: float | None = None
        self._init_controllers()
        self.timeline_edit_history = CaptureTimelineEditHistory(self)
        self.active_clip_group_id = ""
        self._resolve_clip_group_branch = None
        self._timeline_markup_references = None
        self._pending_project_clip_groups = None
        self.model.frame_manager.timeline_revision_changed.connect(self._refresh_clip_groups)
        self.frame_selected.connect(self._sync_active_clip_group)
        self._connect_signals()
        logger.info("ScreenCaptureController initialized")

    def retranslate_ui(self):
        self.view.retranslate_ui()
        self._capture_recovery.retranslate_ui()
        source_controller = getattr(self, "source_controller", None)
        if source_controller is not None:
            self.view.set_source_status(source_controller.describe_source())

    def set_compact_mode(self, enabled: bool = True) -> None:
        self.view.set_compact_mode(enabled)

    def _init_controllers(self):
        self.recording_controller = RecordingController(
            self.model.frame_manager,
            self.model.statistics_manager,
            self.model.capture_settings,
            self.parent_widget,
            window_session=self.window_capture_session,
            window_usage=self.window_capture_usage,
            desktop_usage=self.desktop_capture_usage,
        )
        self.action_sequence_controller = ActionSequenceCaptureController(
            self.model.frame_manager,
            self.model.statistics_manager,
            self.model.capture_settings,
            self.parent_widget,
            desktop_usage=self.desktop_capture_usage,
            action_frame_index=self.model.action_frame_index,
            window_session=self.window_capture_session,
            window_usage=self.window_capture_usage,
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
        self.action_cv_consumer_controller = ActionCvConsumerController(
            self, source_revision_reader=CaptureTemporalSourceService(self.model.frame_manager).revision_snapshot)
        self.source_controller = SourceController(
            self.model.frame_manager,
            self.model.capture_settings,
            self.parent_widget,
        )
        self.model.set_timeline_thumbnail_frame_requester(
            self.source_controller.request_external_thumbnail_frame
        )
        self.user_action_recorder = UserActionRecorder(
            self.model.capture_settings,
            self.parent_widget,
        )

    def _connect_signals(self):
        self.view.timeline_selection_changed.connect(self.timeline_selection_changed.emit)
        self.model.timeline_revision_changed.connect(
            self._on_timeline_selection_source_changed
        )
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
        self.view.timeline_track_item_clicked.connect(
            self._on_timeline_track_item_clicked
        )
        self.view.timeline_presentation_host_changed.connect(
            self.timeline_presentation_host_changed.emit
        )
        self.view.timeline_clip_remove_requested.connect(
            self.remove_timeline_media_clip
        )
        self.view.timeline_clip_describe_requested.connect(
            self.edit_timeline_clip_text
        )
        self.view.timeline_clip_reorder_requested.connect(
            self.reorder_timeline_media_clip
        )
        self.view.timeline_media_clear_requested.connect(
            self._on_clear_source_requested
        )
        self.view.playback_speed_changed.connect(self._on_playback_speed_changed)
        self.view.loop_playback_toggled.connect(self._on_loop_playback_toggled)
        self.view.export_png_clicked.connect(self._on_export_png_clicked)
        self.view.export_video_clicked.connect(self._on_export_video_clicked)
        self.view.clear_frames_clicked.connect(self._on_clear_frames_clicked)
        self.view.mode_changed.connect(self._on_mode_changed)
        self.view.recording_strategy_changed.connect(
            self._on_recording_strategy_changed
        )
        self.view.action_cv_delegate_changed.connect(
            self._on_action_cv_delegate_changed
        )
        self.view.action_cv_manual_run_requested.connect(
            self._on_action_cv_manual_run_requested
        )
        self.view.action_cv_cancel_requested.connect(self.cancel_action_cv_consumer)
        self.view.buffer_settings_clicked.connect(self._on_buffer_settings_clicked)
        self.view.advanced_settings_clicked.connect(self._on_advanced_settings_clicked)
        self.view.timeline_settings_clicked.connect(self._on_timeline_settings_clicked)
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
        self.view.cancel_import_requested.connect(self._on_cancel_import_requested)
        self.view.start_stream_requested.connect(self._on_start_stream_requested)
        self.view.stop_stream_requested.connect(self._on_stop_stream_requested)
        self.view.clear_source_requested.connect(self._on_clear_source_requested)
        self.view.delete_selected_frames_requested.connect(
            self.delete_selected_timeline_frames
        )
        self.view.capture_scope_changed.connect(self._on_capture_scope_changed)
        self.view.capture_scope_target_changed.connect(self._on_capture_scope_target_changed)
        self.view.capture_scope_cursor_changed.connect(self._on_capture_scope_cursor_changed)

        self.model.frame_added.connect(self._on_frame_added)
        self.model.frames_cleared.connect(self._on_frames_cleared)
        self.model.frame_count_changed.connect(self._on_frame_count_changed)
        self.model.current_frame_changed.connect(self._on_current_frame_changed)
        self.model.external_frame_requested.connect(
            self.source_controller.request_external_frame
        )
        self.source_controller.external_frame_state_changed.connect(
            self.model.set_external_frame_state
        )
        self.source_controller.external_frame_ready.connect(
            self.model.external_frame_ready.emit
        )
        self.source_controller.external_frame_ready.connect(
            self._on_external_frame_ready
        )
        self.model.action_frame_index.record_added.connect(
            lambda _record: self._on_action_frame_record_added()
        )
        self.model.action_frame_index.records_cleared.connect(
            self._on_action_frame_records_cleared
        )
        self.model.action_frame_index.records_changed.connect(
            self._on_timeline_annotations_changed
        )
        self.model.action_cv_status_projection_changed.connect(
            self._on_timeline_annotations_changed
        )
        self.model.fps_changed.connect(self.view.update_fps_display)
        self.model.capture_mode_changed.connect(self._on_capture_mode_changed)
        self.model.recording_strategy_changed.connect(
            self.view.update_recording_strategy
        )
        self.model.capture_settings.action_cv_consumer_settings_changed.connect(
            self._on_action_cv_consumer_settings_updated
        )
        self.model.statistics_updated.connect(self.view.update_statistics)
        self.model.memory_updated.connect(self.view.update_memory_usage)
        self.model.capture_settings.playback_settings_changed.connect(
            self._on_playback_settings_updated
        )
        self.model.capture_settings.source_settings_changed.connect(
            self._on_source_settings_updated
        )
        self.model.capture_settings.capture_scope_settings_changed.connect(
            self._on_capture_scope_settings_updated
        )

        self.recording_controller.recording_started.connect(self._on_recording_started)
        self.recording_controller.recording_starting.connect(self._on_recording_starting)
        self.action_sequence_controller.recording_starting.connect(self._on_recording_starting)
        self.recording_controller.recording_start_aborted.connect(self._on_recording_start_aborted)
        self.action_sequence_controller.recording_start_aborted.connect(self._on_recording_start_aborted)
        self.recording_controller.recording_stopped.connect(self._on_recording_stopped)
        self.recording_controller.recording_paused.connect(self._on_recording_paused)
        self.recording_controller.recording_resumed.connect(self._on_recording_resumed)
        self.recording_controller.frame_captured.connect(self._on_frame_captured)
        self.recording_controller.error_occurred.connect(self._on_error)
        self.recording_controller.capture_failed.connect(
            lambda message: self._capture_recovery.show_failure(self.recording_controller, message)
        )
        self.recording_controller.output_path_ready.connect(self._on_output_path_ready)
        self.recording_controller.recording_started.connect(
            self._on_user_action_recording_started
        )
        self.recording_controller.recording_paused.connect(
            self._on_user_action_recording_paused
        )
        self.recording_controller.recording_resumed.connect(
            self._on_user_action_recording_resumed
        )
        self.recording_controller.recording_stopped.connect(
            self._on_user_action_recording_stopped
        )

        self.action_sequence_controller.recording_started.connect(
            self._on_recording_started
        )
        self.action_sequence_controller.recording_stopped.connect(
            self._on_recording_stopped
        )
        self.action_sequence_controller.recording_paused.connect(
            self._on_recording_paused
        )
        self.action_sequence_controller.recording_resumed.connect(
            self._on_recording_resumed
        )
        self.action_sequence_controller.frame_captured.connect(self._on_frame_captured)
        self.action_sequence_controller.error_occurred.connect(self._on_error)
        self.action_sequence_controller.capture_failed.connect(
            lambda message: self._capture_recovery.show_failure(self.action_sequence_controller, message)
        )
        self.action_sequence_controller.output_path_ready.connect(
            self._on_output_path_ready
        )
        self.action_sequence_controller.recording_started.connect(
            self._on_user_action_recording_started
        )
        self.action_sequence_controller.recording_paused.connect(
            self._on_user_action_recording_paused
        )
        self.action_sequence_controller.recording_resumed.connect(
            self._on_user_action_recording_resumed
        )
        self.action_sequence_controller.recording_stopped.connect(
            self._on_user_action_recording_stopped
        )

        self.source_controller.recording_starting.connect(self._on_recording_starting)
        self.source_controller.recording_start_aborted.connect(self._on_recording_start_aborted)
        self.source_controller.recording_started.connect(self._on_recording_started)
        self.source_controller.output_path_ready.connect(self._on_output_path_ready)
        self.source_controller.recording_stopped.connect(self._on_recording_stopped)
        self.source_controller.recording_paused.connect(self._on_recording_paused)
        self.source_controller.recording_resumed.connect(self._on_recording_resumed)
        self.source_controller.frame_captured.connect(self._on_frame_captured)
        self.source_controller.preview_updated.connect(self._on_source_preview_updated)
        self.source_controller.preview_loading.connect(self._on_source_preview_loading)
        self.source_controller.source_status_changed.connect(
            self._on_source_status_changed
        )
        self.source_controller.media_import_state_changed.connect(
            self._on_media_import_state_changed
        )
        self.source_controller.source_loaded.connect(self._on_external_source_loaded)
        self.source_controller.source_type_changed.connect(self.view.set_source_type)
        self.source_controller.stream_state_changed.connect(self.view.set_stream_state)
        self.source_controller.stream_stopped.connect(self._on_stream_stopped)
        self.source_controller.error_occurred.connect(self._on_error)
        self.source_controller.recording_started.connect(
            self._on_user_action_recording_started
        )
        self.source_controller.recording_paused.connect(
            self._on_user_action_recording_paused
        )
        self.source_controller.recording_resumed.connect(
            self._on_user_action_recording_resumed
        )
        self.source_controller.recording_stopped.connect(
            self._on_user_action_recording_stopped
        )

        self.user_action_recorder.error_occurred.connect(self._on_error)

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
        self.action_cv_consumer_controller.started.connect(
            self._on_action_cv_consumer_started
        )
        self.action_cv_consumer_controller.running_changed.connect(
            self._on_action_cv_consumer_running_changed
        )
        self.action_cv_consumer_controller.progress.connect(
            self._on_action_cv_consumer_progress
        )
        self.action_cv_consumer_controller.finished.connect(
            self._on_action_cv_consumer_finished
        )
        self.action_cv_consumer_controller.error_occurred.connect(
            self._on_action_cv_consumer_error
        )

        self.capture_mode_controller.mode_changed.connect(
            self._on_capture_mode_changed_internal
        )
        self.capture_mode_controller.buffer_settings_updated.connect(
            self.view.update_buffer_info
        )
        self.capture_mode_controller.error_occurred.connect(self._on_error)

        self.recording_controller.frame_captured.connect(self.frame_captured.emit)
        self.action_sequence_controller.frame_captured.connect(self.frame_captured.emit)
        self.source_controller.frame_captured.connect(self.frame_captured.emit)
        self.recording_controller.recording_started.connect(self.recording_started.emit)
        self.action_sequence_controller.recording_started.connect(
            self.recording_started.emit
        )
        self.source_controller.recording_started.connect(self.recording_started.emit)
        self.recording_controller.recording_stopped.connect(self.recording_stopped.emit)
        self.action_sequence_controller.recording_stopped.connect(
            self.recording_stopped.emit
        )
        self.source_controller.recording_stopped.connect(self.recording_stopped.emit)
        self.recording_controller.recording_paused.connect(self.recording_paused.emit)
        self.action_sequence_controller.recording_paused.connect(
            self.recording_paused.emit
        )
        self.source_controller.recording_paused.connect(self.recording_paused.emit)
        self.recording_controller.recording_resumed.connect(self.recording_resumed.emit)
        self.action_sequence_controller.recording_resumed.connect(
            self.recording_resumed.emit
        )
        self.source_controller.recording_resumed.connect(self.recording_resumed.emit)
        self.export_controller.export_finished.connect(
            lambda success, message: self.export_finished.emit(message) if success else None
        )

    def _init_state(self):
        self.view.update_fps_display(self.model.get_fps())
        self.view.update_capture_mode(self.model.get_capture_mode())
        self.view.update_recording_strategy(self.model.get_recording_strategy())
        self._on_action_cv_consumer_settings_updated(
            self.model.capture_settings.action_cv_consumer_settings
        )
        self.view.set_auto_save(self.model.capture_settings.auto_save)
        self._on_playback_settings_updated(self.model.capture_settings.playback_settings)
        self._on_source_settings_updated(self.model.capture_settings.source_settings)
        self.view.set_capture_scope_settings(self.model.capture_settings.capture_scope_settings)
        self.view.set_source_status(self.source_controller.describe_source())
        self.view.set_stream_state("stopped")
        self._set_default_capture_region()
        self._sync_preview_to_current_frame()

    def setup_ui(self, layout):
        self.view.setup_ui(layout)
        self.view.ui_manager.source_panel.scope_picker.set_window_capture_session(
            self.window_capture_session
        )
        self.view.ui_manager.source_panel.scope_picker.window_catalogue.selection_changed.connect(
            self.confirm_window_selection
        )
        self._init_state()

    def refresh_timeline_implementation(self):
        self.view.refresh_timeline_implementation()

    def set_frame_bound_series_source(self, source: object | None) -> None:
        self.view.set_frame_bound_series_source(source)

    def refresh_frame_bound_series_markers(self) -> None:
        self.view.refresh_frame_bound_series_markers()

    def set_active_project_context(
        self,
        project_file_path: str | Path | None,
        project_name: str | None = "",
    ) -> None:
        self._active_media_project_key = media_source_project_key(
            project_file_path,
            project_name,
        )
        self._active_media_project_label = media_source_project_label(
            project_file_path,
            project_name,
        )
        self._active_media_project_from_canvas = bool(
            str(project_file_path or "").strip()
            or str(project_name or "").strip()
        )
        self.view.set_active_project_context(project_file_path, project_name)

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
        switch_started = time.perf_counter()
        frame_count = self.model.get_frame_count()
        if frame_count <= 0:
            logger.debug(
                "frame_switch.capture.timeline_changed.no_frames requested=%s elapsed_ms=%.1f",
                frame_index,
                _elapsed_ms(switch_started),
            )
            return
        try:
            normalized_frame = max(0, min(int(frame_index), frame_count - 1))
        except (TypeError, ValueError):
            logger.error("Invalid timeline frame: %s", frame_index)
            return
        previous_frame = self.model.get_current_frame_number()
        logger.debug(
            "frame_switch.capture.timeline_changed.start requested=%s normalized=%s "
            "previous=%s total=%s",
            frame_index,
            normalized_frame,
            previous_frame,
            frame_count,
        )
        playback_started = time.perf_counter()
        self.playback_controller.go_to_frame(frame_index)
        playback_ms = _elapsed_ms(playback_started)
        current_frame = self.model.get_current_frame_number()
        if current_frame != normalized_frame:
            set_current_started = time.perf_counter()
            self.model.set_current_frame(normalized_frame)
            logger.debug(
                "frame_switch.capture.timeline_changed.corrected requested=%s "
                "normalized=%s before_correction=%s playback_ms=%.1f "
                "set_current_ms=%.1f total_ms=%.1f",
                frame_index,
                normalized_frame,
                current_frame,
                playback_ms,
                _elapsed_ms(set_current_started),
                _elapsed_ms(switch_started),
            )
            return
        if (
            current_frame == previous_frame
            and current_frame == normalized_frame
            and not self.source_controller.is_stream_active
        ):
            logger.debug(
                "Current timeline frame selected again, updating preview: frame=%s",
                normalized_frame,
            )
            self._schedule_preview_sync(normalized_frame, delay_ms=0)
        total_ms = _elapsed_ms(switch_started)
        log_method = (
            logger.warning if total_ms >= _FRAME_SWITCH_SLOW_MS else logger.debug
        )
        log_method(
            "frame_switch.capture.timeline_changed.done frame=%s previous=%s "
            "playback_ms=%.1f total_ms=%.1f",
            current_frame,
            previous_frame,
            playback_ms,
            total_ms,
        )

    def _on_timeline_track_item_clicked(self, track_id: str, payload: object) -> None:
        normalized_payload = deepcopy(payload) if isinstance(payload, dict) else {}
        self._selected_timeline_track_revision = timeline_revision(self)
        self._selected_timeline_track_item = {
            "track_id": str(track_id or ""),
            "payload": normalized_payload,
        }
        if str(normalized_payload.get("kind") or "") == "action_cv":
            self._apply_action_cv_candidate_overlay(normalized_payload)
        self.timeline_track_item_clicked.emit(
            str(track_id or ""), deepcopy(normalized_payload)
        )

    def get_selected_timeline_track_item(self) -> dict[str, object]:
        if self._selected_timeline_track_revision != timeline_revision(self):
            self._selected_timeline_track_item = {}
        return {
            "track_id": str(self._selected_timeline_track_item.get("track_id") or ""),
            "payload": deepcopy(self._selected_timeline_track_item.get("payload") or {}),
        }

    def remove_timeline_media_clip(self, payload: object) -> bool:
        if not allow_timeline_edit(self):
            return False
        normalized_payload = dict(payload or {}) if isinstance(payload, dict) else {}
        clip_id = str(normalized_payload.get("clip_id") or "").strip()
        self.timeline_clip_remove_requested.emit(normalized_payload)
        if not clip_id:
            message = self.tr("Нельзя удалить клип: идентификатор не найден")
            logger.error("Timeline media clip removal rejected: missing clip_id")
            self._on_error(message)
            return False

        return delete_media_clip(self, clip_id) > 0

    def edit_timeline_clip_text(self, payload: object) -> bool:
        """Let the user name a clip and describe it for the agent or colleague who takes it next."""
        clip_id = str(payload.get("clip_id") or "").strip() if isinstance(payload, dict) else ""
        clip = next((row for row in self.model.frame_manager.get_timeline_media_clips()
                     if row["clip_id"] == clip_id), None)
        if clip is None or not allow_timeline_edit(self):
            return False
        from .ui.clip_text_dialog import ClipTextDialog
        dialog = ClipTextDialog(clip["label"], clip["description"], self.parent_widget)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return False
        try:
            # The dialog is modal for this window only: the clip and the timeline are looked up anew.
            self.describe_clip(
                clip_id, label=dialog.label(), description=dialog.description(),
                expected_source=CaptureTemporalSourceService(self.model.frame_manager).revision_snapshot())
        except (ValueError, RuntimeError) as error:
            logger.warning("The clip text was not changed: %s", error)
            self._on_error(self.tr("Описание клипа не изменено: таймлайн занят или клип удалён."))
            return False
        return True

    def reorder_timeline_media_clip(self, payload: object) -> bool:
        if not allow_timeline_edit(self):
            return False
        normalized_payload = dict(payload or {}) if isinstance(payload, dict) else {}
        clip_id = str(normalized_payload.get("clip_id") or "").strip()
        try:
            target_index = int(normalized_payload.get("target_index"))
        except (TypeError, ValueError):
            target_index = -1
        self.timeline_clip_reorder_requested.emit(normalized_payload)
        if not clip_id or target_index < 0:
            message = self.tr(
                "Нельзя переместить клип: цель перетаскивания не найдена"
            )
            logger.error(
                "Timeline media clip reorder rejected: clip_id=%s target_index=%s",
                clip_id,
                target_index,
            )
            self._on_error(message)
            return False

        self.playback_controller.stop_playback()
        try:
            with self.timeline_edit_history.edit(self.tr("Переместить клип таймлайна")):
                segments = self.model.reorder_media_clip(clip_id, target_index)
                if segments:
                    self.view.remap_timeline_reordered_frames(segments)
                    if not self.source_controller.commit_virtual_timeline_edit():
                        self.view.show_warning_message(self.tr("Порядок клипов изменён в сессии, но не сохранён в настройках."))
        except (ValueError, RuntimeError) as error:
            self._on_error(str(error))
            return False

        self._selected_timeline_track_item = {}
        self.view.update_frame_count_display(self.model.get_frame_count())
        self._update_action_cv_input_availability()
        if self.model.get_frame_count() > 0:
            self._sync_preview_to_current_frame()
        return True

    def get_action_cv_frame_highlights(self) -> dict[int, dict[str, object]]:
        return {
            int(frame_index): dict(payload)
            for frame_index, payload in (
                self.model.get_action_cv_frame_highlights().items()
            )
        }

    def get_action_cv_overlay_for_frame(self, frame_index: int) -> dict[str, object]:
        return dict(self.model.get_action_cv_overlay_for_frame(frame_index))

    def get_action_cv_recording_dir(self) -> Optional[str]:
        return self._resolve_action_cv_recording_dir()

    def _on_playback_speed_changed(self, speed: float):
        self.model.capture_settings.update_playback_settings(speed=speed)

    def _on_loop_playback_toggled(self, enabled: bool):
        self.model.capture_settings.update_playback_settings(loop=enabled)

    def _on_export_png_clicked(self):
        self.export_controller.export_png(request=self._build_export_request())

    def _on_export_video_clicked(self):
        self.export_controller.export_timeline_video()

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

    def get_selected_timeline_frame_ranges(self) -> tuple[tuple[int, int], ...]:
        """Return committed/active Timeline intervals through a public port."""

        return tuple(self._selected_timeline_frame_ranges())

    def _on_timeline_selection_source_changed(self, _revision) -> None:
        self.timeline_selection_changed.emit()

    def get_selected_timeline_source_ranges(self):
        """Exact source identities of the selected frames, independent of playhead."""
        return self.model.frame_manager.timeline_mapping_service().resolve_source_ranges(
            self.get_selected_timeline_frame_ranges()
        )

    def get_timeline_presentation_host(self):
        return self.view.get_timeline_presentation_host()

    def mount_timeline_presentation(self, host: QWidget):
        return self.view.mount_timeline_presentation(host)

    def release_timeline_presentation(self, host: QWidget) -> None:
        self.view.release_timeline_presentation(host)

    def apply_timeline_selection_snapshot(self, snapshot) -> None:
        self.view.apply_timeline_selection_snapshot(snapshot)

    def _on_clear_frames_clicked(self):
        if allow_timeline_edit(self):
            self.model.clear_frames()

    def delete_selected_timeline_frames(self, *, confirm: bool = True) -> int:
        return delete_selected_frames(self, confirm=confirm)

    def _resolve_frame_bound_delete_policy(
        self,
        ranges: list[tuple[int, int]] | tuple[tuple[int, int], ...],
    ) -> str | None:
        summary = self._frame_bound_delete_summary(ranges)
        total_bound_records = sum(int(value or 0) for value in summary.values())
        configured_policy = normalize_frame_bound_delete_policy(
            self.model.capture_settings.action_timeline_settings.bound_data_delete_policy
        )
        if total_bound_records <= 0:
            return FRAME_BOUND_DELETE_POLICY_DELETE
        if configured_policy != FRAME_BOUND_DELETE_POLICY_ASK:
            return configured_policy
        return self._ask_frame_bound_delete_policy(summary)

    def _frame_bound_delete_summary(self, ranges) -> dict[str, int]:
        summary: dict[str, int] = {}
        model_counter = getattr(self.model, "count_frame_bound_data_in_ranges", None)
        if callable(model_counter):
            summary.update(model_counter(ranges))
        view_counter = getattr(
            self.view,
            "count_timeline_frame_bound_data_in_ranges",
            None,
        )
        if callable(view_counter):
            summary.update(view_counter(ranges))
        return {
            key: int(value or 0)
            for key, value in summary.items()
            if int(value or 0) > 0
        }

    def _ask_frame_bound_delete_policy(self, summary: dict[str, int]) -> str | None:
        details: list[str] = []
        action_records = int(summary.get("action_records") or 0)
        cv_metrics_records = int(summary.get("cv_metrics_records") or 0)
        if action_records:
            details.append(
                self.tr("Action-записей: {count}").format(count=action_records)
            )
        if cv_metrics_records:
            details.append(
                self.tr("CV-метрик: {count}").format(count=cv_metrics_records)
            )
        if not details:
            details.append(self.tr("Найдены данные, привязанные к удаляемым кадрам."))

        dialog = QMessageBox(self.parent_widget)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle(self.tr("Данные привязаны к удаляемым кадрам"))
        dialog.setText(
            self.tr(
                "К удаляемым кадрам привязаны данные.\n\n{details}\n\n"
                "Выберите, что сделать с этими данными."
            ).format(details="\n".join(details))
        )
        delete_button = dialog.addButton(
            self.tr("Удалить данные"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        detach_button = dialog.addButton(
            self.tr("Оставить без привязки"),
            QMessageBox.ButtonRole.ActionRole,
        )
        keep_invalid_button = dialog.addButton(
            self.tr("Оставить invalid-привязку"),
            QMessageBox.ButtonRole.ActionRole,
        )
        cancel_button = dialog.addButton(
            self.tr("Отмена"),
            QMessageBox.ButtonRole.RejectRole,
        )
        dialog.setDefaultButton(cancel_button)
        remember_checkbox = QCheckBox(
            self.tr("Запомнить выбор и больше не спрашивать"),
            dialog,
        )
        dialog.setCheckBox(remember_checkbox)
        dialog.exec()

        clicked = dialog.clickedButton()
        if clicked is cancel_button or clicked is None:
            logger.info(
                "Frame-bound delete policy dialog cancelled: summary=%s",
                summary,
            )
            return None
        if clicked is delete_button:
            policy = FRAME_BOUND_DELETE_POLICY_DELETE
        elif clicked is detach_button:
            policy = FRAME_BOUND_DELETE_POLICY_DETACH
        elif clicked is keep_invalid_button:
            policy = FRAME_BOUND_DELETE_POLICY_KEEP_INVALID
        else:
            logger.error("Unknown frame-bound delete policy button clicked: %r", clicked)
            return None

        if remember_checkbox.isChecked():
            self.model.capture_settings.update_action_timeline_settings(
                bound_data_delete_policy=policy
            )
        logger.info(
            "Frame-bound delete policy selected: policy=%s remember=%s summary=%s",
            policy,
            remember_checkbox.isChecked(),
            summary,
        )
        return policy

    def _selected_timeline_frame_ranges(self) -> list[tuple[int, int]]:
        snapshot = self.view.get_timeline_selection_snapshot()
        candidates = list(getattr(snapshot, "selections", ()) or ())
        active = getattr(snapshot, "active", None)
        if active is not None and active not in candidates:
            candidates.append(active)
        ranges: list[tuple[int, int]] = []
        for selection in candidates:
            if bool(getattr(selection, "is_draft", False)):
                continue
            interval = getattr(selection, "interval", None)
            if interval is None:
                continue
            try:
                start = int(getattr(interval, "normalized_start_frame", 0))
                end = int(getattr(interval, "normalized_end_frame", 0))
            except (TypeError, ValueError):
                continue
            if end < start:
                start, end = end, start
            ranges.append((start, end))
        return self.model.frame_manager._normalize_delete_ranges(ranges)

    def _delete_selected_video_timeline_frames(
        self,
        ranges: list[tuple[int, int]],
        *,
        delete_plan: TimelineDeletePlan,
        total_frames: int,
        bound_data_delete_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE,
    ) -> int:
        del ranges
        if self._cleanup_started or self.source_controller.is_media_update_pending:
            self._on_error(self.tr("Нельзя вырезать видео во время закрытия или импорта источников"))
            return 0
        if self._has_active_video_cut_worker():
            message = self.tr("Резка видео уже выполняется")
            active_job_id = (
                self._video_cut_context.job_id
                if self._video_cut_context is not None
                else None
            )
            logger.error("Video cut start rejected: active_job_id=%s", active_job_id)
            self._raise_video_cut_progress_dialog()
            self.view.update_info_message(message)
            self.view.show_warning_message(message)
            return 0
        if not self._validate_video_delete_plan(delete_plan, total_frames):
            return 0
        source_specs = self._current_media_source_specs_for_edit()
        if not source_specs:
            message = self.tr(
                "Нельзя вырезать видео: текущие настройки источников пусты"
            )
            logger.error("Cannot cut video: source settings are empty")
            self._on_error(message)
            return 0

        batch_items: list[VideoCutBatchItem] = []
        source_specs_by_key: dict[str, MediaSourceSpec] = {}
        total_output_frames = 0
        self.playback_controller.stop_playback()
        for video_plan in delete_plan.video_sources:
            source_spec = self._source_spec_for_video_plan(source_specs, video_plan)
            if source_spec is None:
                message = self.tr(
                    "Нельзя вырезать видео: источник не найден в настройках"
                )
                logger.error(
                    "Cannot cut video: source not found in settings, source=%s",
                    Path(video_plan.source_path).name or "<empty>",
                )
                self._on_error(message)
                return 0
            output_path = self._next_video_cut_output_path(Path(video_plan.source_path))
            fps = float(source_spec.fps or 0.0)
            source_key = self._path_key(video_plan.source_path)
            source_specs_by_key[source_key] = source_spec
            source_delete_frames = sum(
                max(0, item.end_frame - item.start_frame + 1)
                for item in video_plan.local_ranges
            )
            total_output_frames += max(
                0,
                int(source_spec.frame_count or 0) - source_delete_frames,
            )
            batch_items.append(
                VideoCutBatchItem(
                    source_key=source_key,
                    source_label=video_plan.source_label,
                    request=VideoCutRequest(
                        source_path=Path(video_plan.source_path),
                        output_path=output_path,
                        delete_ranges=tuple(
                            VideoCutRange(item.start_frame, item.end_frame)
                            for item in video_plan.local_ranges
                        ),
                        fps=fps,
                        frame_count=int(source_spec.frame_count or 0),
                    ),
                )
            )

        if not batch_items:
            message = self.tr("Нельзя вырезать видео: нет подготовленных заданий")
            logger.error("Cannot cut video: no jobs prepared")
            self._on_error(message)
            return 0

        self._video_cut_job_id += 1
        first_frame = (
            delete_plan.requested_ranges[0].start_frame
            if delete_plan.requested_ranges
            else 0
        )
        context = _VideoCutBatchContext(
            job_id=self._video_cut_job_id,
            source_specs=list(source_specs),
            source_specs_by_key=source_specs_by_key,
            delete_plan=delete_plan,
            first_frame=first_frame,
            total_output_frames=total_output_frames,
            timeline_id=self.model.frame_manager.timeline_id,
            timeline_revision=self.model.frame_manager.timeline_revision,
            bound_data_delete_policy=bound_data_delete_policy,
        )
        if not self._start_video_cut_batch(context, tuple(batch_items)):
            return 0

        self.view.update_info_message(
            self.tr("Резка видео запущена: {count} кадров").format(
                count=delete_plan.deleted_frame_count
            )
        )
        return delete_plan.deleted_frame_count

    def _start_video_cut_batch(
        self, context: _VideoCutBatchContext, items: tuple[VideoCutBatchItem, ...],
    ) -> bool:
        try:
            self._video_cut_context = context
            self._video_cut_started_at = time.monotonic()
            self._video_cut_last_progress_at = self._video_cut_started_at
            self._video_cut_last_progress_payload = {
                "event": "scheduled",
                "source_label": ", ".join(item.source_label for item in items),
                "processed_frames": 0,
                "total_frames": context.total_output_frames,
            }
            self._show_video_cut_progress_dialog(context)
            self._video_cut_jobs.start(items)
            self._video_cut_monitor_timer.start()
            logger.info("Video cut batch scheduled: job_id=%s sources=%s", context.job_id, len(items))
            return True
        except Exception as exc:
            self._video_cut_jobs.cancel()
            self._video_cut_context = None
            self._hide_video_cut_progress_dialog()
            self._video_cut_monitor_timer.stop()
            logger.exception("Video cut batch start failed")
            self._on_error(self.tr("Не удалось запустить резку видео: {error}").format(error=exc))
            return False

    @Slot(object)
    def _on_video_cut_batch_progress(self, payload: object) -> None:
        context = self._video_cut_context
        if context is not None and not self._cleanup_started:
            self._on_video_cut_progress(context.job_id, payload)

    @Slot(object)
    def _on_video_cut_batch_finished(self, result: object) -> None:
        self._video_cut_monitor_timer.stop()
        context = self._video_cut_context
        if context is not None and not self._cleanup_started:
            self._on_video_cut_finished(context.job_id, result)

    def _on_video_cut_progress(self, job_id: int, payload: object) -> None:
        context = self._video_cut_context
        if context is None or context.job_id != int(job_id):
            logger.debug(
                "Stale video cut progress ignored: job_id=%s active=%s",
                job_id,
                context.job_id if context is not None else None,
            )
            return
        if not isinstance(payload, dict):
            logger.error("Video cut progress payload is invalid: %r", payload)
            return
        source_label = str(payload.get("source_label") or "")
        processed_frames = int(payload.get("processed_frames") or 0)
        total_frames = int(payload.get("total_frames") or 0)
        event = str(payload.get("event") or "")
        self._video_cut_last_progress_at = time.monotonic()
        self._video_cut_last_progress_payload = dict(payload)
        logger.debug(
            "Video cut progress: job_id=%s event=%s source=%s frames=%s/%s",
            job_id,
            event,
            source_label,
            processed_frames,
            total_frames,
        )
        self._update_video_cut_progress_dialog(
            source_label=source_label,
            processed_frames=processed_frames,
            total_frames=total_frames,
            event=event,
        )
        if event == "source_finished":
            self.view.update_info_message(
                self.tr("Резка видео завершена: {source}").format(
                    source=source_label
                )
            )
            return
        if total_frames > 0:
            self.view.update_info_message(
                self.tr("Резка видео: {source} {current}/{total}").format(
                    source=source_label,
                    current=processed_frames,
                    total=total_frames,
                )
            )
        else:
            self.view.update_info_message(
                self.tr("Резка видео: {source}").format(source=source_label)
            )

    def _on_video_cut_finished(self, job_id: int, result: object) -> None:
        context = self._video_cut_context
        if context is None or context.job_id != int(job_id):
            logger.info(
                "Stale video cut result ignored: job_id=%s active=%s",
                job_id,
                context.job_id if context is not None else None,
            )
            return
        try:
            if not isinstance(result, VideoCutBatchResult):
                message = self.tr(
                    "Не удалось вырезать фрагмент видео: некорректный результат"
                )
                logger.error("Video cut worker returned invalid result: %r", result)
                self._on_error(message)
                return
            if result.cancelled:
                message = self.tr("Резка видео отменена")
                logger.warning("Video cut batch cancelled: job_id=%s", job_id)
                self.view.update_info_message(message)
                self._hide_video_cut_progress_dialog()
                return
            if not result.success:
                message = self.tr(
                    "Не удалось вырезать фрагмент видео: {error}"
                ).format(error=result.error_message or "unknown")
                logger.error(
                    "Video cut batch failed: job_id=%s error=%s",
                    job_id,
                    result.error_message,
                )
                self._on_error(message)
                self._hide_video_cut_progress_dialog()
                return
            self._apply_video_cut_results(context, result)
            self._hide_video_cut_progress_dialog()
        finally:
            self._video_cut_context = None

    def _apply_video_cut_results(
        self,
        context: _VideoCutBatchContext,
        result: VideoCutBatchResult,
    ) -> bool:
        frame_manager = self.model.frame_manager
        if (
            frame_manager.timeline_id != context.timeline_id
            or frame_manager.timeline_revision != context.timeline_revision
            or self.source_controller.is_media_update_pending
        ):
            self._on_error(self.tr(
                "Таймлайн изменился во время резки. Готовые файлы сохранены, "
                "результат не применён к таймлайну."
            ))
            return False
        replacement_specs: dict[str, MediaSourceSpec] = {}
        for item_result in result.items:
            source_spec = context.source_specs_by_key.get(item_result.source_key)
            if source_spec is None:
                message = self.tr(
                    "Нельзя вырезать видео: источник результата не найден"
                )
                logger.error(
                    "Video cut result source not found: job_id=%s source=%s",
                    context.job_id,
                    item_result.source_label,
                )
                self._on_error(message)
                return False
            fps = float(source_spec.fps or 0.0)
            cut_result = item_result.result
            replacement_specs[item_result.source_key] = replace(
                source_spec,
                path=str(cut_result.output_path),
                frame_count=cut_result.output_frame_count,
                duration_seconds=(
                    cut_result.output_frame_count / fps if fps > 0 else 0.0
                ),
            )
            for warning in cut_result.warnings:
                warning_message = self._video_cut_warning_message(warning)
                logger.warning(
                    "Video cut warning: source=%s warning=%s",
                    item_result.source_label,
                    warning,
                )
                self.view.update_info_message(warning_message)

        updated_specs = self._apply_timeline_delete_to_source_specs(
            context.source_specs,
            replacement_specs,
            context.delete_plan,
        )
        if updated_specs is None:
            message = self.tr(
                "Нельзя удалить выделение: новый таймлайн не удалось сопоставить"
            )
            logger.error("Cannot delete selection: failed to map the updated timeline")
            self._on_error(message)
            return False

        if not self.source_controller.replace_timeline_media_sources(
            updated_specs,
            success_message=self.tr("Видео вырезано, таймлайн перезагружается"),
            focus_frame_index=context.first_frame,
            expected_timeline_id=context.timeline_id,
            expected_timeline_revision=context.timeline_revision,
            on_committed=lambda: self._finalize_video_cut_timeline_edit(context),
        ):
            message = self.tr(
                "Нельзя вырезать видео: таймлайн не удалось перезагрузить"
            )
            logger.error("Cannot cut video: failed to reload the timeline")
            self._on_error(message)
            return False
        return True

    def _finalize_video_cut_timeline_edit(self, context: _VideoCutBatchContext) -> None:
        if self._cleanup_started:
            return
        ranges = tuple(
            (delete_range.start_frame, delete_range.end_frame)
            for delete_range in context.delete_plan.requested_ranges
        )
        self._remap_action_frame_index_after_delete(
            ranges,
            bound_data_policy=context.bound_data_delete_policy,
        )
        self._remap_timeline_view_frame_bound_data_after_delete(
            ranges,
            bound_data_policy=context.bound_data_delete_policy,
        )
        self.view.apply_timeline_selection_snapshot(None)
        self._selected_timeline_track_item = {}
        self._update_action_cv_input_availability()
        self.view.update_info_message(
            self.tr("Удалено кадров из видео: {count}").format(
                count=context.delete_plan.deleted_frame_count
            )
        )

    def _remap_action_frame_index_after_delete(
        self,
        ranges,
        *,
        bound_data_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE,
    ) -> None:
        action_index = getattr(self.model, "action_frame_index", None)
        remapper = getattr(action_index, "remap_deleted_frame_ranges", None)
        if callable(remapper):
            remapper(ranges, bound_data_policy=bound_data_policy)
        else:
            logger.debug("Action frame index remap skipped: remapper is unavailable")

    def _remap_timeline_view_frame_bound_data_after_delete(
        self,
        ranges,
        *,
        bound_data_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE,
    ) -> None:
        view_remapper = getattr(
            self.view,
            "remap_timeline_frame_bound_data_after_delete",
            None,
        )
        if callable(view_remapper):
            view_remapper(ranges, bound_data_policy=bound_data_policy)
        else:
            logger.debug("Timeline frame-bound data remap skipped: view remapper is unavailable")

    def _show_video_cut_progress_dialog(
        self,
        context: _VideoCutBatchContext,
    ) -> None:
        self._hide_video_cut_progress_dialog()
        maximum = max(0, int(context.total_output_frames or 0))
        dialog = QProgressDialog(
            self.tr("Подготовка резки видео..."),
            self.tr("Отменить"),
            0,
            maximum,
            self.parent_widget,
        )
        dialog.setWindowTitle(self.tr("Резка видео"))
        dialog.setObjectName("videoCutProgressDialog")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setValue(0)
        dialog.canceled.connect(
            lambda job_id=context.job_id: self._request_video_cut_cancel(job_id)
        )
        self._video_cut_progress_dialog = dialog
        dialog.show()
        self._raise_video_cut_progress_dialog()

    def _update_video_cut_progress_dialog(
        self,
        *,
        source_label: str,
        processed_frames: int,
        total_frames: int,
        event: str,
    ) -> None:
        dialog = self._video_cut_progress_dialog
        if dialog is None:
            return
        if total_frames > 0 and dialog.maximum() != total_frames:
            dialog.setMaximum(total_frames)
        if total_frames > 0:
            dialog.setValue(max(0, min(processed_frames, total_frames)))
            message = self.tr(
                "Резка видео: {source}\n{current}/{total} кадров"
            ).format(
                source=source_label,
                current=processed_frames,
                total=total_frames,
            )
        elif event == "source_started":
            message = self.tr("Резка видео: {source}\nПодготовка FFmpeg").format(
                source=source_label
            )
        else:
            message = self.tr("Резка видео: {source}").format(source=source_label)
        dialog.setLabelText(message)

    def _hide_video_cut_progress_dialog(self) -> None:
        dialog = getattr(self, "_video_cut_progress_dialog", None)
        self._video_cut_progress_dialog = None
        if dialog is None:
            return
        try:
            dialog.canceled.disconnect()
        except (RuntimeError, TypeError):
            pass
        dialog.hide()
        dialog.deleteLater()

    def _raise_video_cut_progress_dialog(self) -> None:
        dialog = self._video_cut_progress_dialog
        if dialog is None:
            return
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _request_video_cut_cancel(self, job_id: int) -> bool:
        context = self._video_cut_context
        if context is None or context.job_id != int(job_id):
            logger.info(
                "Video cut cancel ignored for stale job: job_id=%s active=%s",
                job_id,
                context.job_id if context is not None else None,
            )
            return False
        if context.cancel_requested:
            logger.info("Video cut cancel already requested: job_id=%s", job_id)
            return True
        context.cancel_requested = True
        logger.warning("Video cut cancel requested by user: job_id=%s", job_id)
        self._video_cut_jobs.cancel()
        dialog = self._video_cut_progress_dialog
        if dialog is not None:
            dialog.setCancelButton(None)
            dialog.setLabelText(self.tr("Отмена резки видео..."))
        self.view.update_info_message(self.tr("Отмена резки видео..."))
        return True

    def _monitor_video_cut_progress(self) -> None:
        context = self._video_cut_context
        if context is None or not self._video_cut_jobs.is_running:
            self._video_cut_monitor_timer.stop()
            return
        now = time.monotonic()
        started_at = self._video_cut_started_at or now
        last_progress_at = self._video_cut_last_progress_at or started_at
        elapsed_s = now - started_at
        no_progress_s = now - last_progress_at
        payload = self._video_cut_last_progress_payload
        if no_progress_s < 10.0:
            logger.debug(
                "Video cut heartbeat: job_id=%s elapsed_s=%.1f last=%s",
                context.job_id,
                elapsed_s,
                payload,
            )
            return
        logger.warning(
            "Video cut still running without recent progress: job_id=%s "
            "elapsed_s=%.1f no_progress_s=%.1f last=%s",
            context.job_id,
            elapsed_s,
            no_progress_s,
            payload,
        )
        dialog = self._video_cut_progress_dialog
        if dialog is not None:
            dialog.setLabelText(
                self.tr(
                    "Резка видео ещё выполняется...\n"
                    "Нет нового прогресса {seconds} сек."
                ).format(seconds=int(no_progress_s))
            )
        self.view.update_info_message(
            self.tr("Резка видео выполняется: {seconds} сек.").format(
                seconds=int(elapsed_s)
            )
        )

    def _has_active_video_cut_worker(self) -> bool:
        return self._video_cut_jobs.is_running or self._video_cut_context is not None

    def _cancel_video_cut_worker(self) -> None:
        self._video_cut_jobs.cleanup()
        self._video_cut_context = None
        self._video_cut_monitor_timer.stop()
        self._hide_video_cut_progress_dialog()

    def _validate_video_delete_plan(
        self,
        delete_plan: TimelineDeletePlan,
        total_frames: int,
    ) -> bool:
        if not delete_plan.segments:
            message = self.tr("Нельзя вырезать видео: выделение не попало в клипы")
            logger.error("Cannot cut video: the selection does not overlap any clips")
            self._on_error(message)
            return False
        if delete_plan.deleted_frame_count != int(total_frames):
            message = self.tr(
                "Физическая резка видео пока доступна только для выделения, "
                "которое полностью попадает в видеоклипы"
            )
            logger.error(
                "Cannot cut video: the selection must fit entirely within video clips, selected=%s planned=%s",
                total_frames,
                delete_plan.deleted_frame_count,
            )
            self._on_error(message)
            return False
        return True

    def _current_media_source_specs_for_edit(self) -> list[MediaSourceSpec]:
        source_settings = self.model.capture_settings.source_settings
        specs = normalize_media_source_specs(
            getattr(source_settings, "source_paths", [])
        )
        if specs:
            return specs
        return normalize_media_source_specs(getattr(source_settings, "source_path", ""))

    def _source_spec_for_video_plan(
        self,
        source_specs: list[MediaSourceSpec],
        video_plan,
    ) -> MediaSourceSpec | None:
        source_key = self._path_key(video_plan.source_path)
        for spec in source_specs:
            if spec.kind != SOURCE_KIND_VIDEO_FILE:
                continue
            if self._path_key(spec.path) == source_key:
                return spec
        return None

    def _apply_timeline_delete_to_source_specs(
        self,
        source_specs: list[MediaSourceSpec],
        replacement_specs: dict[str, MediaSourceSpec],
        delete_plan: TimelineDeletePlan,
    ) -> list[MediaSourceSpec] | None:
        replaced = 0
        updated_specs: list[MediaSourceSpec] = []
        non_video_segments_by_key: dict[
            tuple[str, str], list[TimelineSourceDeleteSegment]
        ] = {}
        for segment in delete_plan.non_video_segments:
            key = (self._path_key(segment.source_path), segment.source_kind)
            non_video_segments_by_key.setdefault(key, []).append(segment)

        deleted_non_video = 0
        for spec in source_specs:
            replacement_spec = replacement_specs.get(self._path_key(spec.path))
            if replacement_spec is not None:
                updated_specs.append(replacement_spec)
                replaced += 1
                continue

            segments = non_video_segments_by_key.get(
                (self._path_key(spec.path), spec.kind),
                [],
            )
            if not segments:
                updated_specs.append(spec)
                continue
            edited_spec, deleted_count = self._delete_non_video_source_segments(
                spec,
                segments,
            )
            deleted_non_video += deleted_count
            if edited_spec is not None:
                updated_specs.append(edited_spec)
        if replaced <= 0:
            return None
        expected_non_video = sum(
            segment.frame_count for segment in delete_plan.non_video_segments
        )
        if deleted_non_video != expected_non_video:
            logger.error(
                "Mixed timeline delete mismatch: deleted_non_video=%s expected=%s",
                deleted_non_video,
                expected_non_video,
            )
            return None
        return updated_specs

    def _delete_non_video_source_segments(
        self,
        spec: MediaSourceSpec,
        segments: list[TimelineSourceDeleteSegment],
    ) -> tuple[MediaSourceSpec | None, int]:
        if spec.kind == SOURCE_KIND_IMAGE_FILE:
            deleted = sum(int(getattr(segment, "frame_count", 0)) for segment in segments)
            if deleted != 1:
                logger.error(
                    "Image-file timeline delete expected one frame: source=%s deleted=%s",
                    Path(spec.path).name or spec.path,
                    deleted,
                )
                return spec, 0
            logger.info("Image source removed from timeline: source=%s", Path(spec.path).name)
            return None, 1

        if spec.kind != SOURCE_KIND_IMAGE_FOLDER:
            logger.error(
                "Unsupported non-video source kind in mixed delete: kind=%s source=%s",
                spec.kind,
                Path(spec.path).name or spec.path,
            )
            return spec, 0

        frame_paths = self._resolved_image_folder_frames(spec)
        if not frame_paths:
            logger.error(
                "Cannot delete image-folder segment: no resolved frames for source=%s",
                Path(spec.path).name or spec.path,
            )
            return spec, 0

        delete_indices: set[int] = set()
        max_frame = len(frame_paths) - 1
        for segment in segments:
            start = max(0, min(int(getattr(segment, "local_start_frame", 0)), max_frame))
            end = max(start, min(int(getattr(segment, "local_end_frame", start)), max_frame))
            delete_indices.update(range(start, end + 1))
        kept_paths = tuple(
            path for index, path in enumerate(frame_paths) if index not in delete_indices
        )
        deleted = len(frame_paths) - len(kept_paths)
        if deleted <= 0:
            logger.error(
                "Image-folder timeline delete removed no frames: source=%s segments=%s",
                Path(spec.path).name or spec.path,
                segments,
            )
            return spec, 0
        logger.info(
            "Image-folder source edited by mixed delete: source=%s deleted=%s kept=%s",
            Path(spec.path).name or spec.path,
            deleted,
            len(kept_paths),
        )
        if not kept_paths:
            return None, deleted
        return replace(
            spec,
            frame_count=len(kept_paths),
            resolved_frame_paths=kept_paths,
        ), deleted

    @staticmethod
    def _resolved_image_folder_frames(spec: MediaSourceSpec) -> tuple[str, ...]:
        if spec.resolved_frame_paths:
            return tuple(str(path) for path in spec.resolved_frame_paths)
        return tuple(
            str(path)
            for path in supported_images_from_directory(
                Path(spec.path),
                recursive=spec.recursive,
                sort_mode=spec.sort,
            )
        )

    def _replace_video_source_specs(
        self,
        source_specs: list[MediaSourceSpec],
        replacement_specs: dict[str, MediaSourceSpec],
    ) -> list[MediaSourceSpec] | None:
        return self._apply_timeline_delete_to_source_specs(
            source_specs,
            replacement_specs,
            TimelineDeletePlan((), (), ()),
        )

    def _next_video_cut_output_path(self, source_path: Path) -> Path:
        output_root = get_runtime_file(
            "screen_selector",
            "capture",
            "edited_media",
        )
        output_root.mkdir(parents=True, exist_ok=True)
        suffix = source_path.suffix or ".mp4"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base_name = f"{source_path.stem}__cut_{timestamp}"
        candidate = output_root / f"{base_name}{suffix}"
        index = 1
        while candidate.exists():
            candidate = output_root / f"{base_name}_{index:02d}{suffix}"
            index += 1
        return candidate

    def _video_cut_warning_message(self, warning: object) -> str:
        warning_code = str(warning or "").strip()
        if warning_code == "audio_not_preserved":
            return self.tr(
                "Аудиодорожки пока не сохраняются при точной резке видео"
            )
        return self.tr("Предупреждение резки видео: {warning}").format(
            warning=warning_code or "unknown"
        )

    @staticmethod
    def _path_key(path: object) -> str:
        try:
            return str(Path(str(path)).expanduser().resolve()).casefold()
        except OSError:
            return str(path or "").casefold()

    def _on_mode_changed(self, mode: str):
        self.capture_mode_controller.switch_to_mode(mode)

    def _on_recording_strategy_changed(self, strategy: str):
        self.model.set_recording_strategy(strategy)
        self._update_action_cv_input_availability()

    def _on_action_cv_delegate_changed(self, enabled: bool):
        logger.info("Action CV delegate checkbox changed: enabled=%s", bool(enabled))
        self.model.capture_settings.update_action_cv_consumer_settings(
            delegate_labeling_llm=enabled
        )

    def _on_action_cv_manual_run_requested(self) -> None:
        if not self._is_screen_source() or not self._is_action_sequence_strategy():
            message = self.tr(
                "VLM-разметка доступна только для записи по действиям с источником «Экран»"
            )
            logger.warning("Action CV manual run rejected: source/strategy mismatch")
            self.view.set_source_status(message)
            return
        if self.is_recording():
            message = self.tr(
                "Остановите запись перед повторным запуском VLM-разметки"
            )
            logger.warning("Action CV manual run rejected: recording is active")
            self.view.set_source_status(message)
            return
        if not self._action_cv_frame_indices():
            message = self.tr(
                "Нет кадров действий для VLM-разметки. Сначала запишите действия."
            )
            logger.warning("Action CV manual run rejected: no action frames")
            self.view.set_source_status(message)
            return

        output_dir = self._resolve_action_cv_recording_dir()
        if not output_dir:
            logger.warning("Action CV manual run rejected: no action sequence output dir")
            self.view.set_source_status(
                self.tr("CV-разметка действий: нет папки записи")
            )
            return

        settings = self.model.capture_settings.action_cv_consumer_settings
        config = replace(
            self._action_cv_consumer_config_from_settings(settings),
            overwrite_input=True,
            action_ids=(),
        )
        frame_provider = self._build_action_cv_live_frame_provider()
        logger.info(
            "Action CV manual LLM markup requested: output_dir=%s settings=%s config=%s frame_provider=%s",
            output_dir,
            _action_cv_settings_log_payload(settings),
            _action_cv_config_log_payload(config),
            type(frame_provider).__name__ if frame_provider is not None else "",
        )
        started = self.action_cv_consumer_controller.start(
            output_dir,
            config=config,
            settings_manager=self.settings_manager,
            frame_provider=frame_provider,
        )
        logger.info(
            "Action CV manual LLM markup start result: output_dir=%s started=%s",
            output_dir,
            started,
        )
        if started:
            self.set_action_cv_status_projection(None)
            self.view.set_source_status(
                self.tr("VLM-разметка действий: запущен полный повтор")
            )

    def _on_buffer_settings_clicked(self):
        self.capture_mode_controller.show_buffer_settings_dialog(self.parent_widget)

    def _on_advanced_settings_clicked(self):
        self.show_advanced_settings()

    def _on_timeline_settings_clicked(self):
        self.show_advanced_settings(initial_page="timeline")

    def show_advanced_settings(self, *, initial_page: str = "") -> None:
        self.view.show_advanced_settings(
            self.model.capture_settings,
            initial_page=initial_page,
        )

    def open_source_manager(self) -> bool:
        return bool(self.view.open_source_manager())

    def _on_auto_save_toggled(self, enabled: bool):
        self.model.capture_settings.auto_save = enabled

    def _on_source_type_changed(self, source_type: str):
        self.model.capture_settings.update_source_settings(source_type=source_type)
        self._update_action_cv_input_availability()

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

    def _on_open_source_requested(self, source_type: str, source_payload: object):
        self.playback_controller.stop_playback()
        if source_type == "video_file":
            self.source_controller.open_video_file(str(source_payload or ""))
        elif source_type == "image_sequence":
            self.source_controller.open_image_sequence(str(source_payload or ""))
        elif source_type == "media_files":
            self.source_controller.open_media_sources(source_payload)

    def _on_cancel_import_requested(self) -> None:
        # Invalidate the request immediately; the worker stops cooperatively.
        # Waiting here would block the GUI on a large folder or a slow codec.
        self.source_controller.cancel_active_media_import(timeout_ms=0)
        self._sync_preview_to_current_frame()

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
        self.clear_project_timeline()

    def _on_frame_added(self, _frame_index: int):
        self.view.update_frame_count_display(self.model.get_frame_count())
        self._update_action_cv_input_availability()

    def _on_frames_cleared(self):
        if self._cleanup_started:
            logger.debug("Capture frames_cleared ignored during cleanup.")
            return
        self.view.update_timeline(0, 0)
        self.view.set_timeline_frame_context("")
        self.view.update_statistics({"action_count": 0, "action_frame_count": 0})
        self.view.update_frame_count_display(0)
        self._update_action_cv_input_availability()
        if not self.source_controller.is_stream_active:
            self.view.clear_preview()
        logger.info("Frames cleared")

    def _on_frame_count_changed(self, frame_count: int):
        if self._cleanup_started:
            logger.debug("Capture frame_count_changed ignored during cleanup.")
            return
        if frame_count <= 0:
            self.view.update_timeline(0, 0)
            if not self.source_controller.is_stream_active:
                self.view.clear_preview()
            return

        if self.model.frame_manager.has_external_source():
            current_frame = self._bounded_current_frame(frame_count)
        else:
            current_frame = max(0, frame_count - 1)

        self.view.update_timeline(current_frame, frame_count)
        self.model.set_current_frame(current_frame)
        logger.debug("Number of frames changed: %s", frame_count)

    def _bounded_current_frame(self, frame_count: int) -> int:
        if frame_count <= 0:
            return 0
        current_frame = self.model.get_current_frame_number()
        return max(0, min(int(current_frame), int(frame_count) - 1))

    def _on_current_frame_changed(self, frame_index: int):
        handler_started = time.perf_counter()
        if self._cleanup_started:
            logger.debug("Capture current_frame_changed ignored during cleanup.")
            return
        logger.debug(
            "frame_switch.capture.current_frame_changed.start frame=%s stream_active=%s",
            frame_index,
            self.source_controller.is_stream_active,
        )
        timeline_started = time.perf_counter()
        self.view.update_timeline_position(frame_index)
        timeline_ms = _elapsed_ms(timeline_started)
        context_started = time.perf_counter()
        self._update_action_frame_context(frame_index)
        context_ms = _elapsed_ms(context_started)
        overlay_started = time.perf_counter()
        self._sync_action_cv_candidate_overlay(frame_index)
        overlay_ms = _elapsed_ms(overlay_started)
        emit_started = time.perf_counter()
        self.frame_selected.emit(frame_index)
        emit_ms = _elapsed_ms(emit_started)
        schedule_ms = 0.0
        if not self.source_controller.is_stream_active and not self.is_recording():
            schedule_started = time.perf_counter()
            self._schedule_preview_sync(frame_index)
            schedule_ms = _elapsed_ms(schedule_started)
        total_ms = _elapsed_ms(handler_started)
        log_method = (
            logger.warning if total_ms >= _FRAME_SWITCH_SLOW_MS else logger.debug
        )
        log_method(
            "frame_switch.capture.current_frame_changed.done frame=%s "
            "timeline_position_ms=%.1f action_context_ms=%.1f overlay_ms=%.1f "
            "frame_selected_emit_ms=%.1f schedule_preview_ms=%.1f total_ms=%.1f",
            frame_index,
            timeline_ms,
            context_ms,
            overlay_ms,
            emit_ms,
            schedule_ms,
            total_ms,
        )

    def _update_action_frame_context(self, frame_index: int | None = None) -> None:
        if frame_index is None:
            frame_index = self.model.get_current_frame_number()
        records = self.model.get_action_frame_records(frame_index)
        label = " | ".join(
            dict.fromkeys(self._format_action_frame_label(record) for record in records)
        )
        self.view.set_timeline_frame_context(label)

    def _on_timeline_annotations_changed(self, *_args) -> None:
        if self._cleanup_started:
            return
        self.view.refresh_timeline_tracks()
        self._update_action_frame_context()
        self._sync_action_cv_candidate_overlay()

    def _on_action_frame_record_added(self) -> None:
        self._update_action_frame_context()
        self._update_action_sequence_statistics()
        self._update_action_cv_input_availability()

    def _on_action_frame_records_cleared(self) -> None:
        self.view.set_timeline_frame_context("")
        self.view.update_statistics(
            {
                "action_count": 0,
                "action_frame_count": 0,
                "event_stream": {"provider": "—", "health": "idle"},
            }
        )
        self._update_action_cv_input_availability()

    def _update_action_sequence_statistics(self) -> None:
        stats_getter = getattr(
            self.action_sequence_controller,
            "get_action_sequence_stats",
            None,
        )
        if callable(stats_getter):
            self.view.update_statistics(stats_getter())

    def _format_action_frame_label(self, record) -> str:
        parts = []
        if getattr(record, "action_id", ""):
            parts.append(str(record.action_id))
        if getattr(record, "phase", ""):
            parts.append(str(record.phase))
        event_type = str(getattr(record, "event_type", "") or "")
        if event_type and event_type != getattr(record, "phase", ""):
            parts.append(event_type)
        return " · ".join(parts)

    def _on_capture_mode_changed(self, _old_mode: str, new_mode: str):
        self.view.update_capture_mode(new_mode)
        self._update_action_cv_input_availability()

    def _on_recording_started(self):
        self._project_timeline_restore_issue = ""
        self._project_timeline_restore_pending = False
        self.view.set_recording_state("recording")
        self._update_action_cv_input_availability()
        if self.sender() is self.source_controller or not self._is_screen_source():
            self.model.start_recording_session()
        elif self._is_action_sequence_strategy():
            self._update_action_sequence_statistics()

    def _on_recording_starting(self):
        self.view.set_recording_state("starting")
        self._update_action_cv_input_availability()

    def _on_recording_start_aborted(self):
        self.view.set_recording_state("stopped")
        self._update_action_cv_input_availability()

    def _on_recording_stopped(self):
        self.view.set_recording_state("stopped")
        self._update_action_cv_input_availability()
        if self.sender() is self.source_controller or not self._is_screen_source():
            self.model.end_recording_session()
        elif self._is_action_sequence_strategy():
            self._update_action_sequence_statistics()
        if not self.source_controller.is_stream_active:
            self._sync_preview_to_current_frame()

    def _on_recording_paused(self):
        self.view.set_recording_state("paused")
        if self.sender() is self.source_controller or not self._is_screen_source():
            self.model.pause_recording_session()

    def _on_recording_resumed(self):
        self.view.set_recording_state("recording")
        if self.sender() is self.source_controller or not self._is_screen_source():
            self.model.resume_recording_session()

    def _on_frame_captured(self, frame: QPixmap):
        # Screen recording owners already count the accepted frame. Live source
        # recording delegates statistics to the model here.
        if not self._is_screen_source():
            self.model.update_frame_stats(frame)
        self.view.set_action_cv_candidate_overlay(None)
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
        if self._cleanup_started:
            logger.debug(
                "External source loaded signal ignored during cleanup: source=%s frames=%s",
                Path(source_path).name or source_path,
                frame_count,
            )
            return
        path = Path(source_path)
        self._last_output_path = source_path if path.exists() else None
        self.view.update_output_path(source_path)
        current_frame = self._bounded_current_frame(frame_count)
        self.view.update_timeline(current_frame, frame_count)
        previous_frame = self.model.get_current_frame_number()
        self.model.set_current_frame(current_frame)
        self._sync_preview_to_current_frame()
        if frame_count > 0 and previous_frame == current_frame:
            # Replacing/importing a source changes its pixels even when its first
            # frame is still numbered zero. No current_frame_changed is emitted.
            self.frame_selected.emit(current_frame)

    def _on_stream_stopped(self):
        self.view.set_stream_state("stopped")
        if self.model.get_frame_count() > 0:
            self._sync_preview_to_current_frame()

    def _on_source_preview_updated(self, pixmap: QPixmap):
        update_started = time.perf_counter()
        if self._cleanup_started:
            logger.debug("Capture source preview ignored during cleanup.")
            return
        current_frame = self.model.get_current_frame_number()
        pixmap_size = (
            f"{pixmap.width()}x{pixmap.height()}"
            if pixmap is not None and not pixmap.isNull()
            else "null"
        )
        preview_started = time.perf_counter()
        self.view.update_preview(pixmap)
        preview_ms = _elapsed_ms(preview_started)
        overlay_ms = 0.0
        if self.source_controller.is_stream_active:
            self.view.set_action_cv_candidate_overlay(None)
        else:
            overlay_started = time.perf_counter()
            self._sync_action_cv_candidate_overlay()
            overlay_ms = _elapsed_ms(overlay_started)
        total_ms = _elapsed_ms(update_started)
        log_method = (
            logger.warning if total_ms >= _PREVIEW_SYNC_SLOW_MS else logger.debug
        )
        log_method(
            "preview_sync.source_updated frame=%s pixmap=%s stream_active=%s "
            "update_preview_ms=%.1f overlay_ms=%.1f total_ms=%.1f",
            current_frame,
            pixmap_size,
            self.source_controller.is_stream_active,
            preview_ms,
            overlay_ms,
            total_ms,
        )

    def _on_external_frame_ready(self, frame_index: int) -> None:
        if self._cleanup_started:
            logger.debug("External frame ready ignored during cleanup.")
            return
        if self.source_controller.is_stream_active:
            return
        current_frame = self.model.get_current_frame_number()
        if int(frame_index) != current_frame:
            return
        logger.debug(
            "Decoded external frame is ready for the current preview: frame=%s",
            current_frame,
        )
        # Video frames are decoded asynchronously. The first frame_selected signal is
        # emitted before the pixmap exists, so notify external canvas listeners again.
        self.frame_selected.emit(current_frame)
        # SourceController emits preview_updated with the decoded pixmap for the
        # capture preview; doing another sync here scales and paints the same frame twice.

    def _on_source_preview_loading(self, message: str) -> None:
        normalized = str(message or "").strip() or self.tr("Кадр загружается...")
        self.view.set_action_cv_candidate_overlay(None)
        self.view.show_preview_loading(normalized, keep_current=False)

    def _on_source_status_changed(self, message: str) -> None:
        normalized = str(message or "").strip()
        self.view.set_source_status(normalized)
        if normalized:
            self.view.update_info_message(normalized)

    def _on_media_import_state_changed(self, payload: object) -> None:
        state = str(payload.get("state") or "") if isinstance(payload, dict) else ""
        if state == "ready":
            if self._pending_project_clip_groups is not None:
                try:
                    self._restore_pending_clip_groups()
                except (ValueError, RuntimeError) as exc:
                    self.report_project_timeline_restore_failure(str(exc))
                    self.error_occurred.emit(str(exc))
                    return
            self._project_timeline_restore_issue = ""
            self._project_timeline_restore_pending = False
            # source_loaded may have published an interim placement before the
            # persisted timeline identity was restored. Reissue the selected
            # frame after the import commit, including an unchanged frame zero.
            self.frame_selected.emit(self.model.get_current_frame_number())
        elif state in {"failed", "cancelled"} and getattr(self, "_project_timeline_restore_pending", False):
            self.report_project_timeline_restore_failure(
                str(payload.get("error") or state))
        busy = state in {"checking", "preparing_first_frame", "committing"}
        message = (
            str(payload.get("message") or "").strip()
            if isinstance(payload, dict)
            else ""
        )
        self.view.set_source_busy(busy, message)
        self.media_import_state_changed.emit(payload)

    def _on_capture_mode_changed_internal(self, _old_mode: str, new_mode: str):
        self.model.set_capture_mode(new_mode)

    def _on_playback_settings_updated(self, playback_settings):
        self.playback_controller.set_playback_speed(playback_settings.speed)
        self.playback_controller.set_loop_playback(playback_settings.loop)
        self.view.set_playback_speed(playback_settings.speed)
        self.view.set_loop_playback(playback_settings.loop)

    def _on_source_settings_updated(self, source_settings):
        self.view.set_source_type(source_settings.source_type)
        self.view.set_source_path(
            getattr(source_settings, "source_paths", None)
            or source_settings.source_path
        )
        self.view.set_stream_url(source_settings.stream_url)
        self.view.set_camera_index(source_settings.camera_index)
        self.view.set_source_backend(source_settings.backend)
        self.view.set_auto_start_stream(source_settings.auto_start_stream)
        self.view.set_source_status(self.source_controller.describe_source(source_settings))
        try:
            self._record_active_project_media_sources(source_settings)
        except Exception as exc:
            logger.exception("Failed to persist active project media source history")
            self._on_error(
                self.tr(
                    "Не удалось сохранить историю выбора файлов: {error}"
                ).format(error=exc)
            )

    def _on_capture_scope_changed(self, mode: str) -> None:
        self.model.capture_settings.update_capture_scope_settings(mode=mode)

    def _on_capture_scope_target_changed(self, target_data: dict) -> None:
        scope = self.model.capture_settings.capture_scope_settings
        if scope.mode == "selected_window":
            self.model.capture_settings.update_capture_scope_settings(
                window_hint=target_data.get("window_hint"),
            )
        elif scope.mode == "selected_monitor":
            self.model.capture_settings.update_capture_scope_settings(
                monitor_device_name=str(target_data.get("device_name") or ""),
            )

    def _on_capture_scope_cursor_changed(self, checked: bool) -> None:
        self.model.capture_settings.update_capture_scope_settings(
            window_capture_cursor=checked
        )

    def confirm_window_selection(self, window) -> None:
        """Remember only that this exact session revision was chosen in a picker."""
        state = self.window_capture_session.snapshot()
        self._explicit_window_selection_revision = (
            (state["epoch"], state["selection_revision"])
            if window is not None and state["state"] == "active"
            and state["selected_reference"] == window.reference else None
        )

    def _on_capture_scope_settings_updated(self, settings) -> None:
        if settings.mode != self._window_scope_mode:
            self._window_scope_mode = settings.mode
            state = self.window_capture_session.snapshot()
            explicitly_chosen = (
                settings.mode == "selected_window" and state["state"] == "active"
                and state["selected_reference"] is not None
                and self._explicit_window_selection_revision == (state["epoch"], state["selection_revision"])
            )
            # A foreground policy cannot become an explicit selected-window
            # binding merely because its last observed claim is still live.
            if not explicitly_chosen:
                self._explicit_window_selection_revision = None
                self.window_capture_session.select(None)
        self.view.set_capture_scope_settings(settings)

    def _record_active_project_media_sources(self, source_settings) -> None:
        if not self._active_media_project_from_canvas:
            return
        source_type = str(getattr(source_settings, "source_type", "") or "")
        if source_type in {"media_files", "video_file", "image_sequence"}:
            specs = [
                spec
                for spec in normalize_media_source_specs(
                    getattr(source_settings, "source_paths", None)
                    or getattr(source_settings, "source_path", "")
                )
                if spec.enabled and spec.path
            ]
            if specs:
                self._media_source_history_store.record_selection(
                    self._active_media_project_key,
                    self._active_media_project_label,
                    specs,
                )
                return
        self._media_source_history_store.clear_current_sources(
            self._active_media_project_key,
            self._active_media_project_label,
        )

    def _on_action_cv_consumer_settings_updated(self, settings):
        logger.info(
            "Action CV consumer settings applied to capture UI: %s",
            _action_cv_settings_log_payload(settings),
        )
        self.view.set_action_cv_delegate_enabled(
            bool(getattr(settings, "delegate_labeling_llm", False))
        )
        self._update_action_cv_input_availability()

    def _on_output_path_ready(self, output_path: str):
        self._last_output_path = output_path
        self.view.update_output_path(output_path)
        self._update_action_cv_input_availability()

    def _on_user_action_recording_started(self):
        self.user_action_recorder.start(self._resolve_user_action_output_dir())

    def _on_user_action_recording_paused(self):
        self.user_action_recorder.pause()

    def _on_user_action_recording_resumed(self):
        self.user_action_recorder.resume()

    def _on_user_action_recording_stopped(self):
        paths = self.user_action_recorder.stop(self._resolve_user_action_output_dir())
        if paths:
            logger.info("User action logs saved: %s", paths)
        self._maybe_start_action_cv_consumer_after_recording_stop()

    def _maybe_start_action_cv_consumer_after_recording_stop(self) -> None:
        is_screen_source = self._is_screen_source()
        is_action_sequence = self._is_action_sequence_strategy()
        if not is_screen_source or not is_action_sequence:
            logger.info(
                "Action CV consumer auto-run skipped: source/strategy mismatch screen_source=%s action_sequence=%s",
                is_screen_source,
                is_action_sequence,
            )
            return
        settings = self.model.capture_settings.action_cv_consumer_settings
        if not bool(getattr(settings, "delegate_labeling_llm", False)):
            logger.info(
                "Action CV consumer auto-run skipped: LLM delegation disabled settings=%s",
                _action_cv_settings_log_payload(settings),
            )
            return
        if not bool(getattr(settings, "auto_run_on_recording_stop", False)):
            logger.info(
                "Action CV consumer auto-run skipped: auto-run disabled settings=%s",
                _action_cv_settings_log_payload(settings),
            )
            return
        output_dir = self.action_sequence_controller.get_recording_output_dir()
        if not output_dir:
            logger.warning("Action CV consumer skipped: no action sequence output dir")
            self.view.set_source_status(
                self.tr("CV-разметка действий: нет папки записи")
            )
            return
        config = self._action_cv_consumer_config_from_settings(settings)
        frame_provider = self._build_action_cv_live_frame_provider()
        logger.info(
            "Action CV consumer auto-run requested: output_dir=%s settings=%s config=%s frame_provider=%s",
            output_dir,
            _action_cv_settings_log_payload(settings),
            _action_cv_config_log_payload(config),
            type(frame_provider).__name__ if frame_provider is not None else "",
        )
        started = self.action_cv_consumer_controller.start(
            output_dir,
            config=config,
            settings_manager=self.settings_manager,
            frame_provider=frame_provider,
        )
        logger.info(
            "Action CV consumer auto-run start result: output_dir=%s started=%s",
            output_dir,
            started,
        )

    def retry_action_cv_consumer(
        self,
        recording_dir: str | Path | None = None,
        *,
        action_id: str = "",
        action_ids: tuple[str, ...] | list[str] = (),
    ) -> bool:
        try:
            self.start_action_cv_consumer_operation(recording_dir, action_id=action_id, action_ids=action_ids)
        except (ValueError, RuntimeError):
            logger.exception("Action CV consumer retry rejected")
            return False
        return True

    def start_action_cv_consumer_operation(
        self, recording_dir: str | Path | None = None, *, action_id: str = "",
        action_ids: tuple[str, ...] | list[str] = (),
    ) -> dict:
        output_dir = str(recording_dir or self.get_action_cv_recording_dir() or "")
        if not output_dir:
            self.view.set_source_status(
                self.tr("CV-разметка действий: нет папки записи")
            )
            raise ValueError("capture.action_cv_recording_dir_missing")
        settings = self.model.capture_settings.action_cv_consumer_settings
        config = self._action_cv_consumer_config_from_settings(settings)
        normalized_action_ids = _normalize_action_ids(action_ids)
        normalized_action_id = str(action_id or "").strip()
        if not normalized_action_ids and normalized_action_id:
            normalized_action_ids = (normalized_action_id,)
        if normalized_action_ids:
            config = replace(config, action_ids=normalized_action_ids)
        frame_provider = self._build_action_cv_live_frame_provider()
        logger.info(
            "Action CV consumer retry requested: output_dir=%s action_ids=%s settings=%s config=%s frame_provider=%s",
            output_dir,
            list(normalized_action_ids),
            _action_cv_settings_log_payload(settings),
            _action_cv_config_log_payload(config),
            type(frame_provider).__name__ if frame_provider is not None else "",
        )
        operation = self.action_cv_consumer_controller.start_operation(
            output_dir,
            config=config,
            settings_manager=self.settings_manager,
            frame_provider=frame_provider,
        )
        self.view.set_source_status(self.tr("CV-разметка действий: повторный запуск"))
        return operation

    def cancel_action_cv_consumer(self) -> bool:
        cancelled = self.action_cv_consumer_controller.cancel()
        self.view.set_source_status(
            self.tr("VLM-разметка действий: отмена запрошена")
            if cancelled
            else self.tr("VLM-разметка действий: нет активной обработки")
        )
        return bool(cancelled)

    def _action_cv_consumer_config_from_settings(
        self,
        settings,
    ) -> ActionCvConsumerRunConfig:
        response_contract = str(
            getattr(settings, "llm_response_contract", "object_descriptor")
            or "object_descriptor"
        )
        execute_llm_plans = bool(getattr(settings, "execute_llm_plans", False))
        if response_contract == "object_descriptor":
            execute_llm_plans = False
        return ActionCvConsumerRunConfig(
            write_artifacts=True,
            overwrite_input=False,
            build_llm_requests=True,
            run_llm_planning=True,
            execute_llm_plans=execute_llm_plans,
            cache_llm_responses_on_disk=bool(
                getattr(settings, "cache_llm_responses_on_disk", True)
            ),
            method_catalog_profile=getattr(
                settings,
                "method_catalog_profile",
                "safe_local",
            ),
            image_privacy_mode=getattr(
                settings,
                "image_privacy_mode",
                "block_unredacted",
            ),
            max_images_per_action=getattr(settings, "max_images_per_action", 3),
            llm_response_contract=response_contract,
            descriptor_detail_level=getattr(
                settings,
                "descriptor_detail_level",
                "normal",
            ),
            include_future_search_recommendation=bool(
                getattr(settings, "include_future_search_recommendation", True)
            ),
            include_alternative_methods=bool(
                getattr(settings, "include_alternative_methods", True)
            ),
            require_review_default=bool(
                getattr(settings, "require_review_default", True)
            ),
            roi_hint_size_px=int(getattr(settings, "roi_hint_size_px", 192)),
            redaction_padding_px=int(getattr(settings, "redaction_padding_px", 16)),
            llm_queue_retry_count=int(getattr(settings, "llm_queue_retry_count", 0)),
        )

    def _build_action_cv_live_frame_provider(
        self,
    ) -> _ActionCvLiveFrameSnapshotProvider | None:
        frame_indices = self._action_cv_frame_indices()
        if not frame_indices:
            logger.info("Action CV live frame snapshot skipped: no action frame indices")
            return None
        frames: dict[int, QImage] = {}
        for frame_index in frame_indices:
            try:
                pixmap = self.model.get_frame(frame_index)
            except Exception:
                logger.debug(
                    "Action CV live frame snapshot skipped frame=%s",
                    frame_index,
                    exc_info=True,
                )
                continue
            if pixmap is None or getattr(pixmap, "isNull", lambda: True)():
                checker = getattr(self.model.frame_manager, "is_uncached_video_frame", None)
                if callable(checker) and checker(frame_index):
                    logger.error(
                        "Action CV snapshot skipped uncached video frame=%s; "
                        "async video frame provider is required",
                        frame_index,
                    )
                continue
            try:
                image = pixmap.toImage().copy()
            except Exception:
                logger.debug(
                    "Action CV live frame snapshot failed to copy frame=%s",
                    frame_index,
                    exc_info=True,
                )
                continue
            if not image.isNull():
                frames[frame_index] = image
        if not frames:
            logger.warning(
                "Action CV live frame snapshot empty: requested_indices=%s",
                frame_indices,
            )
            return None
        logger.info(
            "Action CV live frame snapshot prepared: %s/%s frames",
            len(frames),
            len(frame_indices),
        )
        return _ActionCvLiveFrameSnapshotProvider(frames)

    def _action_cv_frame_indices(self) -> tuple[int, ...]:
        try:
            records = self.model.get_action_frame_records()
        except Exception:
            logger.debug("Action CV failed to read action frame records", exc_info=True)
            return ()
        record_items = tuple(records or ())
        indices: list[int] = []
        for record in record_items:
            try:
                frame_index = int(_record_value(record, "frame_index", -1))
            except (TypeError, ValueError):
                continue
            if frame_index >= 0 and frame_index not in indices:
                indices.append(frame_index)
        result = tuple(sorted(indices))
        logger.debug(
            "Action CV frame indices collected: records=%s unique_frames=%s",
            len(record_items),
            len(result),
        )
        return result

    def _on_action_cv_consumer_started(self, session_dir: str) -> None:
        logger.info("Action CV consumer started for %s", session_dir)
        self.view.set_source_status(
            self.tr("CV-разметка действий: готовлю VLM-запросы")
        )

    def _on_action_cv_consumer_running_changed(self, running: bool) -> None:
        self.view.set_action_cv_consumer_running(bool(running))
        self._update_action_cv_input_availability()

    def _on_action_cv_consumer_progress(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        logger.info("Action CV consumer progress received: %s", _action_cv_progress_log_payload(payload))
        event = str(payload.get("event") or "")
        status_projection = payload.get("status_projection")
        if isinstance(status_projection, dict):
            self.model.set_action_cv_status_projection(status_projection)
            self._sync_action_cv_candidate_overlay()
            self.view.update_timeline_position(self.model.get_current_frame_number())
        elif event in {"llm_item_finished", "plan_run_finished"}:
            self._sync_action_cv_status_projection(payload)
            self._sync_action_cv_candidate_overlay()
            self.view.update_timeline_position(self.model.get_current_frame_number())

        message = self._action_cv_progress_message(payload)
        if message:
            self.view.set_source_status(message)
        if event == "llm_transport_starting":
            self._schedule_action_cv_wait_prompt(
                float(
                    payload.get("wait_check_minutes")
                    or self._action_cv_default_wait_check_minutes()
                )
            )
        elif event in {
            "llm_transport_finished",
            "llm_planning_cancelled",
            "llm_item_finished",
        }:
            self._stop_action_cv_wait_prompt()

    def _on_action_cv_consumer_finished(self, payload) -> None:
        self._sync_action_cv_status_projection(payload)
        stats = dict((payload or {}).get("stats", {}) or {})
        actions = int(stats.get("actions_total", 0) or 0)
        requests = int(stats.get("llm_requests_total", 0) or 0)
        plans = int(stats.get("llm_plans_total", 0) or 0)
        runs = int(stats.get("llm_plan_runs_total", 0) or 0)
        diagnostics = dict(stats.get("diagnostics_by_severity", {}) or {})
        llm_planning_stats = stats.get("llm_planning", {})
        if isinstance(llm_planning_stats, dict):
            llm_diagnostics = llm_planning_stats.get("diagnostics_by_severity", {})
            if isinstance(llm_diagnostics, dict):
                diagnostics = {
                    **diagnostics,
                    **{
                        key: int(diagnostics.get(key, 0) or 0)
                        + int(value or 0)
                        for key, value in llm_diagnostics.items()
                    },
                }
        errors = int(diagnostics.get("error", 0) or 0)
        message = self.tr(
            "CV-разметка действий: actions={actions}, requests={requests}, plans={plans}, runs={runs}, errors={errors}"
        ).format(
            actions=actions,
            requests=requests,
            plans=plans,
            runs=runs,
            errors=errors,
        )
        logger.info("Action CV consumer finished: %s", payload)
        self.view.set_source_status(message)
        self._stop_action_cv_wait_prompt()
        self._sync_action_cv_candidate_overlay()
        self.view.update_timeline_position(self.model.get_current_frame_number())

    def _on_action_cv_consumer_error(self, message: str) -> None:
        logger.error("Action CV consumer error: %s", message)
        self._stop_action_cv_wait_prompt()
        self.view.set_source_status(self.tr("CV-разметка действий: ошибка"))

    def _action_cv_progress_message(self, payload: dict) -> str:
        event = str(payload.get("event") or "")
        done = int(payload.get("actions_done") or 0)
        total = int(payload.get("actions_total") or 0)
        if event in {"indexing", "input_ready", "llm_requests_ready"}:
            return self.tr("CV-разметка действий: индексация")
        if event in {"llm_planning_started", "llm_item_started", "llm_item_finished"}:
            return self.tr("CV-разметка действий: VLM {done}/{total}").format(
                done=done,
                total=total,
            )
        if event == "llm_transport_starting":
            request_id = str(payload.get("request_id") or "")
            wait_check = int(payload.get("wait_check_minutes") or 0)
            transport = int(payload.get("transport_timeout_minutes") or 0)
            return self.tr(
                "CV-разметка действий: VLM-запрос {request_id}, контроль {wait_check} мин, предел {transport} мин"
            ).format(
                request_id=request_id,
                wait_check=wait_check,
                transport=transport,
            )
        if event == "llm_transport_finished":
            latency_ms = int(payload.get("latency_ms") or 0)
            return self.tr(
                "CV-разметка действий: VLM-ответ за {seconds:.1f} сек"
            ).format(seconds=latency_ms / 1000.0)
        if event == "llm_planning_cancelled":
            return self.tr("CV-разметка действий: VLM-отмена принята")
        if event in {"plan_run_started", "plan_run_finished"}:
            return self.tr("CV-разметка действий: CV {done}/{total}").format(
                done=done,
                total=total,
            )
        if event == "status_projection":
            return self.tr("CV-разметка действий: готово к review")
        return ""

    def _action_cv_default_wait_check_minutes(self) -> float:
        try:
            config = AutoTuneConfig.load(settings_manager=self.settings_manager)
            minutes = float(
                getattr(config.llm, "timeout", CV_VLM_DEFAULT_TIMEOUT_MINUTES)
                or CV_VLM_DEFAULT_TIMEOUT_MINUTES
            )
        except Exception:
            minutes = CV_VLM_DEFAULT_TIMEOUT_MINUTES
        return max(
            CV_VLM_MIN_TIMEOUT_MINUTES,
            min(CV_VLM_MAX_TIMEOUT_MINUTES, minutes),
        )

    def _schedule_action_cv_wait_prompt(self, minutes: float | None = None) -> None:
        try:
            value = (
                float(minutes)
                if minutes is not None
                else self._action_cv_wait_check_minutes
            )
        except Exception:
            value = CV_VLM_DEFAULT_TIMEOUT_MINUTES
        self._action_cv_wait_check_minutes = max(
            CV_VLM_MIN_TIMEOUT_MINUTES,
            min(CV_VLM_MAX_TIMEOUT_MINUTES, value),
        )
        interval_ms = int(self._action_cv_wait_check_minutes * 60_000)
        logger.info(
            "Action CV VLM wait prompt scheduled: minutes=%s interval_ms=%s",
            self._action_cv_wait_check_minutes,
            interval_ms,
        )
        self._action_cv_wait_timer.start(interval_ms)

    def _stop_action_cv_wait_prompt(self) -> None:
        if self._action_cv_wait_timer.isActive():
            self._action_cv_wait_timer.stop()
        self._action_cv_wait_prompt_active = False
        dialog = self._action_cv_wait_dialog
        self._action_cv_wait_dialog = None
        if dialog is not None:
            dialog.reject()

    def _show_action_cv_wait_prompt(self) -> None:
        if self._action_cv_wait_prompt_active:
            return
        if not self.action_cv_consumer_controller.is_running:
            return
        self._action_cv_wait_prompt_active = True
        box = QMessageBox(self.parent_widget)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(self.tr("Action CV VLM всё ещё работает"))
        box.setText(
            self.tr("VLM-разметка действий ждёт ответ уже {minutes:g} мин.").format(
                minutes=self._action_cv_wait_check_minutes
            )
        )
        box.setInformativeText(
            self.tr(
                "Можно продолжить ждать, остановить текущий запрос или изменить контроль ожидания для этого запуска."
            )
        )
        continue_btn = box.addButton(
            self.tr("Продолжить ждать"),
            QMessageBox.ButtonRole.AcceptRole,
        )
        change_btn = box.addButton(
            self.tr("Изменить контроль"),
            QMessageBox.ButtonRole.ActionRole,
        )
        stop_btn = box.addButton(
            self.tr("Остановить"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        box.setDefaultButton(continue_btn)
        box.setEscapeButton(continue_btn)
        from ui_common.non_blocking_dialogs import show_non_blocking_dialog

        self._action_cv_wait_dialog = box

        def finished(_result):
            if self._action_cv_wait_dialog is not box:
                return
            self._action_cv_wait_dialog = None
            self._action_cv_wait_prompt_active = False
            if not self.action_cv_consumer_controller.is_running:
                return
            clicked = box.clickedButton()
            if clicked is stop_btn:
                self.cancel_action_cv_consumer()
            elif clicked is change_btn:
                self._change_action_cv_wait_timeout()
            else:
                self._schedule_action_cv_wait_prompt(self._action_cv_wait_check_minutes)

        show_non_blocking_dialog(box, owner=self, on_finished=finished)

    def _change_action_cv_wait_timeout(self) -> None:
        from ui_common.non_blocking_dialogs import show_non_blocking_dialog

        dialog = QInputDialog(self.parent_widget)
        dialog.setWindowTitle(self.tr("Контроль ожидания VLM"))
        dialog.setLabelText(self.tr("Новый контроль ожидания, минут:"))
        dialog.setInputMode(QInputDialog.InputMode.IntInput)
        dialog.setIntRange(
            int(CV_VLM_MIN_TIMEOUT_MINUTES), int(CV_VLM_MAX_TIMEOUT_MINUTES)
        )
        dialog.setIntValue(int(round(self._action_cv_wait_check_minutes)))
        self._action_cv_wait_dialog = dialog
        self._action_cv_wait_prompt_active = True

        def finished(result):
            if self._action_cv_wait_dialog is not dialog:
                return
            self._action_cv_wait_dialog = None
            self._action_cv_wait_prompt_active = False
            if self.action_cv_consumer_controller.is_running:
                minutes = (
                    dialog.intValue()
                    if result == QInputDialog.DialogCode.Accepted
                    else self._action_cv_wait_check_minutes
                )
                self._schedule_action_cv_wait_prompt(float(minutes))

        show_non_blocking_dialog(dialog, owner=self, on_finished=finished)

    def _sync_action_cv_status_projection(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        session_dir = payload.get("session_dir")
        if not session_dir:
            return
        try:
            status = build_action_cv_status(session_dir, write_projection=False)
        except Exception:
            logger.exception("Failed to build Action CV status projection")
            return
        self.model.set_action_cv_status_projection(status)

    def set_action_cv_status_projection(self, projection: object | None) -> None:
        self.model.set_action_cv_status_projection(projection)
        self._sync_action_cv_candidate_overlay()
        self.view.update_timeline_position(self.model.get_current_frame_number())

    def _resolve_action_cv_recording_dir(self) -> Optional[str]:
        if not self._is_screen_source() or not self._is_action_sequence_strategy():
            return None
        output_dir = self.action_sequence_controller.get_recording_output_dir()
        return str(output_dir) if output_dir else None

    def _update_action_cv_input_availability(self) -> None:
        available = bool(
            self._resolve_action_cv_recording_dir()
            and self.model.get_frame_count() > 0
            and self._action_cv_frame_indices()
        )
        self.view.set_action_cv_input_available(available)

    def _resolve_user_action_output_dir(self) -> Optional[str]:
        if self._is_screen_source():
            if self._is_action_sequence_strategy():
                return self.action_sequence_controller.get_recording_output_dir()
            return self.recording_controller.get_recording_output_dir()

        if self._last_output_path:
            path = Path(self._last_output_path)
            if path.is_dir():
                return str(path)
            return str(path.parent)
        return None

    def _on_open_folder_clicked(self):
        if self._last_output_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self._last_output_path))

    def _on_error(self, error_message: str):
        self.view.show_error_message(error_message)
        self.error_occurred.emit(error_message)

    def _schedule_preview_sync(
        self,
        frame_index: int | None = None,
        *,
        delay_ms: int = 45,
    ) -> None:
        schedule_started = time.perf_counter()
        if self._cleanup_started:
            logger.debug("preview_sync.schedule.ignored_cleanup frame=%s", frame_index)
            return
        if self.source_controller.is_stream_active:
            logger.debug("preview_sync.schedule.ignored_stream frame=%s", frame_index)
            return
        if frame_index is None:
            frame_index = self.model.get_current_frame_number()
        try:
            normalized_frame = max(0, int(frame_index))
        except (TypeError, ValueError):
            logger.error("Invalid frame for deferred preview: %s", frame_index)
            return
        previous_frame = self._pending_preview_frame_index
        was_active = self._preview_sync_timer.isActive()
        self._pending_preview_frame_index = normalized_frame
        self._pending_preview_scheduled_at = time.perf_counter()
        self._preview_sync_timer.start(max(0, int(delay_ms)))
        logger.debug(
            "preview_sync.schedule frame=%s previous_pending=%s coalesced=%s "
            "delay_ms=%s schedule_call_ms=%.1f",
            normalized_frame,
            previous_frame,
            was_active,
            max(0, int(delay_ms)),
            _elapsed_ms(schedule_started),
        )

    def _flush_pending_preview_sync(self) -> None:
        flush_started = time.perf_counter()
        if self._cleanup_started or self.source_controller.is_stream_active:
            logger.debug(
                "preview_sync.flush.cancelled cleanup=%s stream_active=%s pending=%s",
                self._cleanup_started,
                self.source_controller.is_stream_active,
                self._pending_preview_frame_index,
            )
            self._pending_preview_frame_index = None
            self._pending_preview_scheduled_at = None
            return
        frame_index = self._pending_preview_frame_index
        scheduled_at = self._pending_preview_scheduled_at
        self._pending_preview_frame_index = None
        self._pending_preview_scheduled_at = None
        if frame_index is None:
            logger.debug("preview_sync.flush.empty elapsed_ms=%.1f", _elapsed_ms(flush_started))
            return
        current_frame = self.model.get_current_frame_number()
        queued_ms = (
            (time.perf_counter() - scheduled_at) * 1000.0
            if scheduled_at is not None
            else -1.0
        )
        if int(frame_index) != int(current_frame):
            logger.debug(
                "preview_sync.flush.stale requested=%s current=%s queued_ms=%.1f "
                "elapsed_ms=%.1f",
                frame_index,
                current_frame,
                queued_ms,
                _elapsed_ms(flush_started),
            )
            return
        logger.debug(
            "preview_sync.flush.start frame=%s queued_ms=%.1f",
            frame_index,
            queued_ms,
        )
        self._sync_preview_to_current_frame()
        total_ms = _elapsed_ms(flush_started)
        log_method = (
            logger.warning if total_ms >= _PREVIEW_SYNC_SLOW_MS else logger.debug
        )
        log_method(
            "preview_sync.flush.done frame=%s queued_ms=%.1f total_ms=%.1f",
            frame_index,
            queued_ms,
            total_ms,
        )

    def _sync_preview_to_current_frame(self):
        sync_started = time.perf_counter()
        frame_index = self.model.get_current_frame_number()
        fetch_started = time.perf_counter()
        frame = self.model.get_current_frame()
        fetch_ms = _elapsed_ms(fetch_started)
        if frame is None or frame.isNull():
            request_started = time.perf_counter()
            requested_external = self.source_controller.request_external_frame(frame_index)
            request_ms = _elapsed_ms(request_started)
            overlay_ms = 0.0
            loading_ms = 0.0
            clear_ms = 0.0
            branch = "missing"
            logger.debug(
                "preview_sync.current_frame.missing frame=%s fetch_ms=%.1f "
                "request_external=%s request_ms=%.1f",
                frame_index,
                fetch_ms,
                requested_external,
                request_ms,
            )
            if requested_external:
                overlay_started = time.perf_counter()
                self.view.set_action_cv_candidate_overlay(None)
                overlay_ms = _elapsed_ms(overlay_started)
                loading_started = time.perf_counter()
                self.view.show_preview_loading(
                    self.tr("Кадр загружается..."),
                    keep_current=False,
                )
                loading_ms = _elapsed_ms(loading_started)
                branch = "external_loading"
                total_ms = _elapsed_ms(sync_started)
                log_method = (
                    logger.warning
                    if total_ms >= _PREVIEW_SYNC_SLOW_MS
                    else logger.debug
                )
                log_method(
                    "preview_sync.current_frame.done frame=%s branch=%s "
                    "fetch_ms=%.1f request_external_ms=%.1f overlay_ms=%.1f "
                    "loading_ms=%.1f total_ms=%.1f",
                    frame_index,
                    branch,
                    fetch_ms,
                    request_ms,
                    overlay_ms,
                    loading_ms,
                    total_ms,
                )
                return
            overlay_started = time.perf_counter()
            self.view.set_action_cv_candidate_overlay(None)
            overlay_ms = _elapsed_ms(overlay_started)
            clear_started = time.perf_counter()
            self.view.clear_preview()
            clear_ms = _elapsed_ms(clear_started)
            total_ms = _elapsed_ms(sync_started)
            log_method = (
                logger.warning if total_ms >= _PREVIEW_SYNC_SLOW_MS else logger.debug
            )
            log_method(
                "preview_sync.current_frame.done frame=%s branch=%s "
                "fetch_ms=%.1f request_external_ms=%.1f overlay_ms=%.1f "
                "clear_ms=%.1f total_ms=%.1f",
                frame_index,
                branch,
                fetch_ms,
                request_ms,
                overlay_ms,
                clear_ms,
                total_ms,
            )
            return
        pixmap_size = f"{frame.width()}x{frame.height()}"
        update_started = time.perf_counter()
        self.view.update_preview(frame)
        update_ms = _elapsed_ms(update_started)
        overlay_started = time.perf_counter()
        self._sync_action_cv_candidate_overlay()
        overlay_ms = _elapsed_ms(overlay_started)
        total_ms = _elapsed_ms(sync_started)
        log_method = (
            logger.warning if total_ms >= _PREVIEW_SYNC_SLOW_MS else logger.debug
        )
        log_method(
            "preview_sync.current_frame.done frame=%s branch=cached_or_sync pixmap=%s "
            "fetch_ms=%.1f update_preview_ms=%.1f overlay_ms=%.1f total_ms=%.1f",
            frame_index,
            pixmap_size,
            fetch_ms,
            update_ms,
            overlay_ms,
            total_ms,
        )

    def _sync_action_cv_candidate_overlay(self, frame_index: int | None = None) -> None:
        if frame_index is None:
            frame_index = self.model.get_current_frame_number()
        self.view.set_action_cv_candidate_overlay(
            self.model.get_action_cv_overlay_for_frame(int(frame_index))
        )

    def _apply_action_cv_candidate_overlay(self, payload: dict) -> None:
        bbox = payload.get("primary_candidate_bbox")
        if (
            not isinstance(bbox, dict)
            or not bbox
            or not payload.get(
                "candidate_on_target_frame", payload.get("candidate_on_current_phase", True)
            )
        ):
            self._sync_action_cv_candidate_overlay()
            return
        current_frame = self.model.get_current_frame_number()
        try:
            frame_index = int(payload.get("frame_index", current_frame))
        except (TypeError, ValueError):
            self._sync_action_cv_candidate_overlay()
            return
        if frame_index != current_frame:
            self._sync_action_cv_candidate_overlay()
            return
        try:
            candidates_total = int(payload.get("candidates_total") or 0)
        except (TypeError, ValueError):
            candidates_total = 0
        overlay = {
            "kind": "action_cv",
            "action_id": str(payload.get("action_id") or ""),
            "frame_index": frame_index,
            "phase": str(payload.get("phase") or ""),
            "status": str(payload.get("status") or ""),
            "label": str(payload.get("label") or ""),
            "color_token": str(payload.get("color_token") or ""),
            "color": _action_cv_color_from_payload(payload),
            "candidate_id": str(payload.get("candidate_id") or ""),
            "candidates_total": candidates_total,
            "candidate_frame_phase": str(payload.get("candidate_frame_phase") or ""),
            "candidate_on_current_phase": bool(
                payload.get("candidate_on_current_phase", True)
            ),
            "primary_candidate_bbox": dict(bbox),
        }
        self.view.set_action_cv_candidate_overlay(overlay)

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
            self.action_sequence_controller.set_capture_region(capture_region)
        except Exception as exc:
            logger.error("Error while setting the default capture area: %s", exc)

    def _is_action_sequence_strategy(self) -> bool:
        return self.model.capture_settings.recording_strategy == "action_sequence"

    def start_recording(self, *, replace_external: bool = False) -> bool:
        if self._cleanup_started or self.has_pending_media_import():
            return False
        state = self.recording_state()
        if state in {"unavailable", "stopping"}:
            return False
        if state in {"starting", "recording"}:
            return True
        if state == "paused":
            return self.resume_recording()
        if self.model.frame_manager.has_external_source() and not replace_external:
            return self._confirm_external_recording_replacement()
        if self._is_screen_source():
            if self._is_action_sequence_strategy():
                if replace_external:
                    self.action_sequence_controller.start_recording(replace_external=True)
                else:
                    self.action_sequence_controller.start_recording()
                return self.action_sequence_controller.recording_state in {"starting", "recording"}
            if replace_external:
                self.recording_controller.start_recording(replace_external=True)
            else:
                self.recording_controller.start_recording()
            return self.recording_controller.recording_state in {"starting", "recording"}
        if self._is_live_source():
            return self.source_controller.start_recording(replace_external=replace_external)
        self.view.show_warning_message(
            self.tr("Для видеофайла и папки кадров доступно воспроизведение, а не запись")
        )
        return False

    def _confirm_external_recording_replacement(self) -> bool:
        if getattr(self, "_recording_replace_dialog", None) is not None:
            return False
        if not (self._is_screen_source() or self._is_live_source()):
            self.view.show_warning_message(self.tr("Выберите экран или live-источник для записи"))
            return False
        expected = timeline_revision(self)
        source_type = self._current_source_type()
        dialog = QMessageBox(self.parent_widget)
        dialog.setWindowTitle(self.tr("Заменить таймлайн записью"))
        dialog.setText(self.tr("Начало записи заменит текущие файловые источники. Продолжить?"))
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        self._recording_replace_dialog = dialog
        from ui_common.non_blocking_dialogs import show_non_blocking_dialog
        def finished(result):
            if self._recording_replace_dialog is not dialog:
                return
            self._recording_replace_dialog = None
            if (result == QMessageBox.StandardButton.Yes and not self._cleanup_started
                    and source_type == self._current_source_type()
                    and timeline_revision(self) == expected and not self.has_pending_media_import()):
                self.start_recording(replace_external=True)
        show_non_blocking_dialog(dialog, owner=self, on_finished=finished)
        return True

    def stop_recording(self) -> bool:
        dialog = getattr(self, "_recording_replace_dialog", None)
        if dialog is not None:
            # Revoke the callback before closing the non-blocking confirmation.
            self._recording_replace_dialog = None
            dialog.reject()
            return True
        for owner in (self.action_sequence_controller, self.recording_controller,
                      self.source_controller):
            state = owner.recording_state
            if state == "stopping":
                return True
            if state in {"starting", "recording", "paused"}:
                owner.stop_recording()
                return owner.recording_state in {"stopped", "stopping"}
        return self.recording_state() == "idle"

    def pause_recording(self) -> bool:
        if self._is_screen_source():
            if self.action_sequence_controller.is_recording:
                self.action_sequence_controller.pause_recording()
                return self.action_sequence_controller.is_paused
            self.recording_controller.pause_recording()
            return self.recording_controller.is_paused
        if self._is_live_source():
            return self.source_controller.pause_recording()
        return False

    def resume_recording(self) -> bool:
        if self._is_screen_source():
            if self.action_sequence_controller.is_paused:
                self.action_sequence_controller.resume_recording()
                return self.action_sequence_controller.is_recording
            self.recording_controller.resume_recording()
            return self.recording_controller.is_recording
        if self._is_live_source():
            return self.source_controller.resume_recording()
        return False

    def go_to_frame(self, frame_index: int):
        self.playback_controller.go_to_frame(frame_index)

    def append_image_files(self, paths, *, expected_source, apply=True):
        from .application.timeline_commands import append_image_files
        return append_image_files(self, paths, expected_source=expected_source, apply=apply)

    def insert_image_file(self, path, *, frame_gap, expected_source, apply=True):
        from .application.timeline_commands import insert_image_file
        return insert_image_file(self, path, frame_gap=frame_gap,
                                 expected_source=expected_source, apply=apply)

    def replace_frame_image(self, frame_index, path, *, expected_source, apply=True):
        from .application.timeline_commands import replace_frame_image
        return replace_frame_image(self, frame_index, path,
                                   expected_source=expected_source, apply=apply)

    def seek_frame(self, frame_index, *, expected_source, apply=True):
        from .application.timeline_commands import seek_frame
        return seek_frame(self, frame_index, expected_source=expected_source, apply=apply)

    def get_clip_groups(self):
        return self.model.frame_manager.get_clip_groups()

    def inspect_clip_groups(self):
        manager = self.model.frame_manager
        return {"clip_groups": self.get_clip_groups(), "clips": manager.get_timeline_media_clips(),
                "active_clip_group_id": self.active_clip_group_id,
                "source": CaptureTemporalSourceService(manager).revision_snapshot()}

    def set_clip_group_branch_resolver(self, resolver):
        """Selector names the branch element: ``resolver(id or key) -> id``; ``ValueError`` says why it cannot."""
        self._resolve_clip_group_branch = resolver

    def set_timeline_markup_reference_reader(self, reader):
        """Selector reports markup placed on frame ranges: ``reader(ranges) -> {element_ids, feature_ids}``."""
        self._timeline_markup_references = reader

    def remove_clips(self, clip_ids, *, expected_source, apply=True):
        from .application.timeline_commands import remove_clips
        return remove_clips(self, clip_ids, expected_source=expected_source, apply=apply)

    def remove_frames(self, frame_indices, *, expected_source, apply=True):
        from .application.timeline_commands import remove_frames
        return remove_frames(self, frame_indices, expected_source=expected_source, apply=apply)

    def describe_clip(self, clip_id, *, label=None, description=None, expected_source, apply=True):
        from .application.timeline_commands import describe_clip
        return describe_clip(self, clip_id, label=label, description=description,
                             expected_source=expected_source, apply=apply)

    def insert_folder_clip(self, spec, *, frame_gap=None, expected_source, apply=True, on_added=None):
        from .application.timeline_commands import insert_folder_clip
        return insert_folder_clip(self, spec, frame_gap=frame_gap, expected_source=expected_source,
                                  apply=apply, on_added=on_added)

    def reorder_clips(self, clip_ids, *, expected_source, apply=True):
        from .application.timeline_commands import reorder_clips
        return reorder_clips(self, clip_ids, expected_source=expected_source, apply=apply)

    def set_clip_groups(self, groups, *, expected_source, apply=True, arrange=None):
        from .application.clip_group_commands import set_clip_groups
        return set_clip_groups(self, groups, expected_source=expected_source, apply=apply, arrange=arrange)

    def activate_clip_group(self, group_id):
        from .application.clip_group_commands import group_branch
        group = next((row for row in self.get_clip_groups() if row["group_id"] == group_id), None)
        if group is None:
            return False
        try:
            group_branch(self, group)
        except ValueError:
            return False
        self.active_clip_group_id = group_id
        self.active_clip_group_changed.emit(group_id)
        self.clip_group_branch_requested.emit(group["branch_element_id"])
        return True

    def _sync_active_clip_group(self, frame_index):
        from .application.clip_group_commands import active_group_for_frame
        active = active_group_for_frame(self, frame_index)
        if active != self.active_clip_group_id:
            self.active_clip_group_id = active
            self.active_clip_group_changed.emit(active)

    def _refresh_clip_groups(self, *_args):
        self.clip_groups_changed.emit()
        self._sync_active_clip_group(self.model.get_current_frame_number())

    def _restore_pending_clip_groups(self):
        pending = self._pending_project_clip_groups
        self._pending_project_clip_groups = None
        if pending is None:
            return
        timeline_id, timeline_revision, groups = pending
        manager = self.model.frame_manager
        if manager.timeline_id != timeline_id or manager.timeline_revision != timeline_revision:
            raise RuntimeError("clip_group_restore_timeline_changed")
        manager.set_clip_groups(groups, restore=True)
        self._refresh_clip_groups()

    def recording_state(self) -> str:
        """Project real owner transitions and selected-source applicability.

        Reading this snapshot performs no capture, device probing or source
        replacement. A recording awaiting storage finalization remains stopping.
        """
        states = {owner.recording_state for owner in (
            self.recording_controller, self.action_sequence_controller,
            self.source_controller,
        )}
        for state in ("stopping", "recording", "paused", "starting"):
            if state in states:
                return state
        if self._cleanup_started:
            return "unavailable"
        if getattr(self, "_recording_replace_dialog", None) is not None:
            return "starting"
        if self.has_pending_media_import():
            return "unavailable"
        if self._is_screen_source():
            if not supports_screen_capture():
                return "unavailable"
            if self._is_action_sequence_strategy() and not supports_action_recording():
                return "unavailable"
            return "idle"
        if self._is_live_source() and supports_live_source_capture():
            return "idle"
        return "unavailable"

    def is_recording(self) -> bool:
        if any(controller.recording_state == "starting" for controller in (
            self.recording_controller, self.action_sequence_controller,
        )):
            return True
        if self.action_sequence_controller.is_recording:
            return True
        if self._is_live_source():
            return self.source_controller.recording_state in {"starting", "recording"}
        return self.recording_controller.is_recording

    def is_paused(self) -> bool:
        if self.action_sequence_controller.is_paused:
            return True
        if self._is_live_source():
            return self.source_controller.is_paused
        return self.recording_controller.is_paused

    def get_frame_count(self) -> int:
        return self.model.get_frame_count()

    def get_current_frame(self) -> Optional[QPixmap]:
        return self.model.get_current_frame()

    def get_current_frame_metadata(self) -> dict:
        return self.model.get_current_frame_metadata()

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

    def show_current_frame(self) -> bool:
        """Republish selection even if the playhead has not moved."""
        if (
            self._cleanup_started or self.model.get_frame_count() <= 0
            or self.is_recording() or self.is_paused()
            or self.source_controller.is_stream_active
            or self.has_pending_media_import()
        ):
            return False
        index = self.model.get_current_frame_number()
        self.view.update_timeline_position(index)
        self.frame_selected.emit(index)
        self._schedule_preview_sync(index, delay_ms=0)
        return True

    def add_initial_frame(self, pixmap: QPixmap, *, metadata: dict | None = None) -> bool:
        """Add a still only to an idle empty timeline; never replace its source."""
        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            raise ValueError("Initial timeline frame must be a nonempty QPixmap")
        if (
            self._cleanup_started or self.model.get_frame_count() > 0
            or self.model.frame_manager.has_external_source()
            or self.source_controller.is_media_update_pending
            or self.source_controller.is_stream_active
            or self.is_recording() or self.is_paused()
        ):
            return False
        return self.add_captured_frame(pixmap, metadata=metadata)

    def add_captured_frame(self, pixmap: QPixmap, *, metadata: dict | None = None,
                           replace_external: bool = False) -> bool:
        """Accept an explicit still through the ordinary recorded-frame owner."""
        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            raise ValueError("Captured timeline frame must be a nonempty QPixmap")
        if (self._cleanup_started or self.is_recording() or self.is_paused()
                or self.source_controller.is_stream_active or self.has_pending_media_import()):
            return False
        manager = self.model.frame_manager
        if manager.has_external_source() and not replace_external:
            return False
        # Validate/copy the caller-owned data before changing a source.
        owned_pixmap, owned_metadata = QPixmap(pixmap), deepcopy(metadata or {})
        if manager.has_external_source():
            index = manager.replace_external_with_captured_frame(owned_pixmap, owned_metadata)
            self.source_controller.clear_project_source()
            self.model.capture_settings.update_source_settings(source_type="screen", source_path="", source_paths=[], stream_url="")
        else:
            index = manager.add_frame(owned_pixmap, metadata=owned_metadata)
        self._project_timeline_restore_issue = ""
        self._project_timeline_restore_pending = False
        manager.set_current_frame(index)
        return self.show_current_frame()

    def add_derived_frame(self, image: QImage, *, metadata: dict | None = None) -> bool:
        """Append an edited image as a new lossless frame and select it.

        A file/video timeline is never replaced for an edit: the caller keeps
        its draft and offers another destination instead.
        """
        if not isinstance(image, QImage) or image.isNull():
            raise ValueError("Derived timeline frame must be a nonempty QImage")
        manager = self.model.frame_manager
        if (self._cleanup_started or self.is_recording() or self.is_paused()
                or self.source_controller.is_stream_active or self.has_pending_media_import()
                or manager.has_external_source()):
            return False
        index = manager.add_derived_frame(image.copy(), metadata=deepcopy(metadata or {}))
        self._project_timeline_restore_issue = ""
        self._project_timeline_restore_pending = False
        manager.set_current_frame(index)
        return self.show_current_frame()

    def clear_frames(self):
        if allow_timeline_edit(self):
            self.model.clear_frames()
            self._project_timeline_restore_issue = ""
            self._project_timeline_restore_pending = False

    def clear_project_timeline(self) -> None:
        self._pending_project_clip_groups = None
        restore = getattr(self, "_recorded_restore", None)
        if restore is not None:
            restore.cancel()
        self.playback_controller.stop_playback()
        if self.is_recording() or self.is_paused():
            if not self.stop_recording():
                raise RuntimeError("capture_recording_stop_failed")
        self.source_controller.clear_project_source()
        self.model.clear_frames()
        self.model.capture_settings.update_source_settings(
            source_type="screen",
            source_path="",
            source_paths=[],
            stream_url="",
        )
        self.view.clear_preview()
        self._project_timeline_restore_issue = ""
        self._project_timeline_restore_pending = False

    def delete_selected_frames(self, *, confirm: bool = True) -> int:
        return self.delete_selected_timeline_frames(confirm=confirm)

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

    def _settle_recording_before_close(self, closing_window: QWidget) -> None:
        producers = (self.recording_controller, self.action_sequence_controller, self.source_controller)
        stoppable = {"starting", "recording", "paused"}
        active = stoppable | {"stopping"}

        def settled() -> bool:
            return not self.model.frame_manager.storage_pending and all(
                owner.recording_state not in active for owner in producers
            )

        if settled():
            return

        # A floating Capture dock has its own window. Guard the caller's window
        # during stop callbacks and the nested event loop, never on an idle close.
        was_enabled = closing_window.isEnabled()
        try:
            if was_enabled:
                closing_window.setEnabled(False)
            for owner in producers:
                if owner.recording_state in stoppable:
                    owner.stop_recording()
            if settled():
                return

            from PySide6.QtCore import QEventLoop

            loop = QEventLoop()
            poll = QTimer(loop)
            poll.setInterval(50)
            deadline = time.monotonic() + 30.0

            def check():
                if settled() or time.monotonic() >= deadline:
                    loop.quit()

            poll.timeout.connect(check)
            poll.start()
            loop.exec()
            poll.stop()
            if not settled():
                raise TimeoutError(QCoreApplication.translate(
                    "CaptureMessages",
                    "Не завершено сохранение серии кадров",
                ))
        finally:
            if closing_window.isEnabled() != was_enabled:
                closing_window.setEnabled(was_enabled)

    def auto_save_recording_before_close(self, *, closing_window: QWidget) -> tuple[bool, str]:
        """Settle producers before Selector publishes the project-bound snapshot."""
        try:
            self._settle_recording_before_close(closing_window)
            # A completed write can still have failed, including on an idle close.
            error = self.model.frame_manager.storage_diagnostics().get("error")
            if error:
                raise OSError(error)
            return True, ""
        except Exception as exc:
            self.error_occurred.emit(self.tr("Ошибка сохранения таймлайна: {error}").format(error=exc))
            return False, str(exc)

    def start_live_source(self) -> bool:
        return self.source_controller.start_live_source()

    def stop_live_source(self) -> bool:
        return self.source_controller.stop_live_source()

    def get_project_timeline_state(self) -> dict[str, object] | None:
        issue = getattr(self, "_project_timeline_restore_issue", "")
        if issue or getattr(self, "_project_timeline_restore_pending", False):
            raise RuntimeError(self.tr("Сохранённый таймлайн не восстановлен: {error}").format(error=issue))
        if self.is_recording() or self.is_paused() or any(controller.recording_state in {"starting", "recording", "paused", "stopping"}
                for controller in (self.recording_controller, self.action_sequence_controller, self.source_controller)):
            raise RuntimeError(self.tr("Остановите запись перед сохранением состояния таймлайна"))
        frame_manager = self.model.frame_manager
        if not frame_manager.has_external_source():
            count = frame_manager.get_frame_count()
            state = {"kind": "recorded" if count else "empty", "sources": [], "clips": [],
                "frame_count": count, "current_frame": frame_manager.get_current_frame_number() if count else 0,
                "timeline_id": frame_manager.timeline_id, "timeline_revision": frame_manager.timeline_revision}
            if count:
                state["recorded"], state["recorded_wait_handle"] = frame_manager.recorded_timeline_snapshot()
            return state
        sources = frame_manager.get_timeline_media_source_specs()
        if not sources:
            raise RuntimeError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Таймлайн использует внешний источник, но список источников пуст.",
                )
            )
        return {
            "kind": "media",
            "sources": sources,
            "clips": frame_manager.get_timeline_media_clips(),
            "frame_count": frame_manager.get_frame_count(),
            "current_frame": frame_manager.get_current_frame_number(),
            "timeline_id": frame_manager.timeline_id,
            "timeline_revision": frame_manager.timeline_revision,
            "clip_groups": frame_manager.get_clip_groups(),
        }

    def import_media_sources(
        self,
        source_paths: object,
        *,
        append: bool = False,
        focus_frame_index: int | None = None,
        timeline_id: str | None = None,
        timeline_revision: int | None = None,
    ) -> bool:
        restore = getattr(self, "_recorded_restore", None)
        if restore is not None and restore.pending:
            return False
        if append:
            accepted = self.source_controller.open_media_sources(
                source_paths,
                focus_frame_index=focus_frame_index,
            )
        else:
            accepted = self.source_controller.replace_media_sources(
                source_paths,
                focus_frame_index=focus_frame_index,
                timeline_id=timeline_id,
                timeline_revision=timeline_revision,
            )
        if accepted and not self.source_controller.is_media_update_pending:
            self._project_timeline_restore_issue = ""
            self._project_timeline_restore_pending = False
            self.frame_selected.emit(self.model.get_current_frame_number())
        return accepted

    def has_pending_media_import(self) -> bool:
        restore = getattr(self, "_recorded_restore", None)
        return bool((restore is not None and restore.pending) or self.source_controller.is_media_update_pending)

    def restore_project_timeline_state(self, raw_state) -> bool:
        if (self._cleanup_started or self.is_recording() or self.is_paused()
                or self.source_controller.is_stream_active or self.has_pending_media_import()):
            return False
        try:
            state = normalize_project_timeline_state(raw_state)
            if state is None:
                return False
            if state.kind == "empty":
                self.clear_project_timeline()
                self.model.frame_manager.restore_timeline_identity(state.timeline_id, state.timeline_revision)
                return True
            if state.kind == "media":
                self._pending_project_clip_groups = (state.timeline_id, state.timeline_revision, state.clip_groups)
                self._project_timeline_restore_issue = self.tr("Восстановление ещё не завершено")
                self._project_timeline_restore_pending = True
                accepted = self.import_media_sources(state.sources, append=False,
                    focus_frame_index=state.current_frame, timeline_id=state.timeline_id,
                    timeline_revision=state.timeline_revision)
                if not accepted:
                    self.report_project_timeline_restore_failure("project_timeline_restore_rejected")
                elif not self.has_pending_media_import():
                    self._restore_pending_clip_groups()
                return accepted
            from .application.recorded_timeline_restore import RecordedTimelineRestore
            restore = getattr(self, "_recorded_restore", None)
            if restore is None:
                restore = RecordedTimelineRestore(self)
                restore.finished.connect(self._recorded_timeline_restored)
                self._recorded_restore = restore
            self._recorded_restore_revision = timeline_revision(self)
            self._project_timeline_restore_issue = self.tr("Восстановление ещё не завершено")
            self._project_timeline_restore_pending = True
            restore.start(state)
            self.media_import_state_changed.emit({"state": "loading", "operation": "recorded_restore"})
            return True
        except Exception as exc:
            self.report_project_timeline_restore_failure(str(exc))
            self.error_occurred.emit(self.tr("Ошибка восстановления таймлайна: {error}").format(error=exc))
            return False

    def is_project_timeline_restored(self) -> bool:
        """False while the saved frames of the project are loading and after a failure to load them."""
        return not (getattr(self, "_project_timeline_restore_issue", "")
                    or getattr(self, "_project_timeline_restore_pending", False))

    def report_project_timeline_restore_failure(self, message: str) -> None:
        """Preserve missing/failed project state until an explicit replacement."""
        self._project_timeline_restore_issue = str(message or "project_timeline_restore_failed")
        self._project_timeline_restore_pending = False
        self._pending_project_clip_groups = None

    def _recorded_timeline_restored(self, state, image, error):
        if self._cleanup_started:
            return
        if timeline_revision(self) != self._recorded_restore_revision:
            error = self.tr("Таймлайн изменился во время восстановления")
        if error:
            self.report_project_timeline_restore_failure(error)
            self.media_import_state_changed.emit({"state": "error", "operation": "recorded_restore"})
            self.error_occurred.emit(self.tr("Ошибка восстановления таймлайна: {error}").format(error=error))
            return
        self.source_controller.clear_project_source()
        self.model.frame_manager.restore_recorded_timeline(state, current_image=image)
        self.model.capture_settings.update_source_settings(source_type="screen", source_path="", source_paths=[], stream_url="")
        self._project_timeline_restore_issue = ""
        self._project_timeline_restore_pending = False
        self.media_import_state_changed.emit({"state": "completed", "operation": "recorded_restore"})
        self.show_current_frame()

    def pending_media_import_summary(self) -> str:
        restore = getattr(self, "_recorded_restore", None)
        if restore is not None and restore.pending:
            return self.tr("Восстановление записанного таймлайна")
        return self.source_controller.active_media_import_summary()

    def wait_for_pending_media_import_before_close(
        self,
        *,
        timeout_ms: int = 60_000,
    ) -> bool:
        restore = getattr(self, "_recorded_restore", None)
        if restore is not None and restore.pending:
            from PySide6.QtCore import QEventLoop
            loop = QEventLoop()
            timer = QTimer(loop)
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            restore.finished.connect(loop.quit)
            timer.start(timeout_ms)
            loop.exec()
            restore.finished.disconnect(loop.quit)
            timer.stop()
            if restore.pending:
                return False
        return self.source_controller.wait_for_active_media_import(
            timeout_ms=timeout_ms,
        )

    def cancel_pending_media_import_before_close(
        self,
        *,
        timeout_ms: int = 5_000,
    ) -> bool:
        restore = getattr(self, "_recorded_restore", None)
        if restore is not None and restore.pending:
            restore.cancel()
            self.report_project_timeline_restore_failure("project_timeline_restore_cancelled")
            self.media_import_state_changed.emit({"state": "cancelled", "operation": "recorded_restore"})
        return self.source_controller.cancel_active_media_import(timeout_ms=timeout_ms)

    def get_recording_duration(self) -> float:
        return self.model.get_recording_duration()

    def get_statistics(self) -> dict:
        return self.model.get_statistics()

    def cleanup(self):
        if self._cleanup_started:
            return
        try:
            self._cleanup_started = True
            self.desktop_capture_usage.request_close()
            self._window_registry.release(self.window_capture_session)
            dialog = getattr(self, "_recording_replace_dialog", None)
            if dialog is not None:
                self._recording_replace_dialog = None
                dialog.reject()
            restore = getattr(self, "_recorded_restore", None)
            if restore is not None:
                restore.cancel()
            self._capture_recovery.close()
            self._preview_sync_timer.stop()
            self._pending_preview_frame_index = None
            self._pending_preview_scheduled_at = None
            if self.recording_controller.is_recording:
                self.recording_controller.stop_recording()
            if self.action_sequence_controller.is_recording:
                self.action_sequence_controller.stop_recording()
            if self.source_controller.is_recording or self.source_controller.is_stream_active:
                self.source_controller.stop_live_source()
            if self.playback_controller.is_playing:
                self.playback_controller.stop_playback()
            self._cancel_video_cut_worker()

            self.recording_controller.cleanup()
            self.action_sequence_controller.cleanup()
            self.source_controller.cleanup()
            self.playback_controller.cleanup()
            self.export_controller.cleanup()
            self.capture_mode_controller.cleanup()
            self.action_cv_consumer_controller.cleanup()
            self.user_action_recorder.cleanup()
            self.view.cleanup()
            pending_action = self.action_sequence_controller.recording_state == "stopping"
            manager = self.model.frame_manager
            pending_storage = (
                pending_action
                or self.recording_controller.recording_state == "stopping"
                or self.source_controller.recording_state == "stopping"
                or manager.storage_pending
            )
            if pending_storage:
                # Keep the model's settings, frame index, and frame owner alive
                # until the finalizer has published every accepted frame.
                from PySide6.QtCore import QCoreApplication

                app = QCoreApplication.instance()
                model = self.model
                model.setParent(app)
                action = self.action_sequence_controller if pending_action else None
                if action is not None:
                    action.setParent(app)
                released = False

                def release_finished_storage():
                    nonlocal released
                    if released or (action is not None and action.recording_state == "stopping"):
                        return
                    released = True
                    manager.clear_frames()
                    manager.cleanup_storage()
                    model.deleteLater()
                    if action is not None:
                        action.deleteLater()

                manager.storage_settled.connect(release_finished_storage)
                model.cleanup(preserve_frames=True)
                if not (
                    pending_action
                    or self.recording_controller.recording_state == "stopping"
                    or self.source_controller.recording_state == "stopping"
                ):
                    manager.finish_storage()
            else:
                self.model.cleanup()
            logger.info("ScreenCaptureController cleaned up")
        except Exception as exc:
            logger.error("Error while cleaning up ScreenCaptureController: %s", exc)


def _normalize_action_ids(action_ids: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    for value in tuple(action_ids or ()):
        action_id = str(value or "").strip()
        if action_id and action_id not in normalized:
            normalized.append(action_id)
    return tuple(normalized)


def _record_value(record: object, key: str, default=None):
    if isinstance(record, dict):
        return record.get(key, default)
    return getattr(record, key, default)


def _action_cv_settings_log_payload(settings: object) -> dict:
    return {
        "delegate_labeling_llm": bool(
            getattr(settings, "delegate_labeling_llm", False)
        ),
        "auto_run_on_recording_stop": bool(
            getattr(settings, "auto_run_on_recording_stop", False)
        ),
        "cache_llm_responses_on_disk": bool(
            getattr(settings, "cache_llm_responses_on_disk", True)
        ),
        "method_catalog_profile": getattr(settings, "method_catalog_profile", ""),
        "image_privacy_mode": getattr(settings, "image_privacy_mode", ""),
        "max_images_per_action": getattr(settings, "max_images_per_action", ""),
        "llm_response_contract": getattr(settings, "llm_response_contract", ""),
        "execute_llm_plans": bool(getattr(settings, "execute_llm_plans", False)),
        "llm_queue_retry_count": getattr(settings, "llm_queue_retry_count", ""),
        "roi_hint_size_px": getattr(settings, "roi_hint_size_px", ""),
        "redaction_padding_px": getattr(settings, "redaction_padding_px", ""),
        "descriptor_detail_level": getattr(settings, "descriptor_detail_level", ""),
    }


def _action_cv_config_log_payload(config: ActionCvConsumerRunConfig) -> dict:
    return {
        "overwrite_input": bool(config.overwrite_input),
        "build_llm_requests": bool(config.build_llm_requests),
        "run_llm_planning": bool(config.run_llm_planning),
        "execute_llm_plans": bool(config.execute_llm_plans),
        "cache_llm_responses_on_disk": bool(config.cache_llm_responses_on_disk),
        "method_catalog_profile": config.method_catalog_profile,
        "image_privacy_mode": config.image_privacy_mode,
        "max_images_per_action": config.max_images_per_action,
        "llm_response_contract": config.llm_response_contract,
        "descriptor_detail_level": config.descriptor_detail_level,
        "include_future_search_recommendation": (
            config.include_future_search_recommendation
        ),
        "include_alternative_methods": config.include_alternative_methods,
        "require_review_default": config.require_review_default,
        "roi_hint_size_px": config.roi_hint_size_px,
        "redaction_padding_px": config.redaction_padding_px,
        "llm_queue_retry_count": config.llm_queue_retry_count,
        "action_ids": list(config.action_ids),
    }


def _action_cv_color_from_payload(payload: dict) -> str:
    explicit = str(payload.get("color") or "").strip()
    if explicit:
        return explicit
    token = str(payload.get("color_token") or "").strip()
    return {
        "muted": "#64748b",
        "neutral": "#475569",
        "info": "#38bdf8",
        "warning": "#f59e0b",
        "accent": "#a855f7",
        "success": "#22c55e",
        "danger": "#ef4444",
    }.get(token, "#38bdf8")


def _action_cv_progress_log_payload(payload: dict) -> dict:
    keys = (
        "event",
        "session_dir",
        "action_id",
        "action_index",
        "actions_done",
        "actions_total",
        "source_actions_total",
        "requests_total",
        "plans_total",
        "runs_total",
        "candidates_total",
        "status",
        "response_path",
    )
    return {key: payload.get(key) for key in keys if key in payload}
