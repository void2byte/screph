"""Viewport and keyboard interaction for the Capture-owned timeline.

The widget remains the sole owner of TimelineRuntimeState. This controller
projects that state into navigation controls and commits viewport changes in
one place; it never decodes frames or changes selection/persistence state.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from weakref import ref

from PySide6.QtCore import QEvent, QObject, Qt, QTimer

from .state import visible_window_size
from .time_projection import frame_for_time_ratio, frame_ratio_for_time_map

if TYPE_CHECKING:
    from .widget import CVAdvancedTimelineWidget


class TimelineNavigationController(QObject):
    def __init__(self, host: CVAdvancedTimelineWidget):
        super().__init__(host)
        self._host_ref = ref(host)
        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.timeout.connect(self._sync_geometry_limit)
        for surface in (host, host.timeline_canvas, host.track_layer):
            surface.installEventFilter(self)
            surface.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        host.zoom_controls.zoom_level_requested.connect(self.zoom_at_current_frame)
        host.timeline_range_scrollbar.valueChanged.connect(self.scroll_to_position)

    @property
    def _host(self):
        return self._host_ref()

    @property
    def _state(self):
        return self._host._state

    def eventFilter(self, watched, event) -> bool:
        # Qt can deliver destruction events after cyclic GC cleared Python state.
        host_ref = getattr(self, "_host_ref", None)
        host = host_ref() if host_ref is not None else None
        if host is None or getattr(host, "_cleanup_started", True):
            return False
        if watched is host.timeline_canvas and event.type() in {
            QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.Show,
        }:
            self._geometry_timer.start(0)
        if event.type() == QEvent.Type.Wheel and watched is not self._host:
            return self.handle_wheel(watched, event)
        if event.type() == QEvent.Type.KeyPress:
            return self.handle_key(event)
        return super().eventFilter(watched, event)

    def cleanup(self) -> None:
        self._geometry_timer.stop()
        host = self._host
        for surface in (host, host.timeline_canvas, host.track_layer):
            surface.removeEventFilter(self)

    def handle_key(self, event) -> bool:
        host = self._host
        if host._selection_shortcuts_blocked_by_text_input():
            return False
        modifiers = event.modifiers()
        key = event.key()
        if modifiers == Qt.KeyboardModifier.NoModifier:
            buttons = {
                Qt.Key.Key_Left: host.transport_bar.previous_button,
                Qt.Key.Key_Right: host.transport_bar.next_button,
                Qt.Key.Key_Home: host.transport_bar.first_button,
                Qt.Key.Key_End: host.transport_bar.last_button,
                Qt.Key.Key_Space: host.transport_bar.play_button,
            }
            button = buttons.get(key)
            if button is not None:
                # Hidden full-transport controls must not become active in ROI.
                if not button.isHidden() and button.isEnabled():
                    button.click()
                event.accept()
                return True
        if not self._state.can_zoom or not self._host.frame_projection.display_count:
            return False
        if modifiers in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.ShiftModifier,
        ):
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                host.zoom_in()
            elif key == Qt.Key.Key_Minus:
                host.zoom_out()
            elif key == Qt.Key.Key_Backslash or (
                key == Qt.Key.Key_Z and modifiers == Qt.KeyboardModifier.ShiftModifier
            ):
                host.fit_to_content()
            else:
                return False
            event.accept()
            return True
        return False

    def handle_wheel(self, watched, event) -> bool:
        event.ignore()
        if not self._host.frame_projection.display_count:
            return False
        pixels, angle = event.pixelDelta(), event.angleDelta()
        delta = angle.y() or angle.x() or pixels.y() or pixels.x()
        if not delta:
            return False
        if event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        ):
            if not self._state.can_zoom:
                return False
            # Both surfaces share the ruler's content edges, including the
            # fixed track header. The pointer must anchor the same source PTS.
            rect = self._host.timeline_canvas._timeline_rect()
            ratio = max(
                0.0,
                min(1.0, (event.position().x() - rect.left()) / max(1.0, rect.width())),
            )
            steps = delta / 120.0 if not angle.isNull() else delta / 40.0
            factor = self._host._settings.zoom_step ** max(-8.0, min(8.0, steps))
            self.zoom(self._state.zoom_level * factor, self.anchor_frame(ratio), ratio)
        else:
            step = max(1, round(self.visible_span() * 0.12))
            if not self.pan(-step if delta > 0 else step):
                # Let an enclosing panel scroll when the timeline cannot pan.
                return False
        event.accept()
        return True

    def anchor_frame(self, ratio: float) -> int:
        start = self._state.visible_start_frame
        end = self._state.visible_end_frame
        return frame_for_time_ratio(self._state.time_map, start, end, ratio,
                                    projection=self._host.frame_projection)

    def visible_span(self) -> int:
        return self._host.frame_projection.count_in_range(
            self._state.visible_start_frame, self._state.visible_end_frame)

    def centered_range(self, frame: int, zoom: float | None = None) -> tuple[int, int]:
        projection = self._host.frame_projection
        if not projection.display_count:
            return 0, 0
        span = visible_window_size(projection.display_count, self._state.zoom_level if zoom is None else zoom)
        position = projection.position_of_frame(frame)
        first = max(0, min(position - span // 2, projection.display_count - span))
        return projection.frame_at_position(first), projection.frame_at_position(first + span - 1)

    def covers_all_positions(self, projection, start: int, end: int) -> bool:
        """Whether a canonical range shows every displayed frame of a projection."""
        if not projection.display_count:
            return True
        return projection.position_range(start, end) == (0, projection.display_count - 1)

    def window_for_positions(self, first: int, last: int) -> tuple[int, int, float]:
        """Canonical bounds and matching zoom for display positions.

        A window narrower than the thumbnail geometry allows is widened around
        its centre. That limit does not depend on the frame count, so a kept
        viewport stays in place while frames are appended. The reported zoom
        never exceeds the interactive maximum.
        """
        host = self._host
        projection = host.frame_projection
        count = projection.display_count
        if not count:
            return 0, 0, 1.0
        first = max(0, min(int(first), count - 1))
        last = max(first, min(int(last), count - 1))
        minimum_span = min(count, host.timeline_canvas.minimum_visible_frame_count())
        span = last - first + 1
        if span < minimum_span:
            first = max(0, min(first - (minimum_span - span) // 2, count - minimum_span))
            last = first + minimum_span - 1
            span = minimum_span
        return (projection.frame_at_position(first), projection.frame_at_position(last),
                1.0 if span >= count else min(count / span, self.maximum_zoom()))

    def zoom_at_current_frame(self, zoom_level: float) -> None:
        self.zoom(zoom_level, self._state.current_frame, 0.5)

    def maximum_zoom(self) -> float:
        host = self._host
        minimum_span = host.timeline_canvas.minimum_visible_frame_count()
        return max(1.0, min(host._settings.max_zoom, host.frame_projection.display_count / minimum_span))

    def sync_zoom_controls(self) -> None:
        host = self._host
        maximum = self.maximum_zoom()
        host.zoom_controls.set_zoom_range(min(host._settings.min_zoom, maximum), maximum)
        host.zoom_controls.set_zoom_level(self._state.zoom_level)
        if host.frame_projection.display_count and self._state.zoom_level > maximum:
            self._geometry_timer.start(0)

    def _sync_geometry_limit(self) -> None:
        host = self._host
        if host is None or host._cleanup_started:
            return
        maximum = self.maximum_zoom()
        if host.frame_projection.display_count and self._state.zoom_level > maximum:
            self.zoom(maximum, self.anchor_frame(0.5), 0.5)
        self.sync_zoom_controls()

    def zoom(self, zoom_level: float, anchor_frame: int, anchor_ratio: float) -> None:
        settings = self._host._settings
        maximum = self.maximum_zoom()
        zoom = max(min(settings.min_zoom, maximum), min(maximum, float(zoom_level)))
        projection = self._host.frame_projection
        if not projection.display_count:
            return
        span = visible_window_size(projection.display_count, zoom)
        anchor_ratio = max(0.0, min(1.0, anchor_ratio))
        anchor_position = projection.position_of_frame(anchor_frame)
        # The anchor frame keeps its cell centre under the pointer.
        start = round(anchor_position + 0.5 - anchor_ratio * span)
        start = max(0, min(start, projection.display_count - span))
        if not projection.is_filtered and self._state.time_map is not None and span > 1:
            # A fixed frame span can contain very different durations. Choose
            # the nearest frame-aligned window that keeps the pointer's PTS at
            # its old horizontal position, without scanning the source.
            low = max(0, anchor_frame - span + 1)
            high = min(anchor_frame, self._state.frame_count - span)

            def position(window_start):
                # The pointer anchors the source time at which its frame begins.
                return frame_ratio_for_time_map(
                    self._state.time_map, window_start, window_start + span - 1, anchor_frame,
                    edge=True,
                )

            first = low
            while low < high:
                middle = (low + high) // 2
                if position(middle) > anchor_ratio:
                    low = middle + 1
                else:
                    high = middle
            start = min((max(first, low - 1), low),
                        key=lambda candidate: abs(position(candidate) - anchor_ratio))
        self.set_viewport(projection.frame_at_position(start),
                          projection.frame_at_position(start + span - 1), zoom=zoom)

    def fit_to_content(self) -> None:
        # A fitted timeline has a 1:1 full-range zoom, regardless of the user's
        # preferred reset zoom. Otherwise the next cursor update crops it again.
        projection = self._host.frame_projection
        if projection.display_count:
            self.set_viewport(projection.frame_at_position(0), projection.frame_at_position(projection.display_count - 1), zoom=1.0)
        else:
            self.set_viewport(0, 0, zoom=1.0)

    def pan(self, delta_frames: int) -> bool:
        projection = self._host.frame_projection
        if not projection.display_count:
            return False
        return self.scroll_to_position(projection.position_of_frame(self._state.visible_start_frame) + int(delta_frames))

    def scroll_to(self, start_frame: int) -> bool:
        """Scroll to a canonical source frame (also used by context feedback)."""
        projection = self._host.frame_projection
        if not projection.display_count:
            return False
        return self.scroll_to_position(projection.position_of_frame(start_frame))

    def scroll_to_position(self, position: int) -> bool:
        """Scrollbar and pan use dense display positions, never source ordinals."""
        span = self.visible_span()
        if not span:
            return False
        projection = self._host.frame_projection
        position = max(0, min(int(position), projection.display_count - span))
        start = projection.frame_at_position(position)
        if start == self._state.visible_start_frame:
            return False
        self.set_viewport(start, projection.frame_at_position(position + span - 1))
        return True

    def set_viewport(
        self, start: int, end: int, *, zoom: float | None = None, deferred: bool = False
    ) -> None:
        state, host = self._state, self._host
        upper = max(0, state.frame_count - 1)
        start = max(0, min(int(start), upper))
        end = max(start, min(int(end), upper))
        projection = host.frame_projection
        if projection.is_filtered:
            if projection.display_count:
                start = projection.frame_at_position(projection.position_of_frame(start))
                end = projection.frame_at_position(projection.position_of_frame(end))
            else:
                start = end = 0
        changed_range = (start, end) != (
            state.visible_start_frame,
            state.visible_end_frame,
        )
        changed_zoom = zoom is not None and zoom != state.zoom_level
        if not changed_range and not changed_zoom:
            return
        state.visible_start_frame, state.visible_end_frame = start, end
        if zoom is not None:
            state.zoom_level = zoom
        if changed_zoom:
            host.zoom_level_changed.emit(state.zoom_level)
        host.viewport_changed.emit(start, end)
        host._plugin_host.update_runtime_state(state)
        host._dispatch_plugin_event(
            "viewport_changed",
            start_frame=start,
            end_frame=end,
            zoom_level=state.zoom_level,
        )
        host._invalidate_track_slice_cache("viewport")
        if deferred:
            host._schedule_deferred_refresh("viewport")
        else:
            host._refresh_ui()

    def sync_scrollbar(self) -> None:
        span = self.visible_span()
        projection = self._host.frame_projection
        max_start = max(0, projection.display_count - span)
        scrollbar = self._host.timeline_range_scrollbar
        previous = scrollbar.blockSignals(True)
        try:
            scrollbar.setVisible(max_start > 0 and self._host._hover_expanded)
            scrollbar.setEnabled(max_start > 0)
            scrollbar.setRange(0, max_start)
            scrollbar.setPageStep(max(1, span))
            scrollbar.setSingleStep(max(1, round(span * 0.1)))
            scrollbar.setValue(min(projection.position_of_frame(self._state.visible_start_frame), max_start)
                               if projection.display_count else 0)
        finally:
            scrollbar.blockSignals(previous)
