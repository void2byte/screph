from __future__ import annotations

from typing import Mapping

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QVBoxLayout, QWidget

from .frame_badge import FrameBadge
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
from .selection_summary import TimelineSelectionSummary
from .selection_toolbar import TimelineSelectionToolbar
from .settings import (
    TimelineModuleSettings,
    settings_from_mapping,
)
from .state import (
    centered_visible_range,
    coerce_backend_snapshot,
    frame_to_timestamp_ms,
    merge_runtime_state,
    TimelineRuntimeState,
)
from .status_bar import TimelineStatusBar
from .track_layer import TimelineTrackLayer
from .timeline_canvas import TimelineCanvas
from .tracks import TimelineTrackContext
from .transport_bar import TransportBar
from .zoom_controls import ZoomControls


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
    go_to_timestamp_requested = Signal(int)

    hovered_frame_changed = Signal(int)
    hovered_timestamp_changed = Signal(int)
    scrubber_pressed = Signal()
    scrubber_released = Signal()
    scrubber_moved = Signal(int)
    interval_selection_changed = Signal(object)
    interval_selection_committed = Signal(object)
    interval_selection_cleared = Signal()

    integration_event_emitted = Signal(str, object)
    debug_event_emitted = Signal(str, object)

    def __init__(
        self,
        settings: TimelineModuleSettings | None = None,
        track_metrics_source: object | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._settings = settings or TimelineModuleSettings(
            implementation="advanced",
            advanced_enabled=True,
        )
        self._recording_state = "stopped"
        self._compact_mode = False
        self._state = TimelineRuntimeState(implementation="advanced")
        self._selection_interaction_mode = TimelineCanvas.INTERACTION_IDLE
        self._selection_controller = IntervalSelectionController(
            region_backend=build_timeline_selection_region_backend()
        )
        self._selection_state = IntervalSelectionState()
        self._selection_coordinator = TimelineSelectionCoordinator(self)
        self._plugin_host = TimelinePluginHost(
            TimelinePluginContext(
                host_widget=self,
                metrics_source=track_metrics_source or parent,
                settings=self._settings,
                runtime_state=self._state,
            )
        )
        self._plugin_host.activate(
            BuiltinTimelinePlugin(track_metrics_source or parent)
        )
        self._build_ui()
        self._connect_signals()
        self.apply_settings_snapshot(self._settings)
        self._restore_persisted_selection_snapshot()
        self.initialized.emit()

    def _build_ui(self) -> None:
        self.transport_bar = TransportBar(self)
        self.timeline_canvas = TimelineCanvas(self)
        self.track_layer = TimelineTrackLayer(self)
        self.selection_toolbar = TimelineSelectionToolbar(self)
        self.selection_summary = TimelineSelectionSummary(self)
        self.selection_list_editor = TimelineSelectionListEditor(self)
        self.frame_badge = FrameBadge(self)
        self.zoom_controls = ZoomControls(self)
        self.status_bar = TimelineStatusBar(self)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._layout.addWidget(self.transport_bar)
        self._layout.addWidget(self.timeline_canvas)
        self._layout.addWidget(self.track_layer)
        self._layout.addWidget(self.selection_toolbar)
        self._layout.addWidget(self.selection_summary)
        self._layout.addWidget(self.selection_list_editor)
        self._layout.addWidget(self.frame_badge)
        self._layout.addWidget(self.zoom_controls)
        self._layout.addWidget(self.status_bar)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        self._layout.setSpacing(2 if self._compact_mode else 6)
        transport_setter = getattr(self.transport_bar, "set_compact_mode", None)
        if callable(transport_setter):
            transport_setter(self._compact_mode)
        compact_row_height = 26 if self._compact_mode else 16777215
        for widget in (
            self.selection_toolbar,
            self.selection_summary,
            self.frame_badge,
            self.zoom_controls,
            self.status_bar,
        ):
            widget.setMaximumHeight(compact_row_height)

    def _connect_signals(self) -> None:
        self.transport_bar.first_frame_requested.connect(self.first_frame_requested.emit)
        self.transport_bar.first_frame_requested.connect(self.first_frame_clicked.emit)
        self.transport_bar.previous_frame_requested.connect(
            self.previous_frame_requested.emit
        )
        self.transport_bar.previous_frame_requested.connect(self.prev_frame_clicked.emit)
        self.transport_bar.next_frame_requested.connect(self.next_frame_requested.emit)
        self.transport_bar.next_frame_requested.connect(self.next_frame_clicked.emit)
        self.transport_bar.last_frame_requested.connect(self.last_frame_requested.emit)
        self.transport_bar.last_frame_requested.connect(self.last_frame_clicked.emit)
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

        self.timeline_canvas.hovered_frame_changed.connect(
            self._on_canvas_hovered_frame_changed
        )
        self.timeline_canvas.hovered_timestamp_changed.connect(
            self._on_canvas_hovered_timestamp_changed
        )
        self.timeline_canvas.scrubber_pressed.connect(self.scrubber_pressed.emit)
        self.timeline_canvas.scrubber_released.connect(self.scrubber_released.emit)
        self.timeline_canvas.scrubber_moved.connect(self.scrubber_moved.emit)
        self.timeline_canvas.go_to_frame_requested.connect(
            self._on_canvas_go_to_frame_requested
        )
        self.timeline_canvas.go_to_frame_requested.connect(self.timeline_changed.emit)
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

    def _connect_selection_signals(self) -> None:
        self.selection_toolbar.clear_requested.connect(self.clear_interval_selection)
        self.selection_toolbar.focus_requested.connect(self.focus_active_interval_selection)
        self.selection_toolbar.export_requested.connect(
            self.export_interval_selection_manifest
        )
        self.selection_toolbar.import_requested.connect(
            self.import_interval_selection_manifest
        )
        self.selection_list_editor.active_selection_requested.connect(
            self.set_active_interval_selection
        )
        self.selection_list_editor.remove_selection_requested.connect(
            self.remove_interval_selection
        )
        self.selection_list_editor.metadata_update_requested.connect(
            self.update_interval_selection_metadata
        )
        self.selection_list_editor.dataset_split_requested.connect(
            self.apply_interval_selection_dataset_split
        )

    def _refresh_ui(self) -> None:
        self.transport_bar.set_playback_state(self._state.playback_state)
        self.transport_bar.set_recording_state(self._recording_state)
        self.transport_bar.set_source_type(self._state.source_type)
        self.transport_bar.set_playback_speed(self._state.playback_speed)
        self.transport_bar.set_loop_enabled(self._state.loop_enabled)
        self.transport_bar.set_controls_enabled(
            self._state.can_play or self._state.can_scrub
        )

        self.timeline_canvas.set_frame_count(self._state.frame_count)
        self.timeline_canvas.set_frame_rate(self._state.frame_rate)
        self.timeline_canvas.set_current_frame(self._state.current_frame)
        self.timeline_canvas.set_zoom_level(self._state.zoom_level)
        self.timeline_canvas.set_selection_region_backend(
            self._selection_controller.region_backend
        )
        self.timeline_canvas.set_interaction_mode(self._selection_interaction_mode)
        self.timeline_canvas.set_visible_range(
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )
        self._selection_coordinator.sync_selection_presentation()
        self.track_layer.set_visible_range(
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )
        self.track_layer.set_current_frame(self._state.current_frame)
        self.track_layer.set_track_slices(self._build_track_slices())

        self.frame_badge.set_frame_count(self._state.frame_count)
        self.frame_badge.set_current_frame(self._state.current_frame)
        self.frame_badge.set_current_timestamp(self._state.current_timestamp_ms)
        self.frame_badge.set_playback_state(self._state.playback_state)

        self.zoom_controls.set_zoom_level(self._state.zoom_level)
        self.zoom_controls.set_zoom_enabled(self._state.can_zoom)

        self.status_bar.set_implementation(self._state.implementation)
        self.status_bar.set_selection_backend(self._selection_controller.region_backend_name)
        self.status_bar.set_ready(self._state.ready)
        self.status_bar.set_status_message(self._state.status_message)

    def _set_selection_interaction_mode(self, mode: str) -> None:
        self._selection_interaction_mode = str(mode or TimelineCanvas.INTERACTION_IDLE)
        self.timeline_canvas.set_interaction_mode(self._selection_interaction_mode)

    def _restore_persisted_selection_snapshot(self) -> None:
        self._selection_coordinator.restore_persisted_selection_snapshot()

    def _build_track_slices(self):
        context = TimelineTrackContext(
            frame_count=self._state.frame_count,
            frame_rate=self._state.frame_rate,
            current_frame=self._state.current_frame,
            current_timestamp_ms=self._state.current_timestamp_ms,
            visible_start_frame=self._state.visible_start_frame,
            visible_end_frame=self._state.visible_end_frame,
            zoom_level=self._state.zoom_level,
        )
        return self._plugin_host.build_slices(context)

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
        self._state = new_state
        self._plugin_host.update_runtime_state(self._state)
        self._refresh_ui()
        self._emit_state_diff_events(previous_state, new_state)

    def _on_transport_speed_changed(self, speed: float) -> None:
        self.set_playback_speed(speed)

    def _on_transport_loop_toggled(self, enabled: bool) -> None:
        self.set_loop_enabled(enabled)

    def _on_canvas_go_to_frame_requested(self, frame_index: int) -> None:
        self.set_current_frame(frame_index)
        self.go_to_frame_requested.emit(frame_index)

    def _on_canvas_visible_range_changed(self, start_frame: int, end_frame: int) -> None:
        self._state.visible_start_frame = start_frame
        self._state.visible_end_frame = end_frame
        self.viewport_changed.emit(start_frame, end_frame)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "viewport_changed",
            start_frame=start_frame,
            end_frame=end_frame,
            zoom_level=self._state.zoom_level,
        )

    def _on_canvas_hovered_frame_changed(self, frame_index: int) -> None:
        self._state.hovered_frame = frame_index
        self.hovered_frame_changed.emit(frame_index)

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
        ) = centered_visible_range(
            self._state.frame_count,
            self._state.current_frame,
            self._state.zoom_level,
        )

    @Slot(int)
    def set_frame_count(self, frame_count: int) -> None:
        self._state.frame_count = max(0, int(frame_count))
        if self._state.frame_count <= 0:
            self._state.current_frame = 0
            self._state.visible_start_frame = 0
            self._state.visible_end_frame = 0
        else:
            self._state.current_frame = min(
                self._state.current_frame,
                self._state.frame_count - 1,
            )
            self._sync_viewport_to_current_frame()
        self._state.can_play = self._state.frame_count > 0
        self._state.can_scrub = self._state.frame_count > 0
        self.frame_count_changed.emit(self._state.frame_count)
        self._refresh_ui()

    @Slot(int)
    def set_current_frame(self, frame_index: int) -> None:
        if self._state.frame_count <= 0:
            self._state.current_frame = 0
        else:
            self._state.current_frame = max(
                0,
                min(int(frame_index), self._state.frame_count - 1),
            )
        self._state.current_timestamp_ms = frame_to_timestamp_ms(
            self._state.current_frame,
            self._state.frame_rate,
        )
        self._sync_viewport_to_current_frame()
        self.current_frame_changed.emit(self._state.current_frame)
        self.current_timestamp_changed.emit(self._state.current_timestamp_ms)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "cursor_changed",
            frame_index=self._state.current_frame,
            timestamp_ms=self._state.current_timestamp_ms,
        )
        self._refresh_ui()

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
        self._state.source_type = str(source_type or "screen")
        self.source_type_changed.emit(self._state.source_type)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "source_type_changed",
            source_type=self._state.source_type,
        )
        self._refresh_ui()

    @Slot(float)
    def set_zoom_level(self, zoom_level: float) -> None:
        normalized_zoom = max(
            self._settings.min_zoom,
            min(self._settings.max_zoom, float(zoom_level)),
        )
        self._state.zoom_level = normalized_zoom
        self._sync_viewport_to_current_frame()
        self.zoom_level_changed.emit(self._state.zoom_level)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "viewport_changed",
            start_frame=self._state.visible_start_frame,
            end_frame=self._state.visible_end_frame,
            zoom_level=self._state.zoom_level,
        )
        self._refresh_ui()

    @Slot(int, int)
    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        self._state.visible_start_frame = max(0, int(start_frame))
        self._state.visible_end_frame = max(
            self._state.visible_start_frame,
            int(end_frame),
        )
        self.viewport_changed.emit(
            self._state.visible_start_frame,
            self._state.visible_end_frame,
        )
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "viewport_changed",
            start_frame=self._state.visible_start_frame,
            end_frame=self._state.visible_end_frame,
            zoom_level=self._state.zoom_level,
        )
        self._refresh_ui()

    @Slot(bool)
    def set_ready(self, ready: bool) -> None:
        self._state.ready = bool(ready)
        self.ready_state_changed.emit(self._state.ready)
        self._plugin_host.update_runtime_state(self._state)
        self._dispatch_plugin_event(
            "ready_state_changed",
            ready=self._state.ready,
        )
        self._refresh_ui()

    @Slot(str)
    def set_status_message(self, message: str) -> None:
        self._state.status_message = str(message or "")
        self.status_message_changed.emit(self._state.status_message)
        self._refresh_ui()

    @Slot(float)
    def set_frame_rate(self, frame_rate: float) -> None:
        self._state.frame_rate = max(0.0, float(frame_rate))
        self._state.current_timestamp_ms = frame_to_timestamp_ms(
            self._state.current_frame,
            self._state.frame_rate,
        )
        self.frame_rate_changed.emit(self._state.frame_rate)
        self._plugin_host.update_runtime_state(self._state)
        self._refresh_ui()

    def timeline_widget(self) -> QWidget:
        return self

    def controls_widget(self) -> QWidget:
        return self.transport_bar

    def retranslate_ui(self) -> None:
        self._refresh_ui()

    def update_timeline(self, current_frame: int, total_frames: int) -> None:
        self.set_frame_count(total_frames)
        self.set_current_frame(current_frame)

    def update_timeline_position(self, frame_index: int) -> None:
        self.set_current_frame(frame_index)

    def set_recording_state(self, state: str) -> None:
        self._recording_state = str(state or "stopped")
        self.transport_bar.set_recording_state(self._recording_state)

    @Slot(object)
    def apply_backend_snapshot(self, snapshot: object) -> None:
        self.backend_sync_started.emit()
        normalized = coerce_backend_snapshot(snapshot)
        self._set_state(merge_runtime_state(self._state, normalized))
        self.backend_sync_finished.emit()

    @Slot(object)
    def apply_settings_snapshot(self, snapshot: object) -> None:
        if isinstance(snapshot, TimelineModuleSettings):
            self._settings = snapshot
        elif isinstance(snapshot, Mapping):
            self._settings = settings_from_mapping(snapshot)
        else:
            return
        self._state.implementation = self._settings.normalized_implementation()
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
        self._refresh_ui()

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

    @Slot()
    def request_backend_sync(self) -> None:
        self.integration_event_emitted.emit(
            "request_backend_sync",
            {"implementation": self._state.implementation},
        )

    @Slot()
    def reset_timeline_state(self) -> None:
        self._settings = TimelineModuleSettings(
            implementation=self._settings.normalized_implementation(),
            advanced_enabled=self._settings.advanced_enabled,
        )
        self._set_state(TimelineRuntimeState(implementation=self._state.implementation))

    @Slot()
    def zoom_in(self) -> None:
        self.set_zoom_level(self._state.zoom_level * self._settings.zoom_step)

    @Slot()
    def zoom_out(self) -> None:
        self.set_zoom_level(self._state.zoom_level / self._settings.zoom_step)

    @Slot()
    def zoom_reset(self) -> None:
        self.set_zoom_level(self._settings.default_zoom)

    @Slot()
    def fit_to_content(self) -> None:
        self.set_zoom_level(self._settings.min_zoom)

    @Slot()
    def fit_to_current_frame(self) -> None:
        self.set_zoom_level(max(self._settings.default_zoom, 2.0))
