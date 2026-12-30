from __future__ import annotations

import logging
import time
from collections import OrderedDict
from typing import Mapping

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractSpinBox,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QScrollBar,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ui_common.agent_ui_hooks import add_message_action

from .navigation_strip import TimelineNavigationStrip
from .header import TimelineHeader
from .hover_expansion import TimelineHoverExpansion
from .hover_preview import TimelineHoverPreview
from .clip_colors import clip_color
from .tracks.base import TimelineTrackPresentation
from .navigation import TimelineNavigationController
from .metrics_history import TimelineMetricsHistory
from .metrics_binding import (
    capture_frame_manager,
    has_exact_scope,
    payload_frame_index,
    payload_scope,
    record_matches_current_placement,
    resolve_result_scope,
    scopes_match,
)
from .plugins import (
    BuiltinTimelinePlugin,
    TimelinePluginContext,
    TimelinePluginEvent,
    TimelinePluginHost,
)
from .selection import (
    build_timeline_selection_region_backend,
    IntervalSelectionController,
    IntervalSelectionState,
    TimelineSelectionCoordinator,
)
from .selection_list_editor import TimelineSelectionListEditor
from .presentation_controller import TimelinePresentationController
from .frame_selection import TimelineFrameSelection
from .frame_projection import TimelineFrameProjection
from .selection_summary import TimelineSelectionSummary
from .settings import (
    TimelineModuleSettings,
    settings_from_mapping,
)
from .state import (
    coerce_backend_snapshot,
    frame_to_timestamp_ms,
    merge_runtime_state,
    TimelineRuntimeState,
    TimelineBackendSnapshot,
)
from .stored_thumbnail_loader import StoredThumbnailLoader
from .thumbnail_markup import normalize_thumbnail_markup, paint_thumbnail_markup
from .track_layer import TimelineTrackLayer
from .track_item_menu import show_track_item_menu, timeline_menu_scope
from .timeline_canvas import TimelineCanvas
from .tracks import TimelineTrackContext, TimelineTrackItem

logger = logging.getLogger(__name__)
_TIMELINE_REFRESH_SLOW_MS = 80.0
_TIMELINE_DEFERRED_REFRESH_MS = 35
_TIMELINE_THUMBNAIL_SCHEDULE_MS = 45
_TIMELINE_THUMBNAIL_METRIC_FLUSH_MS = 1000
_TIMELINE_THUMBNAIL_PUMP_MS = 8
_TIMELINE_THUMBNAIL_BUDGET_MS = 6.0
_TIMELINE_THUMBNAIL_SOURCE_CACHE_LIMIT = 256
_TIMELINE_THUMBNAIL_QUEUE_LIMIT = 384
_TIMELINE_VIDEO_THUMBNAIL_REQUEST_BUDGET = 4
_TIMELINE_EVENT_LOOP_PROBE_MS = 100
_TIMELINE_EVENT_LOOP_LAG_WARN_MS = 50.0
_TRACK_SLICE_CACHE_LIMIT = 24
_CURSOR_ONLY_STATE_FIELDS = frozenset(
    {
        "current_frame",
        "current_timestamp_ms",
        "time_known",
        "timestamp_quality",
        "source_timestamp_ns",
        "frame_duration_ns",
    }
)
_TRACK_CACHE_STATE_FIELDS = frozenset(
    {
        "ready",
        "source_type",
        "frame_count",
        "frame_rate",
        "total_duration_ms",
        "time_map",
        "zoom_level",
        "visible_start_frame",
        "visible_end_frame",
        "has_external_source",
        "can_play",
        "can_scrub",
        "can_zoom",
        "implementation",
    }
)


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


class CVAdvancedTimelineWidget(QWidget):
    record_clicked = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    play_clicked = Signal()
    prev_frame_clicked = Signal()
    next_frame_clicked = Signal()
    first_frame_clicked = Signal()
    last_frame_clicked = Signal()
    timeline_changed = Signal(int)
    loop_toggled = Signal(bool)

    initialized = Signal()
    binding_started = Signal()
    binding_finished = Signal()
    backend_sync_started = Signal()
    backend_sync_finished = Signal()
    ready_state_changed = Signal(bool)
    error_occurred = Signal(str)
    warning_emitted = Signal(str)
    status_message_changed = Signal(str)

    frame_count_changed = Signal(int)
    current_frame_changed = Signal(int)
    # Insertion index of the cursor between frames and what the last choice
    # named: "frame" (a thumbnail) or "gap" (a boundary on the ruler).
    insertion_cursor_changed = Signal(int, str)
    current_timestamp_changed = Signal(int)
    frame_rate_changed = Signal(float)
    playback_state_changed = Signal(str)
    playback_speed_changed = Signal(float)
    loop_state_changed = Signal(bool)
    source_type_changed = Signal(str)
    zoom_level_changed = Signal(float)
    viewport_changed = Signal(int, int)

    first_frame_requested = Signal()
    previous_frame_requested = Signal()
    next_frame_requested = Signal()
    last_frame_requested = Signal()
    play_requested = Signal()
    pause_requested = Signal()
    stop_requested = Signal()
    go_to_frame_requested = Signal(int)
    frame_activated = Signal(int)  # an explicit choice on the strip or a track, including the current frame
    go_to_timestamp_requested = Signal(int)
    playback_ranges_requested = Signal(object, str)
    playback_frame_filter_changed = Signal(object)
    show_all_frames_requested = Signal(bool)
    markup_crop_requested = Signal(bool)
    markup_crop_reset_requested = Signal()

    hovered_frame_changed = Signal(int)
    hovered_timestamp_changed = Signal(int)
    scrubber_pressed = Signal()
    scrubber_released = Signal()
    scrubber_moved = Signal(int)
    interval_selection_changed = Signal(object)
    interval_selection_committed = Signal(object)
    interval_selection_cleared = Signal()
    track_item_clicked = Signal(str, object)
    timeline_clip_remove_requested = Signal(object)
    timeline_clip_describe_requested = Signal(object)
    timeline_clip_reorder_requested = Signal(object)
    timeline_media_clear_requested = Signal()
    # (frame index, "right" or "bottom"): attach an image file to that image-file frame
    timeline_frame_image_attach_requested = Signal(int, str)
    # (frame index, "repack" or "trim"): rearrange the images attached to that frame
    timeline_frame_layout_edit_requested = Signal(int, str)
    delete_selected_frames_requested = Signal()
    annotate_selected_frames_requested = Signal()

    integration_event_emitted = Signal(str, object)
    debug_event_emitted = Signal(str, object)

    def __init__(
        self,
        settings: TimelineModuleSettings | None = None,
        track_metrics_source: object | None = None,
        frame_source: object | None = None,
        presentation_mode: str = "default",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._settings = settings or TimelineModuleSettings()
        self._presentation_mode = str(presentation_mode or "default")
        self.timeline_metrics_source = track_metrics_source or parent
        self._metrics_result_signal = None
        self._track_presentation: TimelineTrackPresentation | None = None
        self._media_clip_lane_visible = True
        self.timeline_frame_source = frame_source
        self._frame_bound_series_source: object | None = None
        self.timeline_metrics_history = TimelineMetricsHistory()
        self._recording_state = "stopped"
        self._compact_mode = False
        self._hover_expanded = True
        self._filmstrip_enabled = bool(self._settings.show_filmstrip)
        self._live_hover_preview = bool(self._settings.live_hover_preview)
        self._frame_annotation_source: object | None = None
        self._thumbnail_region_source: object | None = None
        self._thumbnail_markup_source: object | None = None
        self._action_frame_context_label = ""
        self._selection_details_expanded = False
        self._last_playback_scope_request = None
        self._dataset_annotation_available = False
        self._state = TimelineRuntimeState(implementation="advanced")
        self._cursor_gap = 0
        self._cursor_accent = "frame"
        self._cursor_gap_frame = -1
        self._scope_frames = None
        self._scope_token = None
        self._scope_label = ""
        self._scope_generation = 0
        self._scope_controls_visible = False
        self._navigation_help_text = ""
        self._track_empty_state_hint = ""
        self._pending_track_selection = ""
        self._frame_projection = TimelineFrameProjection(0)
        self._playback_frame_projection = None
        self._playback_frame_filter_cache = None
        self._last_frame_filter_request = None
        self._selection_interaction_mode = TimelineCanvas.INTERACTION_IDLE
        self._selection_controller = IntervalSelectionController(
            region_backend=build_timeline_selection_region_backend()
        )
        self._selection_state = IntervalSelectionState()
        self._selection_shortcuts: list[QShortcut] = []
        self._external_frame_ready_signal: object | None = None
        self._external_frame_state_signal: object | None = None
        self._timeline_revision_signal: object | None = None
        self._storage_frame_ready_signal = None
        self._pending_external_frames: set[int] = set()
        self._failed_external_frames: dict[int, str] = {}
        self._cleanup_started = False
        self._frame_thumbnail_cache: OrderedDict[
            tuple[int, int, int, int],
            QImage | None,
        ] = OrderedDict()
        self._frame_thumbnail_cache_limit = 96
        self._frame_thumbnail_revision = 0
        self._captured_thumbnail_origin = None
        self._frame_thumbnail_source_cache: OrderedDict[
            tuple[int, int],
            QImage | None,
        ] = OrderedDict()
        self._thumbnail_request_queue: OrderedDict[
            tuple[int, int, int, int, int],
            None,
        ] = OrderedDict()
        self._thumbnail_visible_generation = 0
        self._thumbnail_visible_signature: tuple[object, ...] | None = None
        self._thumbnail_pump_timer = QTimer(self)
        self._thumbnail_pump_timer.setSingleShot(True)
        self._thumbnail_pump_timer.timeout.connect(self._pump_thumbnail_queue)
        self._stored_thumbnail_loader = StoredThumbnailLoader(self)
        self._stored_thumbnail_loader.ready.connect(self._on_stored_thumbnail_ready)
        self._thumbnail_schedule_timer = QTimer(self)
        self._thumbnail_schedule_timer.setSingleShot(True)
        self._thumbnail_schedule_timer.timeout.connect(
            self._prepare_scheduled_timeline_thumbnails
        )
        self._thumbnail_schedule_reason = ""
        self._thumbnail_metric_counts: dict[str, int] = {}
        self._thumbnail_metric_max_ms: dict[str, float] = {}
        self._thumbnail_metric_timer = QTimer(self)
        self._thumbnail_metric_timer.setSingleShot(True)
        self._thumbnail_metric_timer.setInterval(_TIMELINE_THUMBNAIL_METRIC_FLUSH_MS)
        self._thumbnail_metric_timer.timeout.connect(self._flush_thumbnail_metrics)
        self._video_thumbnail_request_budget = 0
        self._event_loop_probe_timer = QTimer(self)
        self._event_loop_probe_timer.setInterval(_TIMELINE_EVENT_LOOP_PROBE_MS)
        self._event_loop_probe_timer.timeout.connect(self._probe_event_loop_lag)
        self._event_loop_probe_last = time.perf_counter()
        self._deferred_refresh_timer = QTimer(self)
        self._deferred_refresh_timer.setSingleShot(True)
        self._deferred_refresh_timer.timeout.connect(self._flush_deferred_refresh)
        self._deferred_refresh_reason = ""
        self._metrics_scope_validation_timer = QTimer(self)
        self._metrics_scope_validation_timer.setSingleShot(True)
        self._metrics_scope_validation_timer.timeout.connect(
            self._validate_metrics_source_placements
        )
        self._track_slice_cache: OrderedDict[
            tuple[object, ...],
            tuple[list[object], tuple[TimelineTrackItem, ...]],
        ] = OrderedDict()
        self._track_slice_revision = 0
        self._selection_coordinator = TimelineSelectionCoordinator(self)
        self._plugin_host = TimelinePluginHost(
            TimelinePluginContext(
                host_widget=self,
                metrics_source=self,
                settings=self._settings,
                runtime_state=self._state,
            )
        )
        self._plugin_host.activate(BuiltinTimelinePlugin(self))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._build_ui()
        self._hover_expansion = TimelineHoverExpansion(self)
        self.navigation = TimelineNavigationController(self)
        self._hover_preview = TimelineHoverPreview(self)
        self._hover_preview.source.markup_provider = self._thumbnail_markup
        self._connect_signals()
        self.frame_selection = TimelineFrameSelection(self)
        self.presentation_controller = TimelinePresentationController(self, self._settings)
        self._install_selection_shortcuts()
        self._bind_frame_source()
        self._bind_metrics_source()
        self.apply_settings_snapshot(self._settings)
        self._restore_persisted_selection_snapshot()
        self._event_loop_probe_last = time.perf_counter()
        self._event_loop_probe_timer.start()
        self.initialized.emit()

    def _build_ui(self) -> None:
        is_roi_mode = self._presentation_mode == "roi_analysis"
        self.header_bar = TimelineHeader(
            self,
            controls_variant="step_only" if is_roi_mode else "full",
        )
        self.transport_bar = self.header_bar
        self.playback_scope_picker = self.header_bar.playback_scope_picker
        self.playback_scope_picker.setVisible(not is_roi_mode)
        self.timeline_canvas = TimelineNavigationStrip(self, self)
        self.timeline_canvas.setObjectName("timelineNavigationStrip")
        self.track_layer = TimelineTrackLayer(self)
        self.track_layer.setObjectName("timelineTracks")
        self.track_empty_state_label = QLabel(self)
        self.track_empty_state_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.track_empty_state_label.setWordWrap(True)
        self.track_empty_state_label.setText("")
        self.selection_toolbar = self.header_bar.selection_toolbar
        self.selection_summary = TimelineSelectionSummary(self)
        self.selection_list_editor = TimelineSelectionListEditor(self)
        self.frame_badge = self.header_bar.frame_badge
        self.zoom_controls = self.header_bar.zoom_controls
        self.status_bar = self.header_bar.status_bar
        self.timeline_range_scrollbar = QScrollBar(Qt.Orientation.Horizontal, self)
        self.timeline_range_scrollbar.setObjectName("timelineRangeScrollBar")
        self.timeline_range_scrollbar.setVisible(False)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._layout.addWidget(self.header_bar)
        self._layout.addWidget(self.selection_summary)
        self._layout.addWidget(self.selection_list_editor)
        self._layout.addWidget(self.timeline_canvas)
        self._layout.addWidget(self.track_layer)
        self._layout.addWidget(self.timeline_range_scrollbar)
        self.track_empty_state_label.hide()
        self._retranslate_timeline_range_scrollbar()

    def set_timeline_accessory_actions(self, actions) -> None:
        """Mount the host's actions in the persistent timeline control strip."""
        self.header_bar.set_accessory_actions(actions)

    def set_hover_preview_width_provider(self, provider) -> None:
        """Let the composition host supply its current information-panel width."""
        self._hover_preview.set_width_provider(provider)

    @property
    def frame_projection(self):
        if self._frame_projection.frame_count != self._state.frame_count:
            self._scope_generation += 1
            self._frame_projection = TimelineFrameProjection(
                self._state.frame_count, self._bounded_scope_frames(), self._scope_generation,
            )
        return self._frame_projection

    def _bounded_scope_frames(self):
        if self._scope_frames is None:
            return None
        return tuple(frame for frame in self._scope_frames if 0 <= frame < self._state.frame_count)

    @property
    def playback_frame_filter(self):
        projection = self.frame_projection
        if projection is not self._playback_frame_projection:
            self._playback_frame_projection = projection
            self._playback_frame_filter_cache = (
                projection.intersect_ranges(0, self._state.frame_count - 1)
                if projection.is_filtered else None
            )
        return self._playback_frame_filter_cache

    def _publish_frame_filter(self):
        request = (self.frame_projection.generation, self.playback_frame_filter)
        if request != self._last_frame_filter_request:
            self._last_frame_filter_request = request
            self.playback_frame_filter_changed.emit(request[1])

    def set_frame_scope(self, frames, *, label: str = "", source_token=None) -> bool:
        """Project canonical frame IDs without replacing Capture or its playhead."""
        frames = None if frames is None else tuple(sorted(set(frames)))
        membership_changed = frames != self._scope_frames
        changed = membership_changed or source_token != self._scope_token
        self._scope_controls_visible = True
        self._scope_label = str(label)
        if changed:
            anchor = self._viewport_anchor()
            previous_zoom = self._state.zoom_level
            self._selection_coordinator.cancel_pointer_gesture()
            self._scope_frames, self._scope_token = frames, source_token
            # A revision-only token still invalidates hover and menu demand of
            # the previous generation; it is not a reason to move the viewport.
            self._scope_generation += 1
            self._frame_projection = TimelineFrameProjection(
                self._state.frame_count, self._bounded_scope_frames(), self._scope_generation,
            )
            self._hover_preview.dismiss()
            self._thumbnail_request_queue.clear()
            if membership_changed:
                self._restore_viewport(*anchor)
            self._invalidate_track_slice_cache("frame_scope")
            self._publish_frame_filter()
            if self._state.zoom_level != previous_zoom:
                self.zoom_level_changed.emit(self._state.zoom_level)
            self.viewport_changed.emit(self._state.visible_start_frame, self._state.visible_end_frame)
            self._refresh_ui()
        else:
            self._sync_frame_scope_controls()
        return changed

    def clear_frame_scope(self) -> None:
        self.set_frame_scope(None)
        self._scope_controls_visible = False
        self._sync_frame_scope_controls()

    def _viewport_anchor(self):
        """Capture the projection and range the user is looking at right now."""
        return self.frame_projection, (
            self._state.visible_start_frame, self._state.visible_end_frame,
        )

    def _restore_viewport(self, previous, visible_range) -> bool:
        """Re-express the previous viewport over the current projection.

        Appending frames, a new timeline revision or edited branch membership
        keep the frames that were visible. A view that showed everything keeps
        showing everything. Only a projection sharing no visible frame with the
        previous view falls back to the whole content.
        """
        projection = self.frame_projection
        state = self._state
        before = (state.visible_start_frame, state.visible_end_frame, state.zoom_level)
        if not projection.display_count:
            state.visible_start_frame = state.visible_end_frame = 0
        elif not previous.display_count:
            # First content: the configured zoom around the playhead.
            state.visible_start_frame, state.visible_end_frame = (
                self.navigation.centered_range(state.current_frame)
            )
        else:
            first, last = projection.position_range(*visible_range)
            if last < first or self.navigation.covers_all_positions(previous, *visible_range):
                first, last = 0, projection.display_count - 1
            (state.visible_start_frame, state.visible_end_frame,
             state.zoom_level) = self.navigation.window_for_positions(first, last)
        return before != (state.visible_start_frame, state.visible_end_frame, state.zoom_level)

    def _hidden_playhead(self) -> tuple[int, int | None] | None:
        """Current frame and its nearest displayed neighbour while filtered out."""
        projection = self.frame_projection
        frame = self._state.current_frame
        if (not projection.is_filtered or self._state.frame_count <= 0
                or projection.contains(frame)):
            return None
        if not projection.display_count:
            return frame, None
        return frame, projection.frame_at_position(projection.position_of_frame(frame))

    def _sync_hidden_playhead(self) -> None:
        hidden = self._hidden_playhead()
        can_navigate = (
            self._state.can_scrub
            and self._recording_state not in {"starting", "recording"}
        )
        self.header_bar.presentation_toolbar.set_hidden_playhead(
            None if hidden is None else hidden[0],
            None if hidden is None or not can_navigate else hidden[1],
        )

    def go_to_nearest_visible_frame(self) -> None:
        """Explicit navigation from a filtered-out playhead to the shown frames."""
        hidden = self._hidden_playhead()
        if hidden is not None and hidden[1] is not None:
            self._on_canvas_go_to_frame_requested(hidden[1])

    def _sync_frame_scope_controls(self) -> None:
        self.header_bar.presentation_toolbar.set_frame_scope(
            show_all=not self.frame_projection.is_filtered,
            label=self._scope_label,
            visible_count=self.frame_projection.display_count,
            total_count=self._state.frame_count,
            visible=self._scope_controls_visible,
        )
        self._sync_hidden_playhead()
        self.timeline_canvas.set_frame_scope_summary(
            total_count=self._state.frame_count,
            hidden_playhead=self._hidden_playhead() is not None,
        )

    def _navigate_transport(self, direction: str) -> None:
        projection = self.frame_projection
        if projection.is_filtered:
            if not projection.display_count:
                return
            if direction == "first":
                frame = projection.frame_at_position(0)
            elif direction == "last":
                frame = projection.frame_at_position(projection.display_count - 1)
            else:
                frame = projection.neighbor(self._state.current_frame, -1 if direction == "previous" else 1)
            if frame is not None:
                self._on_canvas_go_to_frame_requested(frame)
            return
        getattr(self, direction + "_frame_requested").emit()
        getattr(self, {"previous": "prev_frame_clicked"}.get(direction, direction + "_frame_clicked")).emit()

    def set_compact_mode(self, enabled: bool = True) -> None:
        previous_compact_mode = self._compact_mode
        self._compact_mode = bool(enabled)
        self._layout.setSpacing(1 if self._compact_mode else 2)
        transport_setter = getattr(self.transport_bar, "set_compact_mode", None)
        if callable(transport_setter):
            transport_setter(self._compact_mode)
        for widget in (
            self.timeline_canvas,
            self.selection_summary,
            self.track_layer,
        ):
            setter = getattr(widget, "set_compact_mode", None)
            if callable(setter):
                setter(self._compact_mode)
        self.timeline_range_scrollbar.setMaximumHeight(14 if self._compact_mode else 18)
        if previous_compact_mode != self._compact_mode:
            self._invalidate_track_slice_cache("compact_mode")
        self._refresh_ui()

    def hasHeightForWidth(self) -> bool:
        # The widget applies its own content height on resize. Exporting the
        # inner layout's height-for-width as well lets ancestor layouts cache
        # a previous hover state independently of these fixed bounds.
        return False

    def _update_content_minimum_height(self) -> None:
        required = self._layout.totalHeightForWidth(self.width())
        if required < 0:
            required = self._layout.sizeHint().height()
        if required >= 0 and (self.minimumHeight() != required or self.maximumHeight() != required):
            self.setFixedHeight(required)
            self.updateGeometry()

    def set_hover_expansion_enabled(self, enabled=True):
        self._hover_expansion.set_enabled(enabled)

    def set_hover_expanded(self, expanded):
        self._hover_expanded = bool(expanded)
        self.timeline_canvas.set_collapsed(not expanded)
        self._update_track_empty_state(self.track_layer._track_slices)
        self._update_selection_details_visibility()
        self.timeline_range_scrollbar.setVisible(
            expanded and self._state.visible_end_frame - self._state.visible_start_frame + 1
            < self._state.frame_count
        )
        self._layout.invalidate()
        self._update_content_minimum_height()
        if expanded:
            self.schedule_timeline_thumbnail_prepare("hover_expanded", delay_ms=0)
        else:
            self._thumbnail_pump_timer.stop()
            self._thumbnail_schedule_timer.stop()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_content_minimum_height()

    def event(self, event) -> bool:
        result = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, "_layout"):
            self._update_content_minimum_height()
        return result

    def _connect_signals(self) -> None:
        for direction in ("first", "previous", "next", "last"):
            getattr(self.transport_bar, direction + "_frame_requested").connect(
                lambda direction=direction: self._navigate_transport(direction)
            )
        self.header_bar.presentation_toolbar.show_all_frames_requested.connect(
            self.show_all_frames_requested.emit
        )
        self.header_bar.presentation_toolbar.nearest_visible_frame_requested.connect(
            self.go_to_nearest_visible_frame
        )
        self.header_bar.presentation_toolbar.markup_crop_toggled.connect(
            self.markup_crop_requested.emit
        )
        self.header_bar.presentation_toolbar.markup_crop_reset_requested.connect(
            self.markup_crop_reset_requested.emit
        )
        self.transport_bar.play_requested.connect(self.play_requested.emit)
        self.transport_bar.play_requested.connect(self.play_clicked.emit)
        self.transport_bar.pause_requested.connect(self.pause_requested.emit)
        self.transport_bar.stop_requested.connect(self.stop_requested.emit)
        self.transport_bar.record_clicked.connect(self.record_clicked.emit)
        self.transport_bar.pause_clicked.connect(self.pause_clicked.emit)
        self.transport_bar.stop_clicked.connect(self.stop_clicked.emit)
        self.transport_bar.playback_speed_changed.connect(
            self._on_transport_speed_changed
        )
        self.transport_bar.loop_toggled.connect(self._on_transport_loop_toggled)
        self.transport_bar.loop_toggled.connect(self.loop_toggled.emit)
        self.playback_scope_picker.scope_changed.connect(self._on_playback_scope_changed)

        self.timeline_canvas.hovered_frame_changed.connect(
            self._on_canvas_hovered_frame_changed
        )
        self.timeline_canvas.hovered_timestamp_changed.connect(
            self._on_canvas_hovered_timestamp_changed
        )
        self.timeline_canvas.scrubber_pressed.connect(self.scrubber_pressed.emit)
        self.timeline_canvas.scrubber_released.connect(self.scrubber_released.emit)
        self.timeline_canvas.scrubber_moved.connect(self.scrubber_moved.emit)
        self.timeline_canvas.go_to_frame_requested.connect(self.activate_frame)
        self.timeline_canvas.frames_picked.connect(self._on_frames_picked)
        self.track_layer.frames_picked.connect(self._on_frames_picked)
        self.timeline_canvas.insertion_cursor_requested.connect(
            self._on_canvas_insertion_cursor_requested
        )
        self.track_layer.go_to_frame_requested.connect(self.activate_frame)
        self.track_layer.track_item_clicked.connect(self._on_track_item_clicked)
        self.track_layer.track_chosen_by_pointer.connect(self._on_track_chosen_by_pointer)
        self.track_layer.track_item_context_menu_requested.connect(
            self._on_track_item_context_menu_requested
        )
        self.track_layer.media_clip_reorder_requested.connect(
            self.request_timeline_clip_reorder
        )
        self.timeline_canvas.visible_range_changed.connect(
            self._on_canvas_visible_range_changed
        )
        self.timeline_canvas.interval_selection_started.connect(
            self._on_interval_selection_started
        )
        self.timeline_canvas.interval_selection_preview_changed.connect(
            self._on_interval_selection_preview_changed
        )
        self.timeline_canvas.interval_selection_finished.connect(
            self._on_interval_selection_finished
        )
        self.timeline_canvas.frame_context_menu_requested.connect(
            self._on_frame_context_menu_requested
        )
        self.timeline_canvas.interval_selection_context_menu_requested.connect(
            self._on_interval_selection_context_menu_requested
        )
        self.timeline_canvas.active_interval_region_preview_changed.connect(
            self._on_active_interval_region_preview_changed
        )
        self.timeline_canvas.active_interval_region_finished.connect(
            self._on_active_interval_region_finished
        )
        self.timeline_canvas.interval_selection_cleared.connect(
            self._on_interval_selection_cleared
        )
        self._connect_selection_signals()

        self.zoom_controls.zoom_in_requested.connect(self.zoom_in)
        self.zoom_controls.zoom_out_requested.connect(self.zoom_out)
        self.zoom_controls.zoom_reset_requested.connect(self.zoom_reset)
        self.zoom_controls.fit_to_content_requested.connect(self.fit_to_content)
        self.zoom_controls.fit_to_current_frame_requested.connect(
            self.fit_to_current_frame
        )
        self.frame_badge.go_to_frame_requested.connect(
            self._on_frame_number_requested
        )

    def _retranslate_timeline_range_scrollbar(self) -> None:
        self.timeline_range_scrollbar.setToolTip(
            self.tr("Прокрутить видимый диапазон таймлайна")
        )
        self.timeline_range_scrollbar.setAccessibleName(
            self.timeline_range_scrollbar.toolTip()
        )
        self.timeline_canvas.setAccessibleName(self.tr("Навигация по кадрам"))
        self._navigation_help_text = (
            self.tr(
                "Нажмите на кадр для перехода. ←/→ — соседний кадр. "
                "Ctrl+колесо — масштаб, колесо — прокрутка."
            )
            if self.transport_bar.play_button.isHidden()
            else self.tr(
                "Нажмите на кадр для перехода. ←/→ — соседний кадр; Home/End — начало/конец; "
                "Пробел — воспроизведение. Ctrl+колесо — масштаб, колесо — прокрутка."
            )
        ) + "\n" + self.tr(
            "Нажмите на линейку с номерами, чтобы поставить курсор между кадрами: "
            "новый снимок экрана станет там отдельным кадром. Выбранный кадр снимок расширяет."
        )
        self._sync_navigation_tooltip()
        self.track_layer.setAccessibleName(self.tr("Дорожки таймлайна"))

    def _sync_navigation_tooltip(self) -> None:
        """Navigation help stays available; track state only adds to it."""
        self.timeline_canvas.setToolTip("\n".join(
            text for text in (self._navigation_help_text, self._track_empty_state_hint) if text
        ))

    def _connect_selection_signals(self) -> None:
        self.selection_toolbar.annotate_requested.connect(self.request_dataset_annotation)
        self.selection_toolbar.clear_requested.connect(self.clear_interval_selection)
        self.selection_toolbar.focus_requested.connect(
            self.focus_active_interval_selection
        )
        self.selection_toolbar.export_requested.connect(
            self.export_interval_selection_manifest
        )
        self.selection_toolbar.export_otio_like_requested.connect(
            self.export_interval_selection_otio_like
        )
        self.selection_toolbar.import_requested.connect(
            self.import_interval_selection_manifest
        )
        self.selection_toolbar.import_otio_like_requested.connect(
            self.import_interval_selection_otio_like
        )
        self.selection_toolbar.details_toggled.connect(
            self.set_selection_details_expanded
        )
        self.selection_list_editor.active_selection_requested.connect(
            self.set_active_interval_selection
        )
        self.selection_list_editor.undo_requested.connect(
            self.undo_interval_selection_change
        )
        self.selection_list_editor.redo_requested.connect(
            self.redo_interval_selection_change
        )
        self.selection_list_editor.remove_selection_requested.connect(
            self.remove_interval_selection
        )
        self.selection_list_editor.metadata_update_requested.connect(
            self.update_interval_selection_metadata
        )
        self.selection_list_editor.interval_bounds_requested.connect(
            self._selection_coordinator.update_interval_selection_bounds
        )
        self.selection_list_editor.dataset_split_requested.connect(
            self.apply_interval_selection_dataset_split
        )
        self.selection_list_editor.duplicate_selection_requested.connect(
            self.duplicate_interval_selection
        )
        self.selection_list_editor.split_selection_requested.connect(
            self.split_interval_selection_at_current_frame
        )
        self.selection_list_editor.merge_selection_requested.connect(
            self.merge_interval_selection_with_neighbors
        )

    def _on_playback_scope_changed(self, mode: str) -> None:
        self.sync_playback_scope()

    def sync_playback_scope(self, *, force: bool = False) -> None:
        """Project committed interval bounds into Capture's playback API."""
        if self._cleanup_started or self._presentation_mode == "roi_analysis":
            return
        mode = self.playback_scope_picker.mode
        snapshot = self._selection_coordinator.selection_snapshot()
        selections = (
            (snapshot.active,) if mode == "active" and snapshot.active is not None
            else snapshot.selections if mode == "selected" else ()
        )
        ranges = tuple(
            (selection.interval.normalized_start_frame, selection.interval.normalized_end_frame)
            for selection in selections
            if selection.interval is not None and not selection.is_draft
        )
        request = (mode, ranges, self._state.frame_count, id(self.timeline_frame_source))
        if not force and request == self._last_playback_scope_request:
            return
        # Backend setters may synchronously publish a snapshot and refresh us.
        self._last_playback_scope_request = request
        self.playback_ranges_requested.emit(ranges, mode)

    def _install_selection_shortcuts(self) -> None:
        shortcuts = (
            (QKeySequence.StandardKey.Undo, self._trigger_undo_selection_shortcut),
            (QKeySequence.StandardKey.Redo, self._trigger_redo_selection_shortcut),
            (QKeySequence("Ctrl+Shift+Z"), self._trigger_redo_selection_shortcut),
            (QKeySequence("Ctrl+D"), self._trigger_duplicate_selection_shortcut),
            (QKeySequence("Ctrl+E"), self._trigger_split_selection_shortcut),
            (QKeySequence("Ctrl+M"), self._trigger_merge_selection_shortcut),
            (QKeySequence("Del"), self._trigger_remove_selection_shortcut),
        )
        for sequence, callback in shortcuts:
            shortcut = QShortcut(sequence, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            self._selection_shortcuts.append(shortcut)

    def _selection_shortcuts_blocked_by_text_input(self) -> bool:
        widget = QApplication.focusWidget()
        while widget is not None:
            if isinstance(
                widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)
            ):
                return widget is self or self.isAncestorOf(widget)
            widget = widget.parentWidget()
        return False

    def _active_selection_id_for_shortcut(self) -> str:
        active = self.get_active_interval_selection()
        return str(getattr(active, "selection_id", "") or "")

    def _trigger_undo_selection_shortcut(self) -> None:
        if self._selection_shortcuts_blocked_by_text_input():
            return
        self.undo_interval_selection_change()

    def _trigger_redo_selection_shortcut(self) -> None:
        if self._selection_shortcuts_blocked_by_text_input():
            return
        self.redo_interval_selection_change()

    def _trigger_duplicate_selection_shortcut(self) -> None:
        if self._selection_shortcuts_blocked_by_text_input():
            return
        selection_id = self._active_selection_id_for_shortcut()
        if selection_id:
            self.duplicate_interval_selection(selection_id)

    def _trigger_split_selection_shortcut(self) -> None:
        if self._selection_shortcuts_blocked_by_text_input():
            return
        selection_id = self._active_selection_id_for_shortcut()
        if selection_id:
            self.split_interval_selection_at_current_frame(selection_id)

    def _trigger_merge_selection_shortcut(self) -> None:
        if self._selection_shortcuts_blocked_by_text_input():
            return
        selection_id = self._active_selection_id_for_shortcut()
        if selection_id:
            self.merge_interval_selection_with_neighbors(selection_id)

    def _trigger_remove_selection_shortcut(self) -> None:
        if self._selection_shortcuts_blocked_by_text_input():
            return
        selection_id = self._active_selection_id_for_shortcut()
        if selection_id:
            self.remove_interval_selection(selection_id)

    def _invalidate_track_slice_cache(self, reason: str = "") -> None:
        if self._track_slice_cache:
            logger.debug(
                "timeline_track_cache.invalidate reason=%s entries=%s",
                reason,
                len(self._track_slice_cache),
            )
        self._track_slice_revision += 1
        self._track_slice_cache.clear()

    def set_frame_bound_series_source(self, source: object | None) -> None:
        if source is self._frame_bound_series_source:
            return
        self._frame_bound_series_source = source
        self._invalidate_track_slice_cache("frame_bound_series_source")
        self._refresh_ui()

    def refresh_frame_bound_series_markers(self) -> None:
        self._invalidate_track_slice_cache("frame_bound_series_captures")
        self._refresh_ui()

    def register_timeline_plugin(self, plugin: object) -> None:
        """Expose the existing plugin/provider registry to presentation adapters.

        Sequence and other workspaces must add lanes through this seam rather
        than reaching into the widget's private plugin host or duplicating the
        track layer.  Plugin replacement remains owned by
        :class:`TimelinePluginHost`.
        """

        self._plugin_host.activate(plugin)
        self._invalidate_track_slice_cache("external_plugin_registered")
        self._refresh_ui()

    def unregister_timeline_plugin(self, plugin_id: str) -> None:
        """Deactivate a previously registered presentation plugin."""

        self._plugin_host.deactivate(str(plugin_id or ""))
        self._invalidate_track_slice_cache("external_plugin_unregistered")
        self._refresh_ui()

    def refresh_timeline_tracks(self) -> None:
        """Invalidate provider slices after an adapter-owned data update."""

        self._invalidate_track_slice_cache("external_provider_data")
        self._schedule_deferred_refresh("external_provider_data")

    def set_track_presentation(self, presentation: TimelineTrackPresentation | None) -> None:
        """Change visible lanes without changing Capture or interval selection."""
        if presentation is self._track_presentation:
            return
        self._track_presentation = presentation
        self._invalidate_track_slice_cache("tab_presentation")
        self._refresh_ui()

    def set_media_clip_lane_visible(self, visible: bool) -> None:
        """Locally hide original clip lanes while the group browser is shown."""
        visible = bool(visible)
        if visible == self._media_clip_lane_visible:
            return
        self._media_clip_lane_visible = visible
        self._invalidate_track_slice_cache("clip_group_presentation")
        self._refresh_ui()

    def get_active_frame_bound_series_area_id(self) -> str:
        getter = getattr(
            self._frame_bound_series_source,
            "get_active_frame_bound_series_area_id",
            None,
        )
        if not callable(getter):
            return ""
        return str(getter() or "").strip()

    def get_frame_bound_series_captures(
        self,
        area_id: str,
    ) -> object:
        getter = getattr(
            self._frame_bound_series_source,
            "get_frame_bound_series_captures",
            None,
        )
        if not callable(getter):
            return ()
        return getter(area_id)

    def _schedule_deferred_refresh(self, reason: str) -> None:
        if self._cleanup_started:
            return
        normalized = str(reason or "unknown")
        if self._deferred_refresh_reason:
            self._deferred_refresh_reason = (
                f"{self._deferred_refresh_reason},{normalized}"
            )
        else:
            self._deferred_refresh_reason = normalized
        if not self._deferred_refresh_timer.isActive():
            self._deferred_refresh_timer.start(_TIMELINE_DEFERRED_REFRESH_MS)
        logger.debug(
            "timeline_refresh.deferred reason=%s active=%s delay_ms=%s",
            normalized,
            self._deferred_refresh_timer.isActive(),
            _TIMELINE_DEFERRED_REFRESH_MS,
        )

    def _flush_deferred_refresh(self) -> None:
        if self._cleanup_started:
            return
        reason = self._deferred_refresh_reason or "timer"
        self._deferred_refresh_reason = ""
        logger.debug("timeline_refresh.deferred_flush reason=%s", reason)
        self._refresh_ui()

    def _current_frame_inside_visible_range(self) -> bool:
        projection = self.frame_projection
        if self._state.frame_count <= 0 or not projection.display_count:
            return True
        frame = self._state.current_frame
        if not projection.contains(frame):
            # A filtered-out playhead has no cell. Follow its nearest shown
            # neighbour, and stay put while that neighbour is already visible.
            frame = projection.frame_at_position(projection.position_of_frame(frame))
        return self._state.visible_start_frame <= frame <= self._state.visible_end_frame

    def _ensure_current_frame_visible(self) -> bool:
        if self._current_frame_inside_visible_range():
            return False
        old_range = (
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )
        self._sync_viewport_to_current_frame()
        return old_range != (
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )

    def _refresh_current_frame_ui(self) -> None:
        if self._cleanup_started:
            return
        refresh_started = time.perf_counter()
        canvas_started = time.perf_counter()
        canvas_signals_blocked = self.timeline_canvas.blockSignals(True)
        try:
            self.timeline_canvas.set_frame_projection(self.frame_projection)
            self.timeline_canvas.set_current_frame(self._state.current_frame)
            self._sync_insertion_cursor()
            self.timeline_canvas.set_time_map(self._state.time_map)
            self.timeline_canvas.set_visible_range(
                self._state.visible_start_frame,
                self._state.visible_end_frame,
            )
        finally:
            self.timeline_canvas.blockSignals(canvas_signals_blocked)
        canvas_ms = _elapsed_ms(canvas_started)

        track_started = time.perf_counter()
        self.track_layer.set_frame_projection(self.frame_projection)
        self.track_layer.set_time_map(self._state.time_map)
        self.track_layer.set_visible_range(
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )
        self.track_layer.set_current_frame(self._state.current_frame)
        self.presentation_controller.refresh()
        self._sync_hidden_playhead()
        self.timeline_canvas.set_frame_scope_summary(
            total_count=self._state.frame_count,
            hidden_playhead=self._hidden_playhead() is not None,
        )
        track_ms = _elapsed_ms(track_started)

        badge_started = time.perf_counter()
        self.transport_bar.set_frame_position(
            self._state.current_frame, self._state.frame_count
        )
        self.frame_badge.set_navigation_enabled(
            self._state.can_scrub and self.frame_projection.display_count > 0
            and self._recording_state not in {"starting", "recording"}
        )
        self.frame_badge.set_frame_rate(self._state.frame_rate)
        self.frame_badge.set_frame_count(self._state.frame_count)
        self.frame_badge.set_current_frame(self._state.current_frame)
        self.frame_badge.set_current_timestamp(self._state.current_timestamp_ms)
        self.frame_badge.set_time_context(
            self._state.time_known, self._state.timestamp_quality, self._state.source_timestamp_ns
        )
        badge_ms = _elapsed_ms(badge_started)

        scroll_started = time.perf_counter()
        self.navigation.sync_scrollbar()
        scroll_ms = _elapsed_ms(scroll_started)

        thumbnail_started = time.perf_counter()
        self._enqueue_current_frame_thumbnail()
        self.schedule_timeline_thumbnail_prepare("current_frame")
        thumbnail_ms = _elapsed_ms(thumbnail_started)

        total_ms = _elapsed_ms(refresh_started)
        log_method = (
            logger.warning if total_ms >= _TIMELINE_REFRESH_SLOW_MS else logger.debug
        )
        log_method(
            "timeline_current_frame.refresh_ui frame=%s visible=%s-%s "
            "canvas_ms=%.1f track_ms=%.1f badge_ms=%.1f scrollbar_ms=%.1f "
            "thumbnail_enqueue_ms=%.1f total_ms=%.1f",
            self._state.current_frame,
            self._state.visible_start_frame,
            self._state.visible_end_frame,
            canvas_ms,
            track_ms,
            badge_ms,
            scroll_ms,
            thumbnail_ms,
            total_ms,
        )

    def _refresh_ui(self) -> None:
        if self._cleanup_started:
            return
        refresh_started = time.perf_counter()
        # The canvas recentres itself around the playhead when its projection
        # changes. The widget owns the viewport and republishes it below.
        canvas_signals_blocked = self.timeline_canvas.blockSignals(True)
        try:
            self.timeline_canvas.set_frame_projection(self.frame_projection)
        finally:
            self.timeline_canvas.blockSignals(canvas_signals_blocked)
        self.track_layer.set_frame_projection(self.frame_projection)
        self._sync_frame_scope_controls()
        self._publish_frame_filter()
        transport_started = time.perf_counter()
        self.transport_bar.set_playback_state(self._state.playback_state)
        self.transport_bar.set_recording_state(self._recording_state)
        self.transport_bar.set_source_type(self._state.source_type)
        self.transport_bar.set_playback_speed(self._state.playback_speed)
        self.transport_bar.set_loop_enabled(self._state.loop_enabled)
        self.transport_bar.set_controls_enabled(
            (self._state.can_play or self._state.can_scrub) and self.frame_projection.display_count > 0
        )
        transport_ms = _elapsed_ms(transport_started)

        canvas_started = time.perf_counter()
        canvas_signals_blocked = self.timeline_canvas.blockSignals(True)
        try:
            self.timeline_canvas.set_frame_count(self._state.frame_count)
            self.timeline_canvas.set_frame_rate(self._state.frame_rate)
            self.timeline_canvas.set_time_map(self._state.time_map)
            self.timeline_canvas.set_current_frame(self._state.current_frame)
            self._sync_insertion_cursor()
            self.timeline_canvas.set_zoom_level(self._state.zoom_level)
            self.timeline_canvas.set_selection_region_backend(
                self._selection_controller.region_backend
            )
            self.timeline_canvas.set_interaction_mode(self._selection_interaction_mode)
            self.timeline_canvas.set_visible_range(
                self._state.visible_start_frame,
                self._state.visible_end_frame,
            )
        finally:
            self.timeline_canvas.blockSignals(canvas_signals_blocked)
        canvas_ms = _elapsed_ms(canvas_started)

        selection_started = time.perf_counter()
        self.selection_summary.set_frame_projection(self.frame_projection)
        self._selection_coordinator.sync_selection_presentation()
        self.sync_playback_scope()
        self.playback_scope_picker.setEnabled(
            self._state.can_play and self._recording_state not in {"starting", "recording"}
        )
        self.frame_selection.refresh()
        self.selection_toolbar.set_annotation_enabled(
            available=self._dataset_annotation_available,
            enabled=self._can_annotate_selected_frames(),
        )
        selection_ms = _elapsed_ms(selection_started)

        track_prepare_started = time.perf_counter()
        self.track_layer.set_time_map(self._state.time_map)
        self.track_layer.set_visible_range(
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )
        self.track_layer.set_current_frame(self._state.current_frame)
        track_prepare_ms = _elapsed_ms(track_prepare_started)

        track_build_started = time.perf_counter()
        track_slices, clips, track_cache_hit = self._build_track_slices()
        track_build_ms = _elapsed_ms(track_build_started)

        track_apply_started = time.perf_counter()
        self.track_layer.set_track_slices(track_slices)
        self.timeline_canvas.set_clip_spans(clips)
        self._apply_pending_track_selection()
        self.presentation_controller.refresh()
        self._update_track_empty_state(track_slices)
        track_apply_ms = _elapsed_ms(track_apply_started)

        badge_started = time.perf_counter()
        self.transport_bar.set_frame_position(
            self._state.current_frame, self._state.frame_count
        )
        self.frame_badge.set_navigation_enabled(
            self._state.can_scrub and self.frame_projection.display_count > 0
            and self._recording_state not in {"starting", "recording"}
        )
        self.frame_badge.set_frame_rate(self._state.frame_rate)
        self.frame_badge.set_frame_count(self._state.frame_count)
        self.frame_badge.set_current_frame(self._state.current_frame)
        self.frame_badge.set_current_timestamp(self._state.current_timestamp_ms)
        self.frame_badge.set_time_context(
            self._state.time_known, self._state.timestamp_quality, self._state.source_timestamp_ns
        )
        badge_ms = _elapsed_ms(badge_started)

        controls_started = time.perf_counter()
        self.navigation.sync_zoom_controls()
        self.zoom_controls.set_zoom_enabled(
            self._state.can_zoom and self._state.frame_count > 0
        )
        self.navigation.sync_scrollbar()

        self.status_bar.set_implementation(self._state.implementation)
        self.status_bar.set_selection_backend(
            self._selection_controller.region_backend_name
        )
        self.status_bar.set_ready(self._state.ready)
        self.status_bar.set_status_message(
            self._state.status_message or self._action_frame_context_label
        )
        self._update_selection_details_visibility()
        controls_ms = _elapsed_ms(controls_started)

        total_ms = _elapsed_ms(refresh_started)
        track_ids = ",".join(
            str(getattr(track_slice.descriptor, "track_id", ""))
            for track_slice in track_slices
        )
        log_method = (
            logger.warning if total_ms >= _TIMELINE_REFRESH_SLOW_MS else logger.debug
        )
        log_method(
            "timeline_refresh.done frame=%s total_frames=%s visible=%s-%s "
            "zoom=%.2f track_count=%s tracks=%s track_cache_hit=%s "
            "transport_ms=%.1f canvas_ms=%.1f selection_ms=%.1f "
            "track_prepare_ms=%.1f track_build_ms=%.1f "
            "track_apply_ms=%.1f badge_ms=%.1f controls_status_ms=%.1f total_ms=%.1f",
            self._state.current_frame,
            self._state.frame_count,
            self._state.visible_start_frame,
            self._state.visible_end_frame,
            self._state.zoom_level,
            len(track_slices),
            track_ids,
            track_cache_hit,
            transport_ms,
            canvas_ms,
            selection_ms,
            track_prepare_ms,
            track_build_ms,
            track_apply_ms,
            badge_ms,
            controls_ms,
            total_ms,
        )
        self.schedule_timeline_thumbnail_prepare("refresh_ui")

    def _thumbnail_visible_signature_value(self) -> tuple[object, ...]:
        rect = self.timeline_canvas._timeline_rect()
        width_getter = getattr(self.timeline_canvas, "_thumbnail_width", None)
        height_getter = getattr(self.timeline_canvas, "_thumbnail_height", None)
        thumbnail_width = int(width_getter(rect)) if callable(width_getter) else 0
        thumbnail_height = int(height_getter(rect)) if callable(height_getter) else 0
        return (
            self._state.frame_count,
            self.frame_projection.generation,
            self._state.visible_start_frame,
            self._state.visible_end_frame,
            round(float(self._state.zoom_level), 4),
            self.timeline_canvas.width(),
            self.timeline_canvas.height(),
            thumbnail_width,
            thumbnail_height,
            self._compact_mode,
            self._filmstrip_enabled,
        )

    def _sync_thumbnail_visible_generation(self, reason: str) -> int:
        signature = self._thumbnail_visible_signature_value()
        if self._thumbnail_visible_signature != signature:
            self._thumbnail_visible_signature = signature
            self._thumbnail_visible_generation += 1
            self._record_thumbnail_metric("visible_generation_bump")
            logger.debug(
                "timeline_thumbnail.visible_generation.bump generation=%s reason=%s "
                "visible=%s-%s canvas=%sx%s",
                self._thumbnail_visible_generation,
                reason,
                self._state.visible_start_frame,
                self._state.visible_end_frame,
                self.timeline_canvas.width(),
                self.timeline_canvas.height(),
            )
        return self._thumbnail_visible_generation

    def _record_thumbnail_metric(
        self,
        name: str,
        count: int = 1,
        *,
        elapsed_ms: float | None = None,
    ) -> None:
        normalized = str(name or "unknown")
        if count:
            self._thumbnail_metric_counts[normalized] = (
                self._thumbnail_metric_counts.get(normalized, 0) + int(count)
            )
        if elapsed_ms is not None:
            previous = self._thumbnail_metric_max_ms.get(normalized, 0.0)
            self._thumbnail_metric_max_ms[normalized] = max(previous, float(elapsed_ms))
        if not self._thumbnail_metric_timer.isActive():
            self._thumbnail_metric_timer.start()

    def _flush_thumbnail_metrics(self) -> None:
        if not self._thumbnail_metric_counts and not self._thumbnail_metric_max_ms:
            return
        counts = " ".join(
            f"{name}={value}"
            for name, value in sorted(self._thumbnail_metric_counts.items())
        )
        max_ms = " ".join(
            f"{name}_max_ms={value:.1f}"
            for name, value in sorted(self._thumbnail_metric_max_ms.items())
        )
        logger.debug(
            "timeline_thumbnail.metrics visible_generation=%s queue=%s cache=%s "
            'source_cache=%s pending_external=%s counts="%s" max="%s"',
            self._thumbnail_visible_generation,
            len(self._thumbnail_request_queue),
            len(self._frame_thumbnail_cache),
            len(self._frame_thumbnail_source_cache),
            len(self._pending_external_frames),
            counts,
            max_ms,
        )
        self._thumbnail_metric_counts.clear()
        self._thumbnail_metric_max_ms.clear()

    @Slot()
    def _probe_event_loop_lag(self) -> None:
        now = time.perf_counter()
        elapsed_ms = (now - self._event_loop_probe_last) * 1000.0
        self._event_loop_probe_last = now
        lag_ms = elapsed_ms - float(_TIMELINE_EVENT_LOOP_PROBE_MS)
        if lag_ms < _TIMELINE_EVENT_LOOP_LAG_WARN_MS:
            return
        logger.debug(
            "timeline_ui.event_loop_lag lag_ms=%.1f interval_ms=%s frame=%s "
            "visible=%s-%s thumbnail_queue=%s pending_external=%s "
            "video_budget=%s",
            lag_ms,
            _TIMELINE_EVENT_LOOP_PROBE_MS,
            self._state.current_frame,
            self._state.visible_start_frame,
            self._state.visible_end_frame,
            len(self._thumbnail_request_queue),
            len(self._pending_external_frames),
            self._video_thumbnail_request_budget,
        )

    def schedule_timeline_thumbnail_prepare(
        self,
        reason: str = "external",
        delay_ms: int | None = None,
    ) -> None:
        if self._cleanup_started:
            return
        normalized_reason = str(reason or "external")
        self._sync_thumbnail_visible_generation(normalized_reason)
        reasons = [item for item in self._thumbnail_schedule_reason.split(",") if item]
        if normalized_reason not in reasons:
            reasons.append(normalized_reason)
        self._thumbnail_schedule_reason = ",".join(reasons[-6:])
        interval_ms = (
            _TIMELINE_THUMBNAIL_SCHEDULE_MS
            if delay_ms is None
            else max(0, int(delay_ms))
        )
        # Throttle, rather than debounce: playback/recording can keep producing
        # updates faster than the interval, but visible previews must still fill.
        if (
            not self._thumbnail_schedule_timer.isActive()
            or interval_ms < self._thumbnail_schedule_timer.remainingTime()
        ):
            self._thumbnail_schedule_timer.start(interval_ms)

    def _visible_timeline_thumbnail_request(
        self,
    ) -> tuple[list[int], int, int]:
        if self._state.frame_count <= 0:
            return [], 0, 0
        rect = self.timeline_canvas._timeline_rect()
        tile_getter = getattr(self.timeline_canvas, "_tile_frames", None)
        width_getter = getattr(self.timeline_canvas, "_thumbnail_width", None)
        height_getter = getattr(self.timeline_canvas, "_thumbnail_height", None)
        if not (
            callable(tile_getter) and callable(width_getter) and callable(height_getter)
        ):
            return [], 0, 0
        tiles = tile_getter(rect)
        frames: list[int] = []
        seen: set[int] = set()
        for _tile_rect, frame_index in tiles:
            normalized_frame = max(
                0,
                min(int(frame_index), self._state.frame_count - 1),
            )
            if normalized_frame in seen:
                continue
            seen.add(normalized_frame)
            frames.append(normalized_frame)
        return (
            frames,
            max(1, int(width_getter(rect))),
            max(1, int(height_getter(rect))),
        )

    def _prepare_scheduled_timeline_thumbnails(self) -> None:
        if self._cleanup_started:
            return
        reason = self._thumbnail_schedule_reason or "timer"
        self._thumbnail_schedule_reason = ""
        prepare_started = time.perf_counter()
        if not self.has_timeline_filmstrip_enabled():
            logger.debug(
                "timeline_thumbnail.scheduler.skipped reason=%s cause=filmstrip_disabled",
                reason,
            )
            return
        if not self.has_timeline_thumbnail_source():
            logger.debug(
                "timeline_thumbnail.scheduler.skipped reason=%s cause=no_source",
                reason,
            )
            return
        frames, thumbnail_width, thumbnail_height = (
            self._visible_timeline_thumbnail_request()
        )
        if not frames:
            logger.debug(
                "timeline_thumbnail.scheduler.skipped reason=%s cause=no_visible_frames",
                reason,
            )
            return

        video_external_source = self._is_video_external_source()
        if video_external_source:
            if self._pending_external_frames:
                self._video_thumbnail_request_budget = 0
            else:
                self._video_thumbnail_request_budget = (
                    _TIMELINE_VIDEO_THUMBNAIL_REQUEST_BUDGET
                )
        else:
            self._video_thumbnail_request_budget = 0

        queued_count = 0
        skipped_count = 0
        for frame_index in frames:
            if self._enqueue_timeline_thumbnail(
                frame_index,
                thumbnail_width,
                thumbnail_height,
                front=False,
            ):
                queued_count += 1
            else:
                skipped_count += 1

        total_ms = _elapsed_ms(prepare_started)
        if (
            queued_count
            or video_external_source
            or total_ms >= _TIMELINE_REFRESH_SLOW_MS
        ):
            log_method = (
                logger.warning
                if total_ms >= _TIMELINE_REFRESH_SLOW_MS
                else logger.debug
            )
            log_method(
                "timeline_thumbnail.scheduler.done reason=%s frames=%s size=%sx%s "
                "queued=%s skipped=%s video=%s video_budget_remaining=%s "
                "pending_external=%s queue=%s total_ms=%.1f",
                reason,
                len(frames),
                thumbnail_width,
                thumbnail_height,
                queued_count,
                skipped_count,
                video_external_source,
                self._video_thumbnail_request_budget,
                len(self._pending_external_frames),
                len(self._thumbnail_request_queue),
                total_ms,
            )

    def _bind_metrics_source(self) -> None:
        result_ready = getattr(self.timeline_metrics_source, "result_ready", None)
        if result_ready is not None and hasattr(result_ready, "connect"):
            result_ready.connect(self._on_metrics_payload_ready)
            self._metrics_result_signal = result_ready

    def _unbind_metrics_source(self) -> None:
        signal = self._metrics_result_signal
        self._metrics_result_signal = None
        if signal is not None:
            try:
                signal.disconnect(self._on_metrics_payload_ready)
            except (RuntimeError, TypeError):
                pass

    def set_timeline_metrics_source(self, source: object | None) -> None:
        """Borrow CV results independently of the Capture-owned frame backend."""
        if source is self.timeline_metrics_source:
            return
        self._unbind_metrics_source()
        self.timeline_metrics_source = source
        self._hover_preview.source.set_sources(self.timeline_frame_source, source)
        self.timeline_metrics_history.clear()
        self._bind_metrics_source()
        self.refresh_timeline_tracks()

    def _bind_frame_source(self) -> None:
        signal = getattr(self.timeline_frame_source, "external_frame_ready", None)
        if signal is not None and hasattr(signal, "connect"):
            signal.connect(self._on_external_frame_ready)
            self._external_frame_ready_signal = signal
        state_signal = getattr(
            self.timeline_frame_source,
            "external_frame_state_changed",
            None,
        )
        if state_signal is not None and hasattr(state_signal, "connect"):
            state_signal.connect(self._on_external_frame_state_changed)
            self._external_frame_state_signal = state_signal
        manager = capture_frame_manager(
            self.timeline_frame_source,
            self.timeline_metrics_source,
        )
        storage_signal = getattr(manager, "storage_frame_ready", None)
        if storage_signal is not None:
            storage_signal.connect(self._on_external_frame_ready)
            self._storage_frame_ready_signal = storage_signal
        revision_signal = getattr(manager, "timeline_revision_changed", None)
        if revision_signal is not None and hasattr(revision_signal, "connect"):
            revision_signal.connect(self._on_capture_timeline_revision_changed)
            self._timeline_revision_signal = revision_signal
            self._captured_thumbnail_origin = self._capture_thumbnail_origin()

    @Slot(int)
    def _on_external_frame_ready(self, frame_index: int) -> None:
        if self._cleanup_started:
            return
        normalized_frame = max(0, int(frame_index))
        self._pending_external_frames.discard(normalized_frame)
        self._failed_external_frames.pop(normalized_frame, None)
        self._invalidate_frame_thumbnail_cache(normalized_frame)
        if (
            self._state.frame_count > 0
            and self._state.visible_start_frame
            <= normalized_frame
            <= self._state.visible_end_frame
        ):
            self.schedule_timeline_thumbnail_prepare(
                "external_frame_ready",
                delay_ms=0,
            )
            self._repaint_timeline_surfaces()

    @Slot(object)
    def _on_external_frame_state_changed(self, payload: object) -> None:
        if self._cleanup_started:
            return
        if not isinstance(payload, Mapping):
            return
        try:
            frame_index = max(0, int(payload.get("frame_index") or 0))
        except (TypeError, ValueError):
            return
        state = str(payload.get("state") or "")
        if state in {"queued", "decoding"}:
            self._pending_external_frames.add(frame_index)
            self._failed_external_frames.pop(frame_index, None)
        elif state == "failed":
            self._pending_external_frames.discard(frame_index)
            self._failed_external_frames[frame_index] = str(payload.get("error") or "")
            self._invalidate_frame_thumbnail_cache(frame_index)
        elif state in {"ready", "cancelled", "stale"}:
            self._pending_external_frames.discard(frame_index)
            if state == "ready":
                self._failed_external_frames.pop(frame_index, None)
            self._invalidate_frame_thumbnail_cache(frame_index)

        if (
            self._state.frame_count > 0
            and self._state.visible_start_frame
            <= frame_index
            <= self._state.visible_end_frame
        ):
            if state == "ready":
                self.schedule_timeline_thumbnail_prepare(
                    "external_frame_state_ready",
                    delay_ms=0,
                )
            self._repaint_timeline_surfaces()

    def _repaint_timeline_surfaces(self) -> None:
        if self._cleanup_started:
            return
        self.timeline_canvas.update()
        self.track_layer.update()

    def _sync_metrics_history_state(self) -> None:
        self._discard_metrics_from_replaced_capture_sources()
        self.timeline_metrics_history.set_frame_count(self._state.frame_count)
        self.timeline_metrics_history.set_current_position(
            self._state.current_frame,
            self._state.current_timestamp_ms,
        )

    def _discard_metrics_from_replaced_capture_sources(self) -> None:
        manager = capture_frame_manager(
            self.timeline_frame_source,
            self.timeline_metrics_source,
        )
        if manager is None or not bool(
            getattr(manager, "has_external_source", lambda: False)()
        ):
            return
        clips_getter = getattr(manager, "get_timeline_media_clips", None)
        if not callable(clips_getter):
            return
        valid_source_revisions = {
            (str(clip.get("asset_id") or ""), str(clip.get("asset_revision_id") or ""))
            for clip in clips_getter()
            if isinstance(clip, Mapping)
        }
        discarded = self.timeline_metrics_history.discard_records_for_missing_source_revisions(
            valid_source_revisions
        )
        if discarded:
            self._invalidate_track_slice_cache("capture_source_replaced")

    def _capture_thumbnail_origin(self) -> tuple[str, str, int | None] | None:
        manager = capture_frame_manager(
            self.timeline_frame_source, self.timeline_metrics_source,
        )
        if manager is not None and manager.get_frame_count() > 0:
            ref = manager.timeline_mapping_service().resolve_placement(0).source_frame_ref
            return (ref.asset_id, ref.asset_revision_id, ref.source_frame_ordinal)
        return None

    @Slot(object)
    def _on_capture_timeline_revision_changed(self, payload: object) -> None:
        if self._cleanup_started:
            return
        origin = self._capture_thumbnail_origin()
        reason = payload.get("reason") if isinstance(payload, Mapping) else None
        # Appending preserves existing thumbnails; source replacement/deletion
        # changes the placement of retained indices and invalidates the cache.
        if reason != "captured_frame_added" or origin != self._captured_thumbnail_origin:
            self.frame_selection.invalidate_source()
            self._invalidate_frame_thumbnail_cache()
        self._captured_thumbnail_origin = origin
        self._invalidate_track_slice_cache("capture_timeline_revision_pending")
        self._schedule_deferred_refresh("capture_timeline_revision_pending")
        self._metrics_scope_validation_timer.start(0)

    def _validate_metrics_source_placements(self) -> None:
        if self._cleanup_started:
            return
        manager = capture_frame_manager(
            self.timeline_frame_source,
            self.timeline_metrics_source,
        )
        if manager is None:
            return
        invalid_ids = {
            record.record_id
            for record in self.timeline_metrics_history.records()
            if not record_matches_current_placement(manager, record)
        }
        if self.timeline_metrics_history.discard_record_ids(invalid_ids):
            self._invalidate_track_slice_cache("capture_scope_invalidated")
            self._schedule_deferred_refresh("capture_scope_invalidated")

    def _set_selection_interaction_mode(self, mode: str) -> None:
        self._selection_interaction_mode = str(mode or TimelineCanvas.INTERACTION_IDLE)
        self.timeline_canvas.set_interaction_mode(self._selection_interaction_mode)

    def _restore_persisted_selection_snapshot(self) -> None:
        self._selection_coordinator.restore_persisted_selection_snapshot()

    def _update_selection_details_visibility(self) -> None:
        snapshot = self._selection_coordinator.get_interval_selection_snapshot()
        selections = tuple(getattr(snapshot, "selections", ()) or ())
        active = getattr(snapshot, "active", None)
        has_selection_data = bool(selections) or (
            active is not None and getattr(active, "interval", None) is not None
        )
        self.selection_summary.setVisible(
            self._hover_expanded and has_selection_data and self._selection_details_expanded
        )
        self.selection_list_editor.setVisible(
            self._hover_expanded and has_selection_data and self._selection_details_expanded
        )
        details_setter = getattr(self.selection_toolbar, "set_details_expanded", None)
        if callable(details_setter):
            details_setter(self._selection_details_expanded)

    def _track_slice_cache_key(self) -> tuple[object, ...]:
        return (
            self._track_slice_revision,
            self._state.frame_count,
            self._state.frame_rate,
            self._state.visible_start_frame,
            self._state.visible_end_frame,
            round(float(self._state.zoom_level), 3),
            self._state.source_type,
            self._state.ready,
            self._state.implementation,
            self._compact_mode,
            self._filmstrip_enabled,
            self._selection_controller.region_backend_name,
            tuple(self._settings.track_order),
            tuple(self._settings.hidden_tracks),
            id(self._state.time_map),
        )

    def timeline_marker_frames(self, track_id: str) -> tuple[int, ...]:
        """Return provider landmarks over the source, independently of the viewport."""
        if self._state.frame_count <= 0:
            return ()
        provider_id = (
            "builtin.temporal_objects"
            if track_id.startswith("builtin.temporal_objects:") else track_id
        )
        presentation = self._track_presentation
        if presentation is not None and not presentation.includes_provider(provider_id):
            return ()
        context = TimelineTrackContext(
            frame_count=self._state.frame_count,
            frame_rate=self._state.frame_rate,
            current_frame=self._state.current_frame,
            current_timestamp_ms=self._state.current_timestamp_ms,
            visible_start_frame=0,
            visible_end_frame=self._state.frame_count - 1,
            zoom_level=1.0,
            viewport_width=max(320, self.width()),
        )
        slices = self._plugin_host.build_slices(
            context, provider_filter=lambda candidate: candidate == provider_id,
        )
        records = {record.record_id: record for record in self.timeline_metrics_history.records()}
        frames: set[int] = set()
        for track in slices:
            if track.descriptor.track_id != track_id:
                continue
            if presentation is not None:
                track = presentation.project_slice(track)
                if track is None:
                    continue
            for item in track.items:
                record_ids = item.metadata.get("record_ids", ())
                if record_ids:
                    frames.update(records[key].frame_index for key in record_ids if key in records)
                else:
                    frames.add(item.anchor_frame if item.anchor_frame is not None else item.start_frame)
        return tuple(sorted(frame for frame in frames if 0 <= frame < self._state.frame_count))

    def _state_change_names(
        self,
        previous_state: TimelineRuntimeState,
        new_state: TimelineRuntimeState,
    ) -> set[str]:
        state_fields = getattr(TimelineRuntimeState, "__dataclass_fields__", {})
        return {
            field_name
            for field_name in state_fields
            if getattr(previous_state, field_name) != getattr(new_state, field_name)
        }

    def _navigation_clips(self, slices) -> tuple[TimelineTrackItem, ...]:
        track = next((row for row in slices if row.descriptor.track_id == "builtin.media_clips"), None)
        if track is None or not self._state.frame_count:
            return ()
        if track.items:
            return track.items
        # A live recording is one placement, without an editable imported-media lane.
        manager = capture_frame_manager(self.timeline_frame_source, self.timeline_metrics_source)
        placements = getattr(manager, "iter_placement_clips", None)
        if placements is None or manager.has_external_source():
            return ()
        recording = next(placements(), None)
        if recording is None:
            return ()
        start = max(recording["start_frame"], self._state.visible_start_frame)
        end = min(recording["end_frame"], self._state.visible_end_frame)
        return (TimelineTrackItem(start, end, clip_color(0)),) if start <= end else ()

    def _build_track_slices(self) -> tuple[list[object], tuple[TimelineTrackItem, ...], bool]:
        cache_key = self._track_slice_cache_key()
        cached = self._track_slice_cache.get(cache_key)
        if cached is not None:
            self._track_slice_cache.move_to_end(cache_key)
            logger.debug(
                "timeline_track_cache.hit frame=%s visible=%s-%s entries=%s",
                self._state.current_frame,
                self._state.visible_start_frame,
                self._state.visible_end_frame,
                len(self._track_slice_cache),
            )
            tracks, clips = cached
            return list(tracks), clips, True

        context = TimelineTrackContext(
            frame_count=self._state.frame_count,
            frame_rate=self._state.frame_rate,
            current_frame=self._state.current_frame,
            current_timestamp_ms=self._state.current_timestamp_ms,
            visible_start_frame=self._state.visible_start_frame,
            visible_end_frame=self._state.visible_end_frame,
            zoom_level=self._state.zoom_level,
            viewport_width=max(
                320,
                self.track_layer.width(),
                self.timeline_canvas.width(),
                self.width(),
            ),
        )
        presentation = self._track_presentation
        slices = (
            self._plugin_host.build_slices(context, provider_filter=presentation.includes_provider)
            if presentation is not None else self._plugin_host.build_slices(context)
        )
        if presentation is not None:
            slices = [
                projected
                for track_slice in slices
                if (projected := presentation.project_slice(track_slice)) is not None
            ]
        slices = self.presentation_controller.project_tracks(slices)
        if not self._media_clip_lane_visible:
            slices = [track for track in slices
                      if track.descriptor.track_id != "builtin.media_clips"]
        clips = self._navigation_clips(slices)
        track_slices = [
            track_slice
            for track_slice in slices
            if track_slice.items
            and getattr(getattr(track_slice, "descriptor", None), "track_id", "")
            != "builtin.filmstrip"
        ]
        self._track_slice_cache[cache_key] = list(track_slices), clips
        while len(self._track_slice_cache) > _TRACK_SLICE_CACHE_LIMIT:
            self._track_slice_cache.popitem(last=False)
        logger.debug(
            "timeline_track_cache.store frame=%s visible=%s-%s tracks=%s entries=%s",
            self._state.current_frame,
            self._state.visible_start_frame,
            self._state.visible_end_frame,
            ",".join(
                str(getattr(track_slice.descriptor, "track_id", ""))
                for track_slice in track_slices
            ),
            len(self._track_slice_cache),
        )
        return track_slices, clips, False

    def _update_track_empty_state(self, track_slices: list[object]) -> None:
        has_frames = self._state.frame_count > 0
        has_cv_track_items = any(
            bool(getattr(track_slice, "items", ()))
            and getattr(getattr(track_slice, "descriptor", None), "track_id", "")
            != "builtin.filmstrip"
            for track_slice in track_slices
        )
        self.track_layer.setVisible(self._hover_expanded and has_cv_track_items)
        self.track_empty_state_label.hide()
        if not has_frames:
            self.track_empty_state_label.setText(
                self.tr("Пока нет захваченных кадров.")
            )
        else:
            self.track_empty_state_label.setText(
                self._track_presentation.empty_state_text()
                if self._track_presentation is not None else
                self.tr("CV-треки появятся здесь после получения результатов анализа.")
            )
        self._track_empty_state_hint = (
            "" if has_cv_track_items else self.track_empty_state_label.text()
        )
        self._sync_navigation_tooltip()

    def _dispatch_plugin_event(self, name: str, **payload) -> None:
        self._plugin_host.dispatch_event(
            TimelinePluginEvent(
                name=name,
                payload=payload,
            )
        )

    def _emit_state_diff_events(
        self,
        previous_state: TimelineRuntimeState,
        new_state: TimelineRuntimeState,
    ) -> None:
        if (
            previous_state.current_frame != new_state.current_frame
            or previous_state.current_timestamp_ms != new_state.current_timestamp_ms
        ):
            self._dispatch_plugin_event(
                "cursor_changed",
                frame_index=new_state.current_frame,
                timestamp_ms=new_state.current_timestamp_ms,
            )

        if (
            previous_state.visible_start_frame != new_state.visible_start_frame
            or previous_state.visible_end_frame != new_state.visible_end_frame
            or previous_state.zoom_level != new_state.zoom_level
        ):
            self._dispatch_plugin_event(
                "viewport_changed",
                start_frame=new_state.visible_start_frame,
                end_frame=new_state.visible_end_frame,
                zoom_level=new_state.zoom_level,
            )

        if (
            previous_state.playback_state != new_state.playback_state
            or previous_state.playback_speed != new_state.playback_speed
            or previous_state.loop_enabled != new_state.loop_enabled
        ):
            self._dispatch_plugin_event(
                "playback_state_changed",
                playback_state=new_state.playback_state,
                playback_speed=new_state.playback_speed,
                loop_enabled=new_state.loop_enabled,
            )

        if previous_state.ready != new_state.ready:
            self._dispatch_plugin_event(
                "ready_state_changed",
                ready=new_state.ready,
            )

        if previous_state.source_type != new_state.source_type:
            self._dispatch_plugin_event(
                "source_type_changed",
                source_type=new_state.source_type,
            )

    def _set_state(self, new_state: TimelineRuntimeState) -> None:
        previous_state = self._state
        anchor = self._viewport_anchor()
        self._state = new_state
        if (previous_state.frame_count > 0 and new_state.frame_count > 0
                and previous_state.frame_count != new_state.frame_count):
            # merge_runtime_state only clamps; appended frames keep a zoomed
            # view in place and a fitted view keeps showing the whole content.
            self._restore_viewport(*anchor)
        changed_fields = self._state_change_names(previous_state, self._state)
        visible_changed = False
        if changed_fields <= _CURSOR_ONLY_STATE_FIELDS:
            visible_changed = self._ensure_current_frame_visible()
            if visible_changed:
                changed_fields |= {"visible_start_frame", "visible_end_frame"}
        elif {"frame_count", "current_frame"} <= changed_fields:
            # Recording appends frames and moves the playhead in one snapshot.
            # The kept viewport follows it only once it leaves the view.
            self._ensure_current_frame_visible()
        self._sync_metrics_history_state()
        self._plugin_host.update_runtime_state(self._state)
        if not changed_fields:
            logger.debug("timeline_state.noop")
            return
        if changed_fields <= (
            _CURSOR_ONLY_STATE_FIELDS | {"visible_start_frame", "visible_end_frame"}
        ):
            if visible_changed:
                self._invalidate_track_slice_cache("backend_cursor_visible_range")
                self._schedule_deferred_refresh("backend_cursor_visible_range")
            self._refresh_current_frame_ui()
        else:
            if changed_fields & _TRACK_CACHE_STATE_FIELDS:
                self._invalidate_track_slice_cache(
                    "backend_state:"
                    + ",".join(sorted(changed_fields & _TRACK_CACHE_STATE_FIELDS))
                )
            self._refresh_ui()
        self._emit_state_diff_events(previous_state, self._state)

    @Slot(object)
    def _on_metrics_payload_ready(self, payload: object) -> None:
        payload_frame = payload_frame_index(payload)
        fallback_frame_index = (
            payload_frame if payload_frame is not None else self._state.current_frame
        )
        result_scope = payload_scope(payload)
        manager = capture_frame_manager(
            self.timeline_frame_source,
            self.timeline_metrics_source,
        )
        frame_index, scope, source_projected = resolve_result_scope(
            manager,
            result_scope,
            fallback_frame_index,
        )
        if manager is not None and not has_exact_scope(result_scope):
            logger.info("Discarded CV timeline result without exact Capture provenance")
            return
        if not scopes_match(
            result_scope,
            scope,
            source_projected=source_projected,
        ):
            logger.info("Discarded CV timeline result with stale source/timeline scope")
            return
        recorded = self.timeline_metrics_history.record_payload(
            payload,
            frame_index=frame_index,
            timestamp_ms=(
                payload.get("timestamp_ms")
                if isinstance(payload, Mapping) and payload.get("timestamp_ms") is not None
                else self._state.current_timestamp_ms
            ),
            timeline_id=str((scope or {}).get("timeline_id") or ""),
            timeline_revision=(scope or {}).get("timeline_revision"),
            clip_id=str((scope or {}).get("clip_id") or ""),
            source_frame_ref=(scope or {}).get("source_frame_ref"),
        )
        if recorded:
            self._invalidate_track_slice_cache("metrics_payload")
            self._refresh_ui()

    def _on_transport_speed_changed(self, speed: float) -> None:
        self.set_playback_speed(speed)

    def _on_transport_loop_toggled(self, enabled: bool) -> None:
        self.set_loop_enabled(enabled)

    def insertion_cursor(self) -> dict:
        """Where a new frame would go and what the user named last.

        ``gap`` is the insertion index in the whole timeline (0 … frame count);
        ``frame`` is the current frame. With accent ``"gap"`` the user chose
        the boundary itself, with ``"frame"`` the frame left of it.
        """
        return {"gap": self._cursor_gap, "accent": self._cursor_accent,
                "frame": self._state.current_frame, "frame_count": self._state.frame_count}

    def set_insertion_cursor(self, gap: int, *, accent: str = "gap") -> None:
        """Place the cursor without seeking; the current frame stays shown."""
        self._cursor_gap = int(gap)
        self._cursor_accent = "gap" if accent == "gap" else "frame"
        self._cursor_gap_frame = self._state.current_frame
        self._sync_insertion_cursor()

    def _sync_insertion_cursor(self) -> None:
        """Keep the cursor next to the current frame unless a boundary was chosen.

        A chosen boundary holds while the frame shown for it stays current;
        any other change of the current frame names that frame again and
        puts the cursor at its right edge.
        """
        count, frame = self._state.frame_count, self._state.current_frame
        valid_gap = 0 <= self._cursor_gap <= count and self._cursor_gap in {frame, frame + 1}
        if not (self._cursor_accent == "gap" and self._cursor_gap_frame == frame and valid_gap):
            self._cursor_accent = "frame"
            self._cursor_gap = min(count, frame + 1) if count else 0
            self._cursor_gap_frame = frame
        cursor = (self._cursor_gap, self._cursor_accent)
        if cursor == self.timeline_canvas.insertion_cursor():
            return
        self.timeline_canvas.set_insertion_cursor(*cursor)
        self.insertion_cursor_changed.emit(*cursor)

    def _on_canvas_insertion_cursor_requested(self, gap: int, frame_index: int) -> None:
        """A boundary was chosen on the ruler: show the frame left of it."""
        if not self._navigation_allowed(frame_index):
            return
        self._cursor_gap, self._cursor_accent, self._cursor_gap_frame = int(gap), "gap", int(frame_index)
        if frame_index != self._state.current_frame:
            self._request_frame(frame_index)
        self._sync_insertion_cursor()

    def _navigation_allowed(self, frame_index: int) -> bool:
        return not (
            self._cleanup_started
            or self._state.frame_count <= 0
            or not self._state.can_scrub
            or not self.frame_projection.contains(frame_index)
            or self._recording_state in {"starting", "recording"}
        )

    def activate_frame(self, frame_index: int) -> None:
        """An explicit choice of a frame, including a label drawn away from its cell."""
        self._on_canvas_go_to_frame_requested(frame_index, activate=True)

    def _on_canvas_go_to_frame_requested(self, frame_index: int, *, activate: bool = False) -> None:
        """A frame was chosen: it gets the accent even when it is already current."""
        if not self._navigation_allowed(frame_index):
            return
        self._cursor_accent = "frame"
        self._request_frame(frame_index, activate=activate)
        self._sync_insertion_cursor()

    def _request_frame(self, frame_index: int, *, activate: bool = False) -> None:
        trials = getattr(self, "frame_trials", None)
        if (getattr(self, "cv_frame_trials_available", False)
                and trials is not None and trials.intercept_navigation(frame_index)):
            self.set_current_frame(frame_index)
            return
        if activate:
            self.frame_activated.emit(frame_index)
        self.set_current_frame(frame_index)
        self.go_to_frame_requested.emit(frame_index)
        self.timeline_changed.emit(frame_index)

    def _on_frame_number_requested(self, frame_index: int) -> None:
        projection = self.frame_projection
        if (
            projection.is_filtered
            and 0 <= frame_index < self._state.frame_count
            and not projection.contains(frame_index)
        ):
            self.frame_badge.reject_frame_request(
                self.tr(
                    "Кадр {frame} скрыт текущим фильтром кадров. "
                    "Включите «Все кадры», чтобы перейти к нему."
                ).format(frame=frame_index + 1)
            )
            return
        self._on_canvas_go_to_frame_requested(frame_index)

    def select_timeline_track(self, track_id: str) -> bool:
        """Select a lane for marker navigation; presentation state only.

        A lane that is not displayed yet (for example a per-object row outside
        the visible range) is remembered and selected when it appears. Another
        explicit choice replaces the request.
        """
        track_id = str(track_id or "")
        self._pending_track_selection = ""
        if not track_id:
            return False
        self.track_layer.set_selected_track(track_id)
        if self.track_layer.selected_track_id == track_id:
            return True
        self._pending_track_selection = track_id
        return False

    def _on_track_chosen_by_pointer(self, _track_id: str) -> None:
        # A direct choice is newer than a request waiting for its lane.
        self._pending_track_selection = ""

    def _apply_pending_track_selection(self) -> None:
        track_id = self._pending_track_selection
        if not track_id:
            return
        self.track_layer.set_selected_track(track_id)
        if self.track_layer.selected_track_id == track_id:
            self._pending_track_selection = ""

    def _on_canvas_visible_range_changed(
        self, start_frame: int, end_frame: int
    ) -> None:
        self.navigation.set_viewport(start_frame, end_frame, deferred=True)

    def _on_canvas_hovered_frame_changed(self, frame_index: int) -> None:
        self._state.hovered_frame = frame_index
        self.hovered_frame_changed.emit(frame_index)
        if self._live_hover_preview and not self._cleanup_started:
            self._on_canvas_go_to_frame_requested(frame_index)

    def _on_track_item_clicked(self, track_id: str, payload: object) -> None:
        normalized_payload = dict(payload or {}) if isinstance(payload, Mapping) else {}
        self.track_item_clicked.emit(track_id, normalized_payload)
        self.integration_event_emitted.emit(
            "track_item_clicked",
            {
                "track_id": str(track_id or ""),
                "payload": normalized_payload,
            },
        )

    def _on_track_item_context_menu_requested(
        self,
        track_id: str,
        payload: object,
        global_position: object,
    ) -> None:
        normalized_payload = dict(payload or {}) if isinstance(payload, Mapping) else {}
        if show_track_item_menu(self, normalized_payload, global_position):
            return
        if (
            str(track_id or "") != "builtin.media_clips"
            or str(normalized_payload.get("kind") or "") != "media_clip"
        ):
            return
        clip_id = str(normalized_payload.get("clip_id") or "").strip()
        if not clip_id:
            self.error_occurred.emit(
                self.tr("Нельзя удалить клип: идентификатор не найден")
            )
            return

        manager = capture_frame_manager(self.timeline_frame_source, self.timeline_metrics_source)
        clips_getter = getattr(manager, "get_timeline_media_clips", None)
        if callable(clips_getter):
            clip = next((item for item in clips_getter() if item.get("clip_id") == clip_id), None)
            if clip is None:
                self.warning_emitted.emit(self.tr("Таймлайн изменился. Выберите отметку повторно."))
                return
            normalized_payload.update(clip)
        start_frame = self._safe_payload_int(
            normalized_payload.get("start_frame"), default=-1,
        )
        if not 0 <= start_frame < self._state.frame_count:
            return
        scope = timeline_menu_scope(self, start_frame)
        menu = QMenu(self)
        go_action = menu.addAction(self.tr("Перейти к началу клипа"))
        go_action.setObjectName("goToTimelineClipStartAction")
        clip_frames = self._safe_payload_int(normalized_payload.get("frame_count"), default=1)
        add_message_action(menu, self, self.frame_selection.references(
            start_frame, start_frame + max(1, clip_frames) - 1))
        describe_action = menu.addAction(self.tr("Название и описание клипа…"))
        describe_action.setObjectName("describeMediaClipAction")
        remove_action = menu.addAction(self.tr("Удалить клип с таймлайна"))
        remove_action.setObjectName("removeMediaClipAction")
        attach_actions, layout_actions = {}, {}
        if self._safe_payload_int(normalized_payload.get("frame_count"), default=0) == 1:
            attach_menu = menu.addMenu(self.tr("Добавить в сборный кадр изображение из файла"))
            attach_menu.setObjectName("attachImageToFrameMenu")
            attach_actions[attach_menu.addAction(self.tr("В свободное место…"))] = "pack"
            attach_actions[attach_menu.addAction(self.tr("Справа…"))] = "right"
            attach_actions[attach_menu.addAction(self.tr("Снизу…"))] = "bottom"
            for action, side in attach_actions.items():
                action.setObjectName(f"attachImageToFrame_{side}")
                action.setToolTip(self.tr(
                    "Изображение станет вырезкой сборного кадра; пиксели и разметка кадра останутся на месте, новый кадр не появится."))
            layout_actions[menu.addAction(self.tr("Переупаковать сборный кадр"))] = "repack"
            layout_actions[menu.addAction(self.tr("Обрезать пустые поля сборного кадра"))] = "trim"
            for action, operation in layout_actions.items():
                action.setObjectName(f"frameLayout_{operation}")
                action.setToolTip(self.tr(
                    "Вырезки сборного кадра переставляются вместе со своей разметкой; "
                    "исходное изображение кадра остаётся на месте."))
        menu.addSeparator()
        clear_media_action = menu.addAction(
            self.tr("Очистить таймлайн от видео и изображений")
        )
        clear_media_action.setObjectName("clearTimelineMediaAction")

        try:
            selected_action = menu.exec(self._menu_global_position(global_position))
        finally:
            menu.deleteLater()
        if selected_action is None or self._cleanup_started:
            return
        if timeline_menu_scope(self, start_frame) != scope:
            self.warning_emitted.emit(self.tr("Таймлайн изменился. Выберите отметку повторно."))
            return
        if selected_action is go_action:
            self._on_canvas_go_to_frame_requested(start_frame)
            return
        if selected_action is describe_action:
            self.timeline_clip_describe_requested.emit(normalized_payload)
            return
        if selected_action is remove_action:
            self.request_timeline_clip_removal(normalized_payload)
            return
        if selected_action in attach_actions:
            self.timeline_frame_image_attach_requested.emit(start_frame, attach_actions[selected_action])
            return
        if selected_action in layout_actions:
            self.timeline_frame_layout_edit_requested.emit(start_frame, layout_actions[selected_action])
            return
        if selected_action is clear_media_action:
            self.request_timeline_media_clear()

    def _on_frames_picked(self, first: int, last: int, modifiers: object) -> None:
        self.frame_selection.pick(first, last, modifiers)

    def _on_frame_context_menu_requested(self, frame_index: int, global_position: object) -> None:
        menu = QMenu(self)
        add_message_action(menu, self, [{"start_frame": frame_index, "end_frame": frame_index}])
        try:
            if not menu.isEmpty():
                menu.exec(self._menu_global_position(global_position))
        finally:
            menu.deleteLater()

    def _on_interval_selection_context_menu_requested(
        self,
        payload: object,
        global_position: object,
    ) -> None:
        normalized_payload = dict(payload or {}) if isinstance(payload, Mapping) else {}
        selection_id = str(normalized_payload.get("selection_id") or "").strip()
        if not selection_id:
            self.error_occurred.emit(
                self.tr("Нельзя удалить выделение: идентификатор не найден")
            )
            return
        snapshot = self.get_interval_selection_snapshot()
        selection = next((item for item in snapshot.selections if item.selection_id == selection_id), None)
        if selection is None or selection.interval is None:
            return
        if selection.is_draft or bool(normalized_payload.get("is_draft", False)):
            self.warning_emitted.emit(self.tr("Сначала завершите выделение фрагмента"))
            return
        if snapshot.active is None or snapshot.active.selection_id != selection_id:
            self.set_active_interval_selection(selection_id)
        snapshot = self.get_interval_selection_snapshot()
        start_frame = selection.interval.normalized_start_frame
        normalized_payload.update(
            is_active=True, start_frame=start_frame,
            end_frame=selection.interval.normalized_end_frame,
        )
        scope = timeline_menu_scope(self, start_frame)

        menu, actions = self._build_interval_selection_context_menu(selection_id)
        go_start_action = actions["go_start"]
        focus_action = actions["focus"]
        export_manifest_action = actions["export_manifest"]
        export_otio_action = actions["export_otio"]
        details_action = actions["details"]
        undo_action = actions["undo"]
        redo_action = actions["redo"]
        duplicate_action = actions["duplicate"]
        split_action = actions["split"]
        merge_action = actions["merge"]
        split_train_action = actions["split_train"]
        split_val_action = actions["split_val"]
        split_test_action = actions["split_test"]
        split_clear_action = actions["split_clear"]
        clear_selection_action = actions["clear_selection"]
        delete_frames_action = actions["delete_frames"]

        try:
            selected_action = menu.exec(self._menu_global_position(global_position))
        finally:
            menu.deleteLater()
        if selected_action is None or self._cleanup_started:
            return
        if (timeline_menu_scope(self, start_frame) != scope
                or self.get_interval_selection_snapshot() != snapshot):
            self.warning_emitted.emit(self.tr("Таймлайн изменился. Выберите отметку повторно."))
            return
        trial_key = next((key[6:] for key, action in actions.items()
                          if key.startswith("trial:") and action is selected_action), None)
        if trial_key is not None:
            self.frame_trials.invoke(trial_key)
            return
        if selected_action is actions["annotate_frames"]:
            self.request_dataset_annotation()
            return
        if selected_action is go_start_action:
            self._on_canvas_go_to_frame_requested(start_frame)
            return
        if selected_action is focus_action:
            self.focus_active_interval_selection()
            return
        if selected_action is export_manifest_action:
            self.export_interval_selection_manifest()
            return
        if selected_action is export_otio_action:
            self.export_interval_selection_otio_like()
            return
        if selected_action is details_action:
            self.set_selection_details_expanded(not self._selection_details_expanded)
            return
        if selected_action is undo_action:
            self.undo_interval_selection_change()
            return
        if selected_action is redo_action:
            self.redo_interval_selection_change()
            return
        if selected_action is duplicate_action:
            self.duplicate_interval_selection(selection_id)
            return
        if selected_action is split_action:
            self.split_interval_selection_at_current_frame(selection_id)
            return
        if selected_action is merge_action:
            self.merge_interval_selection_with_neighbors(selection_id)
            return
        if selected_action is split_train_action:
            self.apply_interval_selection_dataset_split(selection_id, "train")
            return
        if selected_action is split_val_action:
            self.apply_interval_selection_dataset_split(selection_id, "val")
            return
        if selected_action is split_test_action:
            self.apply_interval_selection_dataset_split(selection_id, "test")
            return
        if selected_action is split_clear_action:
            self.apply_interval_selection_dataset_split(selection_id, "unspecified")
            return
        if selected_action is clear_selection_action:
            self.clear_interval_selection()
            return
        if selected_action is delete_frames_action:
            self.request_selected_timeline_delete(normalized_payload)

    def _build_interval_selection_context_menu(
        self,
        selection_id: str,
    ) -> tuple[QMenu, dict[str, QAction]]:
        del selection_id
        menu = QMenu(self)
        actions: dict[str, QAction] = {}

        actions["go_start"] = menu.addAction(self.tr("Перейти к началу выделения"))
        actions["go_start"].setObjectName("goToTimelineSelectionStartAction")
        actions["focus"] = menu.addAction(self.tr("Фокус на выделении"))
        actions["annotate_frames"] = menu.addAction(
            self.tr("Разметить выбранные кадры агентом…")
        )
        actions["annotate_frames"].setObjectName("timelineAnnotateSelectedFrames")
        actions["annotate_frames"].setVisible(self._dataset_annotation_available)
        actions["annotate_frames"].setEnabled(self._can_annotate_selected_frames())
        actions["annotate_frames"].setToolTip(
            self.tr("Все выделенные интервалы и отдельные кадры будут переданы в задание ассистента датасета.")
        )
        add_message_action(menu, self, [
            {"start_frame": first, "end_frame": last} for first, last in self.frame_selection.spans()])
        trials = getattr(self, "frame_trials", None)
        if getattr(self, "cv_frame_trials_available", False) and trials is not None:
            from screen_selector.cv.frame_trials.menu import add_actions
            menu.addSeparator()
            for action, key in add_actions(menu, trials).items():
                actions["trial:" + key] = action
        menu.addSeparator()

        export_menu = menu.addMenu(self.tr("Экспорт выделения"))
        actions["export_manifest"] = export_menu.addAction(self.tr("Экспорт manifest"))
        actions["export_otio"] = export_menu.addAction(self.tr("Экспорт OTIO-like"))

        details_text = (
            self.tr("Скрыть детали выделения")
            if self._selection_details_expanded
            else self.tr("Показать детали выделения")
        )
        actions["details"] = menu.addAction(details_text)
        menu.addSeparator()

        actions["undo"] = menu.addAction(self.tr("Отменить изменение выделения"))
        actions["redo"] = menu.addAction(self.tr("Повторить изменение выделения"))
        actions["duplicate"] = menu.addAction(self.tr("Дублировать интервал"))
        actions["split"] = menu.addAction(self.tr("Разделить по текущему кадру"))
        actions["merge"] = menu.addAction(self.tr("Объединить с соседними"))
        split_menu = menu.addMenu(self.tr("Dataset split"))
        actions["split_train"] = split_menu.addAction(self.tr("Train"))
        actions["split_val"] = split_menu.addAction(self.tr("Val"))
        actions["split_test"] = split_menu.addAction(self.tr("Test"))
        actions["split_clear"] = split_menu.addAction(self.tr("Сбросить split"))
        actions["clear_selection"] = menu.addAction(self.tr("Очистить всё выделение"))
        menu.addSeparator()

        actions["delete_frames"] = menu.addAction(
            self.tr("Удалить выделенное с таймлайна")
        )
        actions["delete_frames"].setObjectName("deleteSelectedTimelineRangeAction")

        actions["undo"].setEnabled(self._selection_coordinator.can_undo)
        actions["redo"].setEnabled(self._selection_coordinator.can_redo)
        return menu, actions

    def set_dataset_annotation_available(self, available: bool) -> None:
        self._dataset_annotation_available = bool(available)
        self._refresh_ui()

    def _can_annotate_selected_frames(self) -> bool:
        snapshot = self.get_interval_selection_snapshot()
        return bool(
            self._dataset_annotation_available
            and self._state.frame_count > 0
            and self._recording_state == "stopped"
            and not (snapshot.active and snapshot.active.is_draft)
            and any(row.interval is not None and not row.is_draft for row in snapshot.selections)
        )

    @Slot()
    def request_dataset_annotation(self) -> None:
        if self._can_annotate_selected_frames():
            self.annotate_selected_frames_requested.emit()

    @Slot(object)
    def request_timeline_clip_removal(self, payload: object) -> None:
        normalized_payload = dict(payload or {}) if isinstance(payload, Mapping) else {}
        clip_id = str(normalized_payload.get("clip_id") or "").strip()
        if not clip_id:
            self.error_occurred.emit(
                self.tr("Нельзя удалить клип: идентификатор не найден")
            )
            return
        self.timeline_clip_remove_requested.emit(normalized_payload)
        self.integration_event_emitted.emit(
            "timeline_clip_remove_requested",
            normalized_payload,
        )
        label = str(normalized_payload.get("label") or clip_id)
        self.set_status_message(
            self.tr("Удаление клипа с таймлайна: {label}").format(label=label)
        )

    @Slot()
    def request_timeline_media_clear(self) -> None:
        self.timeline_media_clear_requested.emit()
        self.integration_event_emitted.emit(
            "timeline_media_clear_requested",
            {},
        )
        self.set_status_message(self.tr("Очистка таймлайна от видео и изображений"))

    @Slot(object)
    def request_selected_timeline_delete(self, payload: object | None = None) -> None:
        normalized_payload = dict(payload or {}) if isinstance(payload, Mapping) else {}
        self.delete_selected_frames_requested.emit()
        self.integration_event_emitted.emit(
            "delete_selected_timeline_ranges_requested",
            normalized_payload,
        )
        self.set_status_message(self.tr("Удаление выделенного фрагмента"))

    def count_frame_bound_data_in_ranges(self, ranges: object) -> dict[str, int]:
        counter = getattr(
            self.timeline_metrics_history,
            "count_records_in_frame_ranges",
            None,
        )
        metrics_records = counter(ranges) if callable(counter) else 0
        capture_counter = getattr(
            self._frame_bound_series_source,
            "count_frame_bound_series_captures_in_ranges",
            None,
        )
        captures = capture_counter(ranges) if callable(capture_counter) else 0
        return {
            "cv_metrics_records": int(metrics_records or 0),
            "frame_bound_series_captures": int(captures or 0),
        }

    def set_timeline_history_service(self, service: object | None) -> None:
        previous = getattr(self, "timeline_history_service", None)
        if previous is service:
            return
        if previous is not None:
            try:
                previous.state_changed.disconnect(self._refresh_ui)
            except (RuntimeError, TypeError):
                pass
        self.timeline_history_service = service
        if service is not None:
            service.state_changed.connect(self._refresh_ui)
        self._refresh_ui()

    def set_timeline_edit_replaying(self, replaying: bool) -> None:
        self._timeline_edit_replaying = bool(replaying)

    def _timeline_series_state_owner(self):
        source = self._frame_bound_series_source
        if source is not None and not all(callable(getattr(source, name, None)) for name in (
            "capture_project_state", "restore_project_state", "remap_reordered_frames",
        )):
            raise TypeError("Timeline series owner requires paired capture/restore and remap methods")
        return source

    def capture_timeline_edit_state(self) -> dict:
        source = self._timeline_series_state_owner()
        return {
            "metrics": self.timeline_metrics_history.capture_edit_state(),
            "selection": self.get_interval_selection_snapshot(),
            "series": source.capture_project_state() if source is not None else None,
        }

    def restore_timeline_edit_state(self, state: dict) -> None:
        source = self._timeline_series_state_owner()
        if state["series"] is not None and source is None:
            raise RuntimeError("Timeline series owner is missing during history restore")
        self.timeline_metrics_history.restore_edit_state(state["metrics"])
        if source is not None and state["series"] is not None:
            source.restore_project_state(state["series"])
        self._selection_coordinator.apply_interval_selection_snapshot(state["selection"])
        self._invalidate_track_slice_cache("timeline_history_restore")
        self._refresh_ui()

    def remap_timeline_reordered_frames(self, segments: object) -> None:
        source = self._timeline_series_state_owner()
        self.timeline_metrics_history.remap_reordered_frames(segments)
        if source is not None:
            source.remap_reordered_frames(segments)
        self._selection_coordinator.clear_interval_selection()
        self._invalidate_track_slice_cache("timeline_reordered_frames")
        self._refresh_ui()

    def remap_frame_bound_data_after_delete(
        self,
        ranges: object,
        *,
        bound_data_policy: str = "delete",
    ) -> None:
        self.timeline_metrics_history.remap_deleted_frame_ranges(
            ranges,
            bound_data_policy=bound_data_policy,
        )
        remapper = getattr(
            self._frame_bound_series_source,
            "remap_frame_bound_series_captures_after_delete",
            None,
        )
        if callable(remapper):
            remapper(ranges)
            self.refresh_frame_bound_series_markers()

    @Slot(object)
    def request_timeline_clip_reorder(self, payload: object) -> None:
        normalized_payload = dict(payload or {}) if isinstance(payload, Mapping) else {}
        clip_id = str(normalized_payload.get("clip_id") or "").strip()
        target_index = self._safe_payload_int(
            normalized_payload.get("target_index"),
            default=-1,
        )
        if not clip_id or target_index < 0:
            self.error_occurred.emit(
                self.tr("Нельзя переместить клип: цель перетаскивания не найдена")
            )
            return
        normalized_payload["target_index"] = target_index
        self.timeline_clip_reorder_requested.emit(normalized_payload)
        self.integration_event_emitted.emit(
            "timeline_clip_reorder_requested",
            normalized_payload,
        )
        label = str(normalized_payload.get("label") or clip_id)
        self.set_status_message(
            self.tr("Перемещение клипа на таймлайне: {label}").format(label=label)
        )

    def _safe_payload_int(self, value: object, *, default: int = 0) -> int:
        try:
            normalized = int(value)
        except (TypeError, ValueError):
            return int(default)
        if normalized < 0 and int(default) < 0:
            return normalized
        return max(0, normalized)

    def _menu_global_position(self, position: object) -> QPoint:
        if isinstance(position, QPoint):
            return position
        to_point = getattr(position, "toPoint", None)
        if callable(to_point):
            return to_point()
        return self.mapToGlobal(self.rect().center())

    def _on_canvas_hovered_timestamp_changed(self, timestamp_ms: int) -> None:
        self._state.hovered_timestamp_ms = timestamp_ms
        self.hovered_timestamp_changed.emit(timestamp_ms)

    def _on_interval_selection_started(self, anchor_frame: int, additive: bool) -> None:
        self._selection_coordinator.handle_interval_selection_started(
            anchor_frame,
            additive,
        )

    def _on_interval_selection_preview_changed(
        self,
        anchor_frame: int,
        current_frame: int,
        additive: bool,
    ) -> None:
        self._selection_coordinator.handle_interval_selection_preview_changed(
            anchor_frame,
            current_frame,
            additive,
        )

    def _on_interval_selection_finished(
        self,
        anchor_frame: int,
        current_frame: int,
        additive: bool,
    ) -> None:
        self._selection_coordinator.handle_interval_selection_finished(
            anchor_frame,
            current_frame,
            additive,
        )

    def _on_interval_selection_cleared(self) -> None:
        self._selection_coordinator.handle_interval_selection_cleared()

    def _on_active_interval_region_preview_changed(
        self,
        start_frame: int,
        end_frame: int,
    ) -> None:
        self._selection_coordinator.handle_active_interval_region_preview_changed(
            start_frame,
            end_frame,
        )

    def _on_active_interval_region_finished(
        self,
        start_frame: int,
        end_frame: int,
    ) -> None:
        self._selection_coordinator.handle_active_interval_region_finished(
            start_frame,
            end_frame,
        )

    def _sync_viewport_to_current_frame(self) -> None:
        (
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        ) = self.navigation.centered_range(self._state.current_frame)

    @Slot(int)
    def set_frame_count(self, frame_count: int) -> None:
        previous_count = self._state.frame_count
        if previous_count == max(0, int(frame_count)):
            return
        anchor = self._viewport_anchor()
        previous_viewport = (
            self._state.visible_start_frame, self._state.visible_end_frame,
            self._state.zoom_level,
        )
        self._state = merge_runtime_state(
            self._state, TimelineBackendSnapshot(frame_count=max(0, int(frame_count))),
        )
        if self._state.frame_count < previous_count:
            self._invalidate_frame_thumbnail_cache()
        if self._state.frame_count != previous_count:
            self._invalidate_track_slice_cache("frame_count")
        if self._state.frame_count <= 0:
            self._state.current_frame = 0
            self._state.visible_start_frame = 0
            self._state.visible_end_frame = 0
        else:
            self._state.current_frame = min(
                self._state.current_frame,
                self._state.frame_count - 1,
            )
            # Appended or removed frames must not move a zoomed viewport.
            self._restore_viewport(*anchor)
        if self._state.zoom_level != previous_viewport[2]:
            self.zoom_level_changed.emit(self._state.zoom_level)
        if previous_viewport[:2] != (
            self._state.visible_start_frame, self._state.visible_end_frame,
        ):
            self.viewport_changed.emit(
                self._state.visible_start_frame, self._state.visible_end_frame,
            )
        self._state.can_play = self._state.frame_count > 0
        self._state.can_scrub = self._state.frame_count > 0
        self._sync_metrics_history_state()
        self.frame_count_changed.emit(self._state.frame_count)
        self._refresh_ui()

    @Slot(int)
    def set_current_frame(self, frame_index: int) -> None:
        switch_started = time.perf_counter()
        if self._state.frame_count <= 0:
            normalized_frame = 0
        else:
            normalized_frame = max(
                0,
                min(int(frame_index), self._state.frame_count - 1),
            )
        next_state = merge_runtime_state(
            self._state, TimelineBackendSnapshot(current_frame=normalized_frame),
        )
        normalized_timestamp_ms = next_state.current_timestamp_ms
        if (
            self._state.current_frame == normalized_frame
            and self._state.current_timestamp_ms == normalized_timestamp_ms
        ):
            logger.debug(
                "timeline_current_frame.noop requested=%s normalized=%s "
                "timestamp_ms=%s elapsed_ms=%.1f",
                frame_index,
                normalized_frame,
                normalized_timestamp_ms,
                _elapsed_ms(switch_started),
            )
            return
        previous_frame = self._state.current_frame
        self._state = next_state
        visible_changed = self._ensure_current_frame_visible()
        self._sync_metrics_history_state()
        emit_started = time.perf_counter()
        self.current_frame_changed.emit(self._state.current_frame)
        self.current_timestamp_changed.emit(self._state.current_timestamp_ms)
        emit_ms = _elapsed_ms(emit_started)
        plugin_started = time.perf_counter()
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "cursor_changed",
            frame_index=self._state.current_frame,
            timestamp_ms=self._state.current_timestamp_ms,
        )
        plugin_ms = _elapsed_ms(plugin_started)
        refresh_started = time.perf_counter()
        if visible_changed:
            self._invalidate_track_slice_cache("current_frame_visible_range")
            self._schedule_deferred_refresh("current_frame_visible_range")
        self._refresh_current_frame_ui()
        refresh_ms = _elapsed_ms(refresh_started)
        total_ms = _elapsed_ms(switch_started)
        log_method = (
            logger.warning if total_ms >= _TIMELINE_REFRESH_SLOW_MS else logger.debug
        )
        log_method(
            "timeline_current_frame.done requested=%s previous=%s normalized=%s "
            "timestamp_ms=%s signal_emit_ms=%.1f plugin_event_ms=%.1f "
            "current_ui_ms=%.1f visible_changed=%s total_ms=%.1f",
            frame_index,
            previous_frame,
            normalized_frame,
            normalized_timestamp_ms,
            emit_ms,
            plugin_ms,
            refresh_ms,
            visible_changed,
            total_ms,
        )

    @Slot(int)
    def set_current_timestamp(self, timestamp_ms: int) -> None:
        self._state.current_timestamp_ms = max(0, int(timestamp_ms))
        self.current_timestamp_changed.emit(self._state.current_timestamp_ms)
        self._refresh_ui()

    @Slot(str)
    def set_playback_state(self, state: str) -> None:
        self._state.playback_state = str(state or "stopped")
        self.playback_state_changed.emit(self._state.playback_state)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "playback_state_changed",
            playback_state=self._state.playback_state,
            playback_speed=self._state.playback_speed,
            loop_enabled=self._state.loop_enabled,
        )
        self._refresh_ui()

    @Slot(float)
    def set_playback_speed(self, speed: float) -> None:
        self._state.playback_speed = max(0.25, float(speed))
        self.playback_speed_changed.emit(self._state.playback_speed)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "playback_state_changed",
            playback_state=self._state.playback_state,
            playback_speed=self._state.playback_speed,
            loop_enabled=self._state.loop_enabled,
        )
        self._refresh_ui()

    @Slot(bool)
    def set_loop_enabled(self, enabled: bool) -> None:
        self._state.loop_enabled = bool(enabled)
        self.loop_state_changed.emit(self._state.loop_enabled)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "playback_state_changed",
            playback_state=self._state.playback_state,
            playback_speed=self._state.playback_speed,
            loop_enabled=self._state.loop_enabled,
        )
        self._refresh_ui()

    @Slot(str)
    def set_source_type(self, source_type: str) -> None:
        normalized = str(source_type or "screen")
        if normalized != self._state.source_type:
            self.timeline_metrics_history.clear()
            self._pending_external_frames.clear()
            self._failed_external_frames.clear()
            self._invalidate_frame_thumbnail_cache()
            self._invalidate_track_slice_cache("source_type")
        self._state.source_type = normalized
        self.source_type_changed.emit(self._state.source_type)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "source_type_changed",
            source_type=self._state.source_type,
        )
        self._refresh_ui()

    @Slot(float)
    def set_zoom_level(self, zoom_level: float) -> None:
        self.navigation.zoom_at_current_frame(zoom_level)

    @Slot(int, int)
    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self.navigation.set_viewport(start_frame, end_frame)

    @Slot(bool)
    def set_ready(self, ready: bool) -> None:
        previous_ready = self._state.ready
        self._state.ready = bool(ready)
        self.ready_state_changed.emit(self._state.ready)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "ready_state_changed",
            ready=self._state.ready,
        )
        if previous_ready != self._state.ready:
            self._invalidate_track_slice_cache("ready")
        self._refresh_ui()

    @Slot(str)
    def set_status_message(self, message: str) -> None:
        self._state.status_message = str(message or "")
        self.status_message_changed.emit(self._state.status_message)
        self._refresh_ui()

    @Slot(float)
    def set_frame_rate(self, frame_rate: float) -> None:
        previous_frame_rate = self._state.frame_rate
        self._state = merge_runtime_state(
            self._state, TimelineBackendSnapshot(frame_rate=max(0.0, float(frame_rate))),
        )
        self.frame_rate_changed.emit(self._state.frame_rate)
        self._plugin_host.update_runtime_state(self._state)
        if previous_frame_rate != self._state.frame_rate:
            self._invalidate_track_slice_cache("frame_rate")
        self._refresh_ui()

    def timeline_widget(self) -> QWidget:
        return self

    def controls_widget(self) -> QWidget:
        return self.transport_bar

    def set_controls_variant(self, variant: str) -> None:
        self.transport_bar.set_controls_variant(variant)
        self._retranslate_timeline_range_scrollbar()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "navigation"):
            self.retranslate_ui()

    def retranslate_ui(self) -> None:
        # Transient messages arrive already rendered from several adapters and
        # cannot be translated safely after the active translator changes.
        # Clear only this widget's transient projection: language changes must
        # not publish a synthetic domain-status event to external subscribers.
        if self._state.status_message:
            self._state.status_message = ""
        for widget in (
            self.header_bar.presentation_toolbar,
            self.transport_bar,
            self.frame_badge,
            self.selection_toolbar,
            self.selection_summary,
            self.selection_list_editor,
            self.playback_scope_picker,
            self.zoom_controls,
            self.status_bar,
        ):
            translator = getattr(widget, "retranslate_ui", None)
            if callable(translator):
                translator()
        self._retranslate_timeline_range_scrollbar()
        self._invalidate_track_slice_cache("language")
        self._refresh_ui()

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        self.set_frame_count(total_frames)
        self.set_current_frame(current_frame)

    def update_timeline_position(self, frame_index: int) -> None:
        self.set_current_frame(frame_index)

    def set_timeline_frame_context(self, text: str) -> None:
        self._action_frame_context_label = str(text or "").strip()
        self._refresh_ui()

    def set_recording_state(self, state: str) -> None:
        self._recording_state = str(state or "stopped")
        self.transport_bar.set_recording_state(self._recording_state)
        self.frame_badge.set_navigation_enabled(
            self._state.can_scrub and self._recording_state not in {"starting", "recording"}
        )
        self.frame_selection.refresh()
        self.selection_toolbar.set_annotation_enabled(
            available=self._dataset_annotation_available,
            enabled=self._can_annotate_selected_frames(),
        )

    @Slot(object)
    def apply_backend_snapshot(self, snapshot: object) -> None:
        self.backend_sync_started.emit()
        normalized = coerce_backend_snapshot(snapshot)
        if (
            (normalized.frame_count is not None
             and normalized.frame_count < self._state.frame_count)
            or (normalized.source_type is not None
                and normalized.source_type != self._state.source_type)
            or (normalized.has_external_source is not None
                and normalized.has_external_source != self._state.has_external_source)
        ):
            self._invalidate_frame_thumbnail_cache()
        self._set_state(merge_runtime_state(self._state, normalized))
        self.backend_sync_finished.emit()

    def _invalidate_frame_thumbnail_cache(self, frame_index: int | None = None) -> None:
        if frame_index is not None:
            normalized_frame = max(0, int(frame_index))
            removed_final = 0
            removed_sources = 0
            removed_queue = 0
            for cache_key in list(self._frame_thumbnail_cache.keys()):
                if len(cache_key) >= 2 and int(cache_key[1]) == normalized_frame:
                    self._frame_thumbnail_cache.pop(cache_key, None)
                    removed_final += 1
            for cache_key in list(self._frame_thumbnail_source_cache.keys()):
                if len(cache_key) >= 2 and int(cache_key[1]) == normalized_frame:
                    self._frame_thumbnail_source_cache.pop(cache_key, None)
                    removed_sources += 1
            for cache_key in list(self._thumbnail_request_queue.keys()):
                if self._thumbnail_queue_frame(cache_key) == normalized_frame:
                    self._thumbnail_request_queue.pop(cache_key, None)
                    removed_queue += 1
            logger.debug(
                "timeline_thumbnail.invalidate_frame frame=%s final=%s sources=%s queue=%s",
                normalized_frame,
                removed_final,
                removed_sources,
                removed_queue,
            )
            return
        self._frame_thumbnail_revision += 1
        final_entries = len(self._frame_thumbnail_cache)
        source_entries = len(self._frame_thumbnail_source_cache)
        queued_entries = len(self._thumbnail_request_queue)
        self._frame_thumbnail_cache.clear()
        self._frame_thumbnail_source_cache.clear()
        self._thumbnail_request_queue.clear()
        self._pending_external_frames.clear()
        self._failed_external_frames.clear()
        if self._thumbnail_pump_timer.isActive():
            self._thumbnail_pump_timer.stop()
        logger.debug(
            "timeline_thumbnail.invalidate_all revision=%s final=%s sources=%s queue=%s",
            self._frame_thumbnail_revision,
            final_entries,
            source_entries,
            queued_entries,
        )

    def _thumbnail_cache_key(
        self,
        frame_index: int,
        thumbnail_width: int,
        thumbnail_height: int,
    ) -> tuple[int, int, int, int]:
        return (
            self._frame_thumbnail_revision,
            max(0, int(frame_index)),
            max(1, int(thumbnail_width)),
            max(1, int(thumbnail_height)),
        )

    def _thumbnail_queue_key(
        self,
        frame_index: int,
        thumbnail_width: int,
        thumbnail_height: int,
    ) -> tuple[int, int, int, int, int]:
        self._sync_thumbnail_visible_generation("queue_key")
        return (
            self._frame_thumbnail_revision,
            self._thumbnail_visible_generation,
            max(0, int(frame_index)),
            max(1, int(thumbnail_width)),
            max(1, int(thumbnail_height)),
        )

    def _thumbnail_queue_frame(self, queue_key: tuple[int, ...]) -> int:
        if len(queue_key) >= 5:
            return int(queue_key[2])
        if len(queue_key) >= 2:
            return int(queue_key[1])
        return -1

    def _thumbnail_cache_key_from_queue(
        self,
        queue_key: tuple[int, ...],
    ) -> tuple[int, int, int, int]:
        if len(queue_key) >= 5:
            return (
                int(queue_key[0]),
                int(queue_key[2]),
                int(queue_key[3]),
                int(queue_key[4]),
            )
        return (
            int(queue_key[0]),
            int(queue_key[1]),
            int(queue_key[2]),
            int(queue_key[3]),
        )

    def _remove_thumbnail_queue_entries_for_cache(
        self,
        cache_key: tuple[int, int, int, int],
    ) -> int:
        removed = 0
        for queue_key in list(self._thumbnail_request_queue.keys()):
            if self._thumbnail_cache_key_from_queue(queue_key) == cache_key:
                self._thumbnail_request_queue.pop(queue_key, None)
                removed += 1
        return removed

    def _thumbnail_source_cache_key(self, frame_index: int) -> tuple[int, int]:
        return (
            self._frame_thumbnail_revision,
            max(0, int(frame_index)),
        )

    def _scale_timeline_thumbnail_image(
        self,
        image: QImage,
        thumbnail_width: int,
        thumbnail_height: int,
    ) -> QImage:
        return image.scaled(
            max(1, int(thumbnail_width)),
            max(1, int(thumbnail_height)),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )

    def _normalize_timeline_thumbnail_source_image(
        self,
        image: QImage | None,
    ) -> QImage | None:
        if image is None or image.isNull():
            return None
        max_width = 192
        max_height = 108
        if image.width() > max_width or image.height() > max_height:
            return image.scaled(
                max_width,
                max_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        return image.copy()

    def _store_timeline_thumbnail_source(
        self,
        frame_index: int,
        image: QImage | None,
    ) -> None:
        cache_key = self._thumbnail_source_cache_key(frame_index)
        self._frame_thumbnail_source_cache[cache_key] = image
        while (
            len(self._frame_thumbnail_source_cache)
            > _TIMELINE_THUMBNAIL_SOURCE_CACHE_LIMIT
        ):
            self._frame_thumbnail_source_cache.popitem(last=False)

    def _thumbnail_from_source_cache(
        self,
        frame_index: int,
        thumbnail_width: int,
        thumbnail_height: int,
    ) -> tuple[bool, QImage | None]:
        source_key = self._thumbnail_source_cache_key(frame_index)
        if source_key not in self._frame_thumbnail_source_cache:
            return False, None
        cached_source = self._frame_thumbnail_source_cache.pop(source_key)
        self._frame_thumbnail_source_cache[source_key] = cached_source
        if cached_source is None or cached_source.isNull():
            return True, None
        return True, self._scale_timeline_thumbnail_image(
            cached_source,
            thumbnail_width,
            thumbnail_height,
        )

    def _nearest_cached_thumbnail_for_frame(
        self,
        frame_index: int,
        thumbnail_width: int,
        thumbnail_height: int,
        *,
        log_hit: bool = True,
    ) -> QImage | None:
        normalized_frame = max(0, int(frame_index))
        target_area = max(1, int(thumbnail_width)) * max(1, int(thumbnail_height))
        candidates: list[tuple[int, tuple[int, int, int, int], QImage]] = []
        for cache_key, image in self._frame_thumbnail_cache.items():
            if (
                cache_key[0] != self._frame_thumbnail_revision
                or cache_key[1] != normalized_frame
                or image is None
                or image.isNull()
            ):
                continue
            area_delta = abs((cache_key[2] * cache_key[3]) - target_area)
            candidates.append((area_delta, cache_key, image))
        if not candidates:
            return None
        _area_delta, cache_key, image = min(candidates, key=lambda item: item[0])
        self._frame_thumbnail_cache.move_to_end(cache_key)
        if log_hit:
            logger.debug(
                "timeline_thumbnail.nearest_cache frame=%s requested=%sx%s cached=%sx%s",
                normalized_frame,
                max(1, int(thumbnail_width)),
                max(1, int(thumbnail_height)),
                cache_key[2],
                cache_key[3],
            )
        return image

    def peek_timeline_thumbnail(
        self,
        frame_index: int,
        thumbnail_width: int = 96,
        thumbnail_height: int = 32,
    ) -> QImage | None:
        normalized_frame = max(0, int(frame_index))
        normalized_width = max(1, int(thumbnail_width))
        normalized_height = max(1, int(thumbnail_height))
        cache_key = self._thumbnail_cache_key(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        if cache_key in self._frame_thumbnail_cache:
            cached = self._frame_thumbnail_cache.pop(cache_key)
            self._frame_thumbnail_cache[cache_key] = cached
            return cached
        source_hit, source_thumbnail = self._thumbnail_from_source_cache(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        if source_hit:
            self._store_timeline_thumbnail(cache_key, source_thumbnail)
            return source_thumbnail
        return self._nearest_cached_thumbnail_for_frame(
            normalized_frame,
            normalized_width,
            normalized_height,
            log_hit=False,
        )

    def get_timeline_thumbnail(
        self,
        frame_index: int,
        thumbnail_width: int = 96,
        thumbnail_height: int = 32,
        *,
        allow_sync: bool = True,
    ) -> QImage | None:
        thumbnail_started = time.perf_counter()
        normalized_frame = max(0, int(frame_index))
        normalized_width = max(1, int(thumbnail_width))
        normalized_height = max(1, int(thumbnail_height))
        cache_key = self._thumbnail_cache_key(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        if cache_key in self._frame_thumbnail_cache:
            cached = self._frame_thumbnail_cache.pop(cache_key)
            self._frame_thumbnail_cache[cache_key] = cached
            return cached
        source_hit, source_thumbnail = self._thumbnail_from_source_cache(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        if source_hit:
            self._store_timeline_thumbnail(cache_key, source_thumbnail)
            self._record_thumbnail_metric("source_cache_hit")
            if source_thumbnail is None or source_thumbnail.isNull():
                self._record_thumbnail_metric("source_cache_null")
            return source_thumbnail
        if not allow_sync:
            self._enqueue_timeline_thumbnail(
                normalized_frame,
                normalized_width,
                normalized_height,
                front=normalized_frame == self._state.current_frame,
            )
            nearest = self._nearest_cached_thumbnail_for_frame(
                normalized_frame,
                normalized_width,
                normalized_height,
            )
            self._record_thumbnail_metric("deferred")
            if nearest is not None and not nearest.isNull():
                self._record_thumbnail_metric("deferred_nearest")
            return nearest
        return self._build_timeline_thumbnail_sync(
            normalized_frame,
            normalized_width,
            normalized_height,
            cache_key,
            thumbnail_started,
        )

    def _build_timeline_thumbnail_sync(
        self,
        normalized_frame: int,
        normalized_width: int,
        normalized_height: int,
        cache_key: tuple[int, int, int, int],
        thumbnail_started: float,
    ) -> QImage | None:
        video_external_source = self._is_video_frame(normalized_frame)
        pixmap_started = time.perf_counter()
        pixmap = self._timeline_frame_pixmap(normalized_frame, allow_sync=True)
        pixmap_ms = _elapsed_ms(pixmap_started)
        if pixmap is None or getattr(pixmap, "isNull", lambda: True)():
            if video_external_source:
                logger.debug(
                    "timeline_thumbnail.video_pending frame=%s size=%sx%s "
                    "pixmap_ms=%.1f total_ms=%.1f",
                    normalized_frame,
                    normalized_width,
                    normalized_height,
                    pixmap_ms,
                    _elapsed_ms(thumbnail_started),
                )
                return None
            self._store_timeline_thumbnail(cache_key, None)
            logger.debug(
                "timeline_thumbnail.missing frame=%s size=%sx%s pixmap_ms=%.1f "
                "total_ms=%.1f cache_entries=%s",
                normalized_frame,
                normalized_width,
                normalized_height,
                pixmap_ms,
                _elapsed_ms(thumbnail_started),
                len(self._frame_thumbnail_cache),
            )
            return None
        image_started = time.perf_counter()
        to_image = getattr(pixmap, "toImage", None)
        if callable(to_image):
            image = to_image()
        elif isinstance(pixmap, QImage):
            image = pixmap
        else:
            image = None
        image_ms = _elapsed_ms(image_started)
        if image is None or image.isNull():
            if video_external_source:
                logger.debug(
                    "timeline_thumbnail.video_null_image frame=%s size=%sx%s "
                    "pixmap_ms=%.1f image_ms=%.1f total_ms=%.1f",
                    normalized_frame,
                    normalized_width,
                    normalized_height,
                    pixmap_ms,
                    image_ms,
                    _elapsed_ms(thumbnail_started),
                )
                return None
            self._store_timeline_thumbnail(cache_key, None)
            logger.debug(
                "timeline_thumbnail.null_image frame=%s size=%sx%s pixmap_ms=%.1f "
                "image_ms=%.1f total_ms=%.1f cache_entries=%s",
                normalized_frame,
                normalized_width,
                normalized_height,
                pixmap_ms,
                image_ms,
                _elapsed_ms(thumbnail_started),
                len(self._frame_thumbnail_cache),
            )
            return None
        source_started = time.perf_counter()
        region = self._thumbnail_region(normalized_frame)
        source_image = self._normalize_timeline_thumbnail_source_image(
            self._crop_to_region(image, region))
        markup = self._thumbnail_markup(normalized_frame)
        if markup and source_image is not None:
            source_image = paint_thumbnail_markup(source_image, markup, image.size(), region)
        self._store_timeline_thumbnail_source(normalized_frame, source_image)
        source_ms = _elapsed_ms(source_started)
        if source_image is None or source_image.isNull():
            if not video_external_source:
                self._store_timeline_thumbnail(cache_key, None)
            logger.debug(
                "timeline_thumbnail.null_source frame=%s size=%sx%s pixmap_ms=%.1f "
                "image_ms=%.1f source_ms=%.1f total_ms=%.1f cache_entries=%s",
                normalized_frame,
                normalized_width,
                normalized_height,
                pixmap_ms,
                image_ms,
                source_ms,
                _elapsed_ms(thumbnail_started),
                len(self._frame_thumbnail_cache),
            )
            return None
        scale_started = time.perf_counter()
        thumbnail = self._scale_timeline_thumbnail_image(
            source_image,
            normalized_width,
            normalized_height,
        )
        scale_ms = _elapsed_ms(scale_started)
        self._store_timeline_thumbnail(cache_key, thumbnail)
        total_ms = _elapsed_ms(thumbnail_started)
        log_method = (
            logger.warning if total_ms >= _TIMELINE_REFRESH_SLOW_MS else logger.debug
        )
        log_method(
            "timeline_thumbnail.built frame=%s source_frame=%sx%s source_image=%sx%s "
            "size=%sx%s video_external=%s pixmap_ms=%.1f image_ms=%.1f "
            "source_ms=%.1f scale_ms=%.1f "
            "total_ms=%.1f cache_entries=%s",
            normalized_frame,
            pixmap.width(),
            pixmap.height(),
            source_image.width(),
            source_image.height(),
            normalized_width,
            normalized_height,
            video_external_source,
            pixmap_ms,
            image_ms,
            source_ms,
            scale_ms,
            total_ms,
            len(self._frame_thumbnail_cache),
        )
        return thumbnail

    def has_timeline_thumbnail_source(self) -> bool:
        return any(
            callable(getattr(self.timeline_frame_source, method_name, None))
            for method_name in (
                "get_frame",
                "get_cached_external_frame_image",
                "get_cached_external_frame",
                "request_timeline_thumbnail_frame",
                "request_external_frame",
            )
        )

    def _cached_external_frame_image(self, frame_index: int) -> QImage | None:
        image_getter = getattr(
            self.timeline_frame_source,
            "get_cached_external_frame_image",
            None,
        )
        if not callable(image_getter):
            return None
        image = image_getter(max(0, int(frame_index)))
        if image is None or getattr(image, "isNull", lambda: True)():
            return None
        return image

    def has_timeline_filmstrip_enabled(self) -> bool:
        return bool(self._filmstrip_enabled and self._hover_expanded)

    def get_frame_annotation_summary(self, frame_index: int) -> str:
        """Return a short annotation label for a filmstrip frame.

        The host registers an annotation source via
        :meth:`set_frame_annotation_source`. When no source is available or the
        frame has no markup the return value signals that to the filmstrip track.
        """
        source = getattr(self, "_frame_annotation_source", None)
        if source is None:
            return ""
        getter = getattr(source, "frame_annotation_summary", None)
        if not callable(getter):
            return ""
        try:
            return str(getter(int(frame_index)) or "")
        except Exception:
            return ""

    def frame_has_annotations(self, frame_index: int) -> bool:
        """Whether the registered source reports markup on a frame.

        Presentation uses this state for emphasis; it never parses the
        translated summary text.
        """
        getter = getattr(self._frame_annotation_source, "frame_has_annotations", None)
        if not callable(getter):
            return bool(self.get_frame_annotation_summary(frame_index))
        try:
            return bool(getter(int(frame_index)))
        except Exception:
            return False

    def set_frame_annotation_source(self, source: object | None) -> None:
        """Register a provider that can describe markup on a given frame."""
        self._frame_annotation_source = source
        self._invalidate_track_slice_cache("annotation_source")
        self.timeline_canvas.updateGeometry()
        self.timeline_canvas.update()
        self._refresh_ui()

    def has_frame_annotation_source(self) -> bool:
        """Whether an annotation source is currently registered."""
        return self._frame_annotation_source is not None

    def set_thumbnail_region_source(self, source: object | None) -> None:
        """Register a provider of the part of a frame its previews show.

        ``source.thumbnail_region(frame_index)`` returns ``(x, y, width,
        height)`` in pixels of the frame image, or ``None`` for the whole
        frame. The owner of the rule (Selector: the markup of the frame) calls
        :meth:`invalidate_thumbnail_regions` when an answer may have changed.
        """
        self._thumbnail_region_source = source
        self._hover_preview.source.region_provider = (
            self._thumbnail_region if source is not None else None)
        self.invalidate_thumbnail_regions()

    def invalidate_thumbnail_regions(self, frames=None) -> None:
        """Rebuild previews after the region of some frames (or of all) changed."""
        self._invalidate_thumbnail_frames(frames, "thumbnail_regions")

    def set_thumbnail_markup_source(self, source: object | None) -> None:
        """Register a provider of the markup snapshot drawn on previews.

        ``source.thumbnail_markup(frame_index)`` returns boxes
        ``(kind, left, top, right, bottom)`` in pixels of the frame image
        (kind: ``element``, ``feature`` or ``point``), or ``None``. The answer
        must come from a snapshot the owner keeps, never from live editing:
        it is read whenever a preview is decoded. The owner calls
        :meth:`invalidate_thumbnail_markup` for the frames whose snapshot it
        replaced. The timeline paints the boxes into its cached previews.
        """
        if source is self._thumbnail_markup_source:
            return
        self._thumbnail_markup_source = source
        if self._settings.thumbnail_markup:
            self.invalidate_thumbnail_markup()
        self.presentation_controller.refresh()

    def has_thumbnail_markup_source(self) -> bool:
        return self._thumbnail_markup_source is not None

    def thumbnail_markup_enabled(self) -> bool:
        return bool(self._settings.thumbnail_markup)

    def invalidate_thumbnail_markup(self, frames=None) -> None:
        """Rebuild previews of frames (or of all) whose markup snapshot changed."""
        if self._settings.thumbnail_markup and self._thumbnail_markup_source is not None:
            self._invalidate_thumbnail_frames(frames, "thumbnail_markup")

    @Slot(bool)
    def set_thumbnail_markup_enabled(self, enabled: bool) -> None:
        normalized = bool(enabled)
        if normalized == bool(self._settings.thumbnail_markup):
            return
        self._settings.thumbnail_markup = normalized
        if self._thumbnail_markup_source is not None:
            self._invalidate_thumbnail_frames(None, "thumbnail_markup")
        self.presentation_controller.refresh()

    def _thumbnail_markup(self, frame_index: int):
        """The snapshot boxes of a frame, or None when previews show no markup."""
        if not self._settings.thumbnail_markup:
            return None
        getter = getattr(self._thumbnail_markup_source, "thumbnail_markup", None)
        if not callable(getter):
            return None
        try:
            boxes = normalize_thumbnail_markup(getter(int(frame_index)))
        except Exception:
            logger.exception("Timeline thumbnail markup provider failed")
            return None
        return boxes or None

    def _invalidate_thumbnail_frames(self, frames, reason: str) -> None:
        if frames is None:
            self._invalidate_frame_thumbnail_cache()
        else:
            for frame in frames:
                self._invalidate_frame_thumbnail_cache(int(frame))
        self._hover_preview.source.invalidate()
        self._repaint_timeline_surfaces()
        # Dropped previews are rebuilt for the visible frames right away.
        self.schedule_timeline_thumbnail_prepare(reason, delay_ms=0)

    def set_markup_crop_control(self, *, visible: bool, checked: bool, image_choices: int = 0) -> None:
        self.header_bar.presentation_toolbar.set_markup_crop(
            visible=visible, checked=checked, image_choices=image_choices)

    def _thumbnail_region(self, frame_index: int) -> QRect | None:
        getter = getattr(self._thumbnail_region_source, "thumbnail_region", None)
        if not callable(getter):
            return None
        try:
            region = getter(int(frame_index))
        except Exception:
            logger.exception("Timeline thumbnail region provider failed")
            return None
        if region is None:
            return None
        x, y, width, height = (int(value) for value in region)
        return QRect(x, y, width, height) if width > 0 and height > 0 else None

    @staticmethod
    def _crop_to_region(image: QImage, region: QRect | None) -> QImage:
        """The part of the full-resolution frame a preview is built from."""
        if region is None:
            return image
        region = region.intersected(image.rect())
        if region.isEmpty() or region == image.rect():
            return image
        return image.copy(region)

    def _enqueue_current_frame_thumbnail(self) -> None:
        if (
            not self.has_timeline_filmstrip_enabled()
            or not self.has_timeline_thumbnail_source()
        ):
            return
        if not self.frame_projection.contains(self._state.current_frame):
            return
        rect = self.timeline_canvas._timeline_rect()
        width_getter = getattr(self.timeline_canvas, "_thumbnail_width", None)
        height_getter = getattr(self.timeline_canvas, "_thumbnail_height", None)
        thumbnail_width = int(width_getter(rect)) if callable(width_getter) else 96
        thumbnail_height = int(height_getter(rect)) if callable(height_getter) else 32
        self._enqueue_timeline_thumbnail(
            self._state.current_frame,
            thumbnail_width,
            thumbnail_height,
            front=True,
        )

    def _enqueue_timeline_thumbnail(
        self,
        frame_index: int,
        thumbnail_width: int,
        thumbnail_height: int,
        *,
        front: bool = False,
    ) -> bool:
        if self._cleanup_started:
            return False
        if (
            not self.has_timeline_filmstrip_enabled()
            or not self.has_timeline_thumbnail_source()
        ):
            return False
        if self._state.frame_count <= 0:
            return False
        normalized_frame = max(
            0,
            min(int(frame_index), self._state.frame_count - 1),
        )
        normalized_width = max(1, int(thumbnail_width))
        normalized_height = max(1, int(thumbnail_height))
        cache_key = self._thumbnail_cache_key(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        queue_key = self._thumbnail_queue_key(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        if cache_key in self._frame_thumbnail_cache:
            self._record_thumbnail_metric("enqueue_cache_hit")
            return False
        source_hit, source_thumbnail = self._thumbnail_from_source_cache(
            normalized_frame,
            normalized_width,
            normalized_height,
        )
        if source_hit:
            self._store_timeline_thumbnail(cache_key, source_thumbnail)
            self._record_thumbnail_metric("enqueue_source_hit")
            return False
        already_queued = queue_key in self._thumbnail_request_queue
        if already_queued:
            if front:
                self._thumbnail_request_queue.move_to_end(queue_key, last=False)
            if not self._thumbnail_pump_timer.isActive():
                self._thumbnail_pump_timer.start(
                    0 if front else _TIMELINE_THUMBNAIL_PUMP_MS
                )
            self._record_thumbnail_metric("enqueue_already_queued")
            return False
        if self._is_video_frame(normalized_frame):
            return self._enqueue_video_timeline_thumbnail(
                normalized_frame,
                normalized_width,
                normalized_height,
                cache_key,
                queue_key,
                front=front,
            )
        if not self._is_video_external_source():
            # Beside a video a waiting picture must not hold back the requests to the decoder.
            self._pending_external_frames.add(normalized_frame)
        self._thumbnail_request_queue[queue_key] = None
        if front:
            self._thumbnail_request_queue.move_to_end(queue_key, last=False)
        dropped = 0
        while len(self._thumbnail_request_queue) > _TIMELINE_THUMBNAIL_QUEUE_LIMIT:
            self._thumbnail_request_queue.popitem(last=True)
            dropped += 1
        if not self._thumbnail_pump_timer.isActive():
            self._thumbnail_pump_timer.start(
                0 if front else _TIMELINE_THUMBNAIL_PUMP_MS
            )
        self._record_thumbnail_metric("enqueue")
        if dropped:
            self._record_thumbnail_metric("enqueue_dropped", dropped)
        return not already_queued

    def _enqueue_video_timeline_thumbnail(
        self,
        normalized_frame: int,
        normalized_width: int,
        normalized_height: int,
        cache_key: tuple[int, int, int, int],
        queue_key: tuple[int, int, int, int, int],
        *,
        front: bool,
    ) -> bool:
        cached_image = self._cached_external_frame_image(normalized_frame)
        if cached_image is not None:
            self._thumbnail_request_queue[queue_key] = None
            if front:
                self._thumbnail_request_queue.move_to_end(queue_key, last=False)
            if not self._thumbnail_pump_timer.isActive():
                self._thumbnail_pump_timer.start(
                    0 if front else _TIMELINE_THUMBNAIL_PUMP_MS
                )
            self._record_thumbnail_metric("video_enqueue_image_cached")
            return True
        cached_getter = getattr(
            self.timeline_frame_source,
            "get_cached_external_frame",
            None,
        )
        cached = cached_getter(normalized_frame) if callable(cached_getter) else None
        if cached is not None and not getattr(cached, "isNull", lambda: True)():
            self._thumbnail_request_queue[queue_key] = None
            if front:
                self._thumbnail_request_queue.move_to_end(queue_key, last=False)
            if not self._thumbnail_pump_timer.isActive():
                self._thumbnail_pump_timer.start(
                    0 if front else _TIMELINE_THUMBNAIL_PUMP_MS
                )
            self._record_thumbnail_metric("video_enqueue_cached")
            return True

        state = str(self.get_external_frame_state(normalized_frame).get("state") or "")
        if state in {"queued", "decoding", "failed"}:
            if state in {"queued", "decoding"}:
                self._pending_external_frames.add(normalized_frame)
                self._record_thumbnail_metric("video_enqueue_loading")
            else:
                self._record_thumbnail_metric("video_enqueue_failed")
            return False
        if normalized_frame == self._state.current_frame:
            self._record_thumbnail_metric("video_selected_request_suppressed")
            return False
        if not front:
            if self._video_thumbnail_request_budget <= 0:
                self._record_thumbnail_metric("video_budget_suppressed")
                return False
            self._video_thumbnail_request_budget -= 1
        self._timeline_frame_pixmap(normalized_frame, allow_sync=False)
        self._record_thumbnail_metric("video_request")
        return False

    def _pump_thumbnail_queue(self) -> None:
        if self._cleanup_started or not self.has_timeline_filmstrip_enabled():
            return
        pump_started = time.perf_counter()
        processed = 0
        missing = 0
        skipped = 0
        stale = 0
        while (
            self._thumbnail_request_queue
            and _elapsed_ms(pump_started) < _TIMELINE_THUMBNAIL_BUDGET_MS
        ):
            queue_key, _value = self._thumbnail_request_queue.popitem(last=False)
            if len(queue_key) >= 5:
                (
                    revision,
                    visible_generation,
                    frame_index,
                    thumbnail_width,
                    thumbnail_height,
                ) = queue_key
            else:
                revision, frame_index, thumbnail_width, thumbnail_height = queue_key
                visible_generation = self._thumbnail_visible_generation
            cache_key = self._thumbnail_cache_key_from_queue(queue_key)
            if revision != self._frame_thumbnail_revision:
                stale += 1
                continue
            if int(visible_generation) != self._thumbnail_visible_generation:
                stale += 1
                continue
            if cache_key in self._frame_thumbnail_cache:
                skipped += 1
                continue
            manager = capture_frame_manager(self.timeline_frame_source, self.timeline_metrics_source)
            preview_getter = getattr(manager, "get_captured_preview_source", None)
            if callable(preview_getter) and not manager.has_external_source():
                if self._stored_thumbnail_loader.busy:
                    self._thumbnail_request_queue[queue_key] = None
                    self._thumbnail_request_queue.move_to_end(queue_key, last=False)
                    break
                try:
                    source = preview_getter(frame_index)
                except (IndexError, OSError) as exc:
                    logger.warning("Stored timeline preview unavailable: %s", exc)
                    self._store_timeline_thumbnail(cache_key, None)
                    continue
                if source is not None:
                    region = self._thumbnail_region(frame_index)
                    markup = self._thumbnail_markup(frame_index)
                    if markup:
                        self._stored_thumbnail_loader.submit(
                            cache_key, source, region=region, markup=markup)
                    elif region is None:
                        self._stored_thumbnail_loader.submit(cache_key, source)
                    else:
                        self._stored_thumbnail_loader.submit(cache_key, source, region=region)
                # Pending writes notify storage_frame_ready, which schedules a retry.
                continue
            thumbnail = self.get_timeline_thumbnail(
                frame_index,
                thumbnail_width=thumbnail_width,
                thumbnail_height=thumbnail_height,
                allow_sync=True,
            )
            if thumbnail is not None and not thumbnail.isNull():
                processed += 1
            else:
                missing += 1

        if processed or missing:
            self._repaint_timeline_surfaces()
        if (self._thumbnail_request_queue and not self._cleanup_started
                and not self._stored_thumbnail_loader.busy):
            self._thumbnail_pump_timer.start(_TIMELINE_THUMBNAIL_PUMP_MS)
        total_ms = _elapsed_ms(pump_started)
        self._record_thumbnail_metric("pump")
        self._record_thumbnail_metric("pump_processed", processed)
        self._record_thumbnail_metric("pump_missing", missing)
        self._record_thumbnail_metric("pump_skipped", skipped)
        self._record_thumbnail_metric("pump_stale", stale)
        self._record_thumbnail_metric("pump_ms", 0, elapsed_ms=total_ms)
        if total_ms >= _TIMELINE_REFRESH_SLOW_MS:
            logger.warning(
                "timeline_thumbnail.pump.slow processed=%s missing=%s skipped=%s "
                "stale=%s remaining=%s total_ms=%.1f budget_ms=%.1f "
                "visible_generation=%s",
                processed,
                missing,
                skipped,
                stale,
                len(self._thumbnail_request_queue),
                total_ms,
                _TIMELINE_THUMBNAIL_BUDGET_MS,
                self._thumbnail_visible_generation,
            )

    @Slot(object, object, object)
    def _on_stored_thumbnail_ready(self, key, image, error):
        if self._cleanup_started:
            return
        revision, frame_index, width, height = key
        if revision == self._frame_thumbnail_revision:
            if error is not None:
                logger.warning("Stored timeline preview failed: %s", error)
                self._store_timeline_thumbnail(key, None)
            else:
                self._store_timeline_thumbnail_source(frame_index, image)
                self._store_timeline_thumbnail(
                    key, self._scale_timeline_thumbnail_image(image, width, height),
                )
            self._repaint_timeline_surfaces()
        if self._thumbnail_request_queue and self.has_timeline_filmstrip_enabled():
            self._thumbnail_pump_timer.start(0)

    def _timeline_frame_pixmap(self, frame_index: int, *, allow_sync: bool = True):
        pixmap_started = time.perf_counter()
        normalized_frame = max(0, int(frame_index))
        if self._is_video_frame(normalized_frame):
            cached_image = self._cached_external_frame_image(normalized_frame)
            if cached_image is not None:
                self._record_thumbnail_metric("frame_image_video_cache_hit")
                return cached_image
            cached_getter = getattr(
                self.timeline_frame_source,
                "get_cached_external_frame",
                None,
            )
            cached = (
                cached_getter(normalized_frame) if callable(cached_getter) else None
            )
            if cached is not None and not getattr(cached, "isNull", lambda: True)():
                self._record_thumbnail_metric("frame_pixmap_video_cache_hit")
                return cached
            state = str(
                self.get_external_frame_state(normalized_frame).get("state") or ""
            )
            if state in {"queued", "decoding", "failed"}:
                self._record_thumbnail_metric(f"frame_pixmap_video_state_{state}")
                return None
            requester = getattr(
                self.timeline_frame_source,
                "request_timeline_thumbnail_frame",
                None,
            )
            if not callable(requester):
                requester = getattr(
                    self.timeline_frame_source, "request_external_frame", None
                )
            if callable(requester):
                request_started = time.perf_counter()
                if requester(normalized_frame):
                    # A frame the decoder already holds is ready before the request returns.
                    if self.get_external_frame_state(normalized_frame).get("state") != "ready":
                        self._mark_external_frame_loading(normalized_frame)
                    self._record_thumbnail_metric(
                        "frame_pixmap_video_requested",
                        elapsed_ms=_elapsed_ms(request_started),
                    )
                else:
                    self._record_thumbnail_metric(
                        "frame_pixmap_video_request_rejected",
                        elapsed_ms=_elapsed_ms(request_started),
                    )
            return None
        cached_image = self._cached_external_frame_image(normalized_frame)
        if cached_image is not None:
            self._record_thumbnail_metric("frame_image_cache_hit")
            return cached_image
        cached_getter = getattr(
            self.timeline_frame_source,
            "get_cached_external_frame",
            None,
        )
        cached = cached_getter(normalized_frame) if callable(cached_getter) else None
        if cached is not None and not getattr(cached, "isNull", lambda: True)():
            self._record_thumbnail_metric("frame_pixmap_cache_hit")
            return cached
        if not allow_sync:
            self._record_thumbnail_metric("frame_pixmap_sync_deferred")
            return None
        getter = getattr(self.timeline_frame_source, "get_frame", None)
        if not callable(getter):
            self._record_thumbnail_metric("frame_pixmap_no_getter")
            return None
        getter_started = time.perf_counter()
        pixmap = getter(normalized_frame)
        getter_ms = _elapsed_ms(getter_started)
        pixmap_size = (
            f"{pixmap.width()}x{pixmap.height()}"
            if pixmap is not None and not getattr(pixmap, "isNull", lambda: True)()
            else "null"
        )
        total_ms = _elapsed_ms(pixmap_started)
        log_method = (
            logger.warning if total_ms >= _TIMELINE_REFRESH_SLOW_MS else logger.debug
        )
        log_method(
            "timeline_frame_pixmap.sync_get_frame frame=%s pixmap=%s "
            "getter_ms=%.1f total_ms=%.1f",
            normalized_frame,
            pixmap_size,
            getter_ms,
            total_ms,
        )
        return pixmap

    def _mark_external_frame_loading(self, frame_index: int) -> None:
        normalized_frame = max(0, int(frame_index))
        self._pending_external_frames.add(normalized_frame)
        self._failed_external_frames.pop(normalized_frame, None)

    def get_external_frame_state(self, frame_index: int) -> dict[str, object]:
        normalized_frame = max(0, int(frame_index))
        state_getter = getattr(
            self.timeline_frame_source,
            "get_external_frame_state",
            None,
        )
        if callable(state_getter):
            try:
                payload = state_getter(normalized_frame)
            except Exception:
                payload = {}
            if isinstance(payload, Mapping):
                return dict(payload)
        if normalized_frame in self._pending_external_frames:
            return {
                "frame_index": normalized_frame,
                "state": "queued",
                "error": "",
            }
        error = self._failed_external_frames.get(normalized_frame, "")
        if error:
            return {
                "frame_index": normalized_frame,
                "state": "failed",
                "error": error,
            }
        return {
            "frame_index": normalized_frame,
            "state": "unknown",
            "error": "",
        }

    def is_timeline_frame_loading(self, frame_index: int) -> bool:
        state = str(self.get_external_frame_state(frame_index).get("state") or "")
        return state in {"queued", "decoding"}

    def get_timeline_frame_error(self, frame_index: int) -> str:
        state = self.get_external_frame_state(frame_index)
        if str(state.get("state") or "") != "failed":
            return ""
        return str(state.get("error") or "")

    def _is_video_external_source(self) -> bool:
        video_source_getter = getattr(
            self.timeline_frame_source,
            "has_video_external_source",
            None,
        )
        return bool(callable(video_source_getter) and video_source_getter())

    def _is_video_frame(self, frame_index: int) -> bool:
        """Only frames of video clips go through the decoder; pictures beside them load directly."""
        if not self._is_video_external_source():
            return False
        checker = getattr(self.timeline_frame_source, "is_video_frame", None)
        return bool(checker(int(frame_index))) if callable(checker) else True

    def get_action_cv_frame_highlights(self) -> dict[int, dict]:
        getter = getattr(
            self.timeline_frame_source,
            "get_action_cv_frame_highlights",
            None,
        )
        if not callable(getter):
            return {}
        try:
            highlights = getter()
        except Exception:
            return {}
        if not isinstance(highlights, Mapping):
            return {}
        normalized: dict[int, dict] = {}
        for frame_index, payload in highlights.items():
            if not isinstance(payload, Mapping):
                continue
            try:
                normalized[int(frame_index)] = dict(payload)
            except (TypeError, ValueError):
                continue
        return normalized

    def is_timeline_compact_mode(self) -> bool:
        return bool(self._compact_mode)

    def prepare_timeline_thumbnails(
        self,
        start_frame: int,
        end_frame: int,
        step: int = 1,
        thumbnail_width: int = 96,
        thumbnail_height: int = 32,
    ) -> None:
        prepare_started = time.perf_counter()
        self._sync_thumbnail_visible_generation("prepare_timeline_thumbnails")
        if not self.has_timeline_filmstrip_enabled():
            logger.debug(
                "timeline_thumbnail.prepare.skipped reason=filmstrip_disabled "
                "requested=%s-%s",
                start_frame,
                end_frame,
            )
            return
        if not self.has_timeline_thumbnail_source():
            logger.debug(
                "timeline_thumbnail.prepare.skipped reason=no_source requested=%s-%s",
                start_frame,
                end_frame,
            )
            return
        if self._state.frame_count <= 0:
            logger.debug(
                "timeline_thumbnail.prepare.skipped reason=no_frames requested=%s-%s",
                start_frame,
                end_frame,
            )
            return
        if self._is_video_external_source():
            if self._pending_external_frames:
                self._video_thumbnail_request_budget = 0
            else:
                self._video_thumbnail_request_budget = (
                    _TIMELINE_VIDEO_THUMBNAIL_REQUEST_BUDGET
                )
                logger.debug(
                    "timeline_thumbnail.prepare.video_budget requested=%s-%s budget=%s",
                    start_frame,
                    end_frame,
                    self._video_thumbnail_request_budget,
                )
            return
        normalized_start = max(0, min(int(start_frame), self._state.frame_count - 1))
        normalized_end = max(
            normalized_start, min(int(end_frame), self._state.frame_count - 1)
        )
        normalized_step = max(1, int(step))
        queued_count = 0
        skipped_count = 0
        for frame_index in range(normalized_start, normalized_end + 1, normalized_step):
            queued = self._enqueue_timeline_thumbnail(
                frame_index,
                thumbnail_width,
                thumbnail_height,
                front=frame_index == self._state.current_frame,
            )
            if queued:
                queued_count += 1
            else:
                skipped_count += 1
        total_ms = _elapsed_ms(prepare_started)
        if queued_count > 0 or total_ms >= _TIMELINE_REFRESH_SLOW_MS:
            log_method = (
                logger.warning
                if total_ms >= _TIMELINE_REFRESH_SLOW_MS
                else logger.debug
            )
            log_method(
                "timeline_thumbnail.prepare.queued requested=%s-%s normalized=%s-%s "
                "step=%s size=%sx%s queued=%s skipped=%s queue=%s total_ms=%.1f "
                "cache_entries=%s source_entries=%s",
                start_frame,
                end_frame,
                normalized_start,
                normalized_end,
                normalized_step,
                max(1, int(thumbnail_width)),
                max(1, int(thumbnail_height)),
                queued_count,
                skipped_count,
                len(self._thumbnail_request_queue),
                total_ms,
                len(self._frame_thumbnail_cache),
                len(self._frame_thumbnail_source_cache),
            )

    def _store_timeline_thumbnail(
        self,
        cache_key: tuple[int, int, int, int],
        image: QImage | None,
    ) -> None:
        self._frame_thumbnail_cache[cache_key] = image
        self._remove_thumbnail_queue_entries_for_cache(cache_key)
        if image is not None and not image.isNull():
            self._pending_external_frames.discard(int(cache_key[1]))
            self._failed_external_frames.pop(int(cache_key[1]), None)
        elif not self._is_video_external_source():
            self._pending_external_frames.discard(int(cache_key[1]))
        while len(self._frame_thumbnail_cache) > self._frame_thumbnail_cache_limit:
            self._frame_thumbnail_cache.popitem(last=False)

    @Slot(object)
    def apply_settings_snapshot(self, snapshot: object) -> None:
        previous_thumbnail_markup = bool(self._settings.thumbnail_markup)
        if isinstance(snapshot, TimelineModuleSettings):
            self._settings = snapshot
        elif isinstance(snapshot, Mapping):
            self._settings = settings_from_mapping(snapshot)
        else:
            return
        previous_implementation = self._state.implementation
        previous_filmstrip_enabled = self._filmstrip_enabled
        previous_zoom = self._state.zoom_level
        self._state.implementation = self._settings.normalized_implementation()
        self._filmstrip_enabled = bool(self._settings.show_filmstrip)
        self._live_hover_preview = bool(self._settings.live_hover_preview)
        self._state.zoom_level = min(
            self._settings.max_zoom,
            max(
                self._settings.min_zoom,
                self._state.zoom_level or self._settings.default_zoom,
            ),
        )
        self._plugin_host.update_settings(self._settings)
        self._plugin_host.update_runtime_state(self._state)
        self._selection_controller.set_region_backend()
        self.presentation_controller.apply_settings(self._settings)
        if (
            previous_implementation != self._state.implementation
            or previous_filmstrip_enabled != self._filmstrip_enabled
            or previous_zoom != self._state.zoom_level
        ):
            self._invalidate_track_slice_cache("settings")
        if (previous_thumbnail_markup != bool(self._settings.thumbnail_markup)
                and self._thumbnail_markup_source is not None):
            self._invalidate_thumbnail_frames(None, "thumbnail_markup")
        self._refresh_ui()

    @Slot(bool)
    def set_filmstrip_enabled(self, enabled: bool) -> None:
        normalized = bool(enabled)
        if normalized == self._filmstrip_enabled:
            return
        self._filmstrip_enabled = normalized
        self._settings.show_filmstrip = normalized
        self._invalidate_frame_thumbnail_cache()
        self._invalidate_track_slice_cache("filmstrip_enabled")
        self._refresh_ui()

    @Slot(bool)
    def set_live_hover_preview(self, enabled: bool) -> None:
        normalized = bool(enabled)
        if normalized == self._live_hover_preview:
            return
        self._live_hover_preview = normalized
        self._settings.live_hover_preview = normalized
        self.presentation_controller.refresh()

    @Slot(bool)
    def set_hover_popup_preview(self, enabled: bool) -> None:
        self._settings.hover_popup_preview = bool(enabled)
        self._hover_preview.set_enabled(enabled)
        self.presentation_controller.refresh()

    @Slot()
    def clear_interval_selection(self) -> None:
        self._selection_coordinator.clear_interval_selection()

    @Slot()
    def focus_active_interval_selection(self) -> None:
        self._selection_coordinator.focus_active_interval_selection()

    def get_interval_selection_snapshot(self):
        return self._selection_coordinator.get_interval_selection_snapshot()

    def get_active_interval_selection(self):
        return self._selection_coordinator.get_active_interval_selection()

    def apply_interval_selection_snapshot(self, snapshot: object) -> None:
        self._selection_coordinator.apply_interval_selection_snapshot(snapshot)

    @Slot()
    def export_interval_selection_manifest(self) -> None:
        self._selection_coordinator.export_interval_selection_manifest()

    @Slot()
    def import_interval_selection_manifest(self) -> None:
        self._selection_coordinator.import_interval_selection_manifest()

    @Slot()
    def export_interval_selection_otio_like(self) -> None:
        self._selection_coordinator.export_interval_selection_otio_like()

    @Slot()
    def import_interval_selection_otio_like(self) -> None:
        self._selection_coordinator.import_interval_selection_otio_like()

    @Slot(str)
    def set_active_interval_selection(self, selection_id: str) -> None:
        self._selection_coordinator.set_active_interval_selection(selection_id)

    @Slot(str)
    def remove_interval_selection(self, selection_id: str) -> None:
        self._selection_coordinator.remove_interval_selection(selection_id)

    @Slot(str, str, object, str)
    def update_interval_selection_metadata(
        self,
        selection_id: str,
        label: str,
        tags: object,
        note: str,
    ) -> None:
        self._selection_coordinator.update_interval_selection_metadata(
            selection_id,
            label,
            tags,
            note,
        )

    @Slot(str, str)
    def apply_interval_selection_dataset_split(
        self,
        selection_id: str,
        split: str,
    ) -> None:
        self._selection_coordinator.apply_interval_selection_dataset_split(
            selection_id,
            split,
        )

    @Slot(str)
    def duplicate_interval_selection(self, selection_id: str) -> None:
        self._selection_coordinator.duplicate_interval_selection(selection_id)

    @Slot(str)
    def split_interval_selection_at_current_frame(self, selection_id: str) -> None:
        self._selection_coordinator.split_interval_selection_at_current_frame(
            selection_id
        )

    @Slot(str)
    def merge_interval_selection_with_neighbors(self, selection_id: str) -> None:
        self._selection_coordinator.merge_interval_selection_with_neighbors(
            selection_id
        )

    @Slot()
    def undo_interval_selection_change(self) -> None:
        self._selection_coordinator.undo_interval_selection_change()

    @Slot()
    def redo_interval_selection_change(self) -> None:
        self._selection_coordinator.redo_interval_selection_change()

    @Slot()
    def request_backend_sync(self) -> None:
        self.integration_event_emitted.emit(
            "request_backend_sync",
            {"implementation": self._state.implementation},
        )

    @Slot()
    def reset_timeline_state(self) -> None:
        self._set_state(TimelineRuntimeState(
            implementation=self._state.implementation,
            zoom_level=self._settings.default_zoom,
        ))

    @Slot(bool)
    def set_selection_details_expanded(self, expanded: bool) -> None:
        self._selection_details_expanded = bool(expanded)
        if expanded:
            self._hover_expansion.set_expanded(True)
        self._update_selection_details_visibility()

    @Slot()
    def zoom_in(self) -> None:
        self.navigation.zoom_at_current_frame(
            self._state.zoom_level * self._settings.zoom_step
        )

    @Slot()
    def zoom_out(self) -> None:
        self.navigation.zoom_at_current_frame(
            self._state.zoom_level / self._settings.zoom_step
        )

    @Slot()
    def zoom_reset(self) -> None:
        self.navigation.zoom_at_current_frame(self._settings.default_zoom)

    @Slot()
    def fit_to_content(self) -> None:
        self.navigation.fit_to_content()

    @Slot()
    def fit_to_current_frame(self) -> None:
        self.navigation.zoom_at_current_frame(max(self._settings.default_zoom, 2.0))

    def cleanup(self) -> None:
        self._cleanup_started = True
        service = getattr(self, "timeline_history_service", None)
        if service is not None:
            try:
                service.state_changed.disconnect(self._refresh_ui)
            except (RuntimeError, TypeError):
                pass
        self.timeline_history_service = None
        self.presentation_controller.cleanup()
        try:
            self.playback_scope_picker.scope_changed.disconnect(self._on_playback_scope_changed)
        except (RuntimeError, TypeError):
            pass
        self.selection_list_editor._auto_apply_timer.stop()
        self.frame_selection.refresh()
        self._unbind_metrics_source()
        self._hover_expansion.close()
        self._hover_preview.close()
        self._stored_thumbnail_loader.close()
        self.navigation.cleanup()
        if self._thumbnail_pump_timer.isActive():
            self._thumbnail_pump_timer.stop()
        if self._thumbnail_schedule_timer.isActive():
            self._thumbnail_schedule_timer.stop()
        if self._thumbnail_metric_timer.isActive():
            self._thumbnail_metric_timer.stop()
        if self._event_loop_probe_timer.isActive():
            self._event_loop_probe_timer.stop()
        if self._deferred_refresh_timer.isActive():
            self._deferred_refresh_timer.stop()
        if self._metrics_scope_validation_timer.isActive():
            self._metrics_scope_validation_timer.stop()
        for signal, slot in (
            (self._external_frame_ready_signal, self._on_external_frame_ready),
            (self._storage_frame_ready_signal, self._on_external_frame_ready),
            (
                self._external_frame_state_signal,
                self._on_external_frame_state_changed,
            ),
            (
                self._timeline_revision_signal,
                self._on_capture_timeline_revision_changed,
            ),
        ):
            if signal is None or not hasattr(signal, "disconnect"):
                continue
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._external_frame_ready_signal = None
        self._external_frame_state_signal = None
        self._timeline_revision_signal = None
        self._storage_frame_ready_signal = None
        self._pending_external_frames.clear()
        self._failed_external_frames.clear()
        self._thumbnail_request_queue.clear()
        self._thumbnail_metric_counts.clear()
        self._thumbnail_metric_max_ms.clear()
        self._frame_thumbnail_cache.clear()
        self._frame_thumbnail_source_cache.clear()
        self._track_slice_cache.clear()
        loading_timer = getattr(self.timeline_canvas, "_loading_pulse_timer", None)
        if loading_timer is not None and hasattr(loading_timer, "stop"):
            loading_timer.stop()
        action_timer = getattr(self.timeline_canvas, "_action_cv_pulse_timer", None)
        if action_timer is not None and hasattr(action_timer, "stop"):
            action_timer.stop()
