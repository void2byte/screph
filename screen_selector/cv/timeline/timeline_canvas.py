from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QMouseEvent, QPaintEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .selection_native_overlay import TimelineSelectionNativeOverlay
from .state import frame_to_timestamp_ms, visible_window_size
from .time_projection import (
    boundary_for_time_ratio, frame_for_time_ratio, frame_ratio_for_time_map,
)
from .frame_projection import TimelineFrameProjection


class TimelineCanvas(QWidget):
    INTERACTION_IDLE = "idle"
    INTERACTION_SCRUB = "scrub"
    INTERACTION_PAN = "pan"
    INTERACTION_CREATE_SELECTION = "create_selection"
    INTERACTION_EDIT_ACTIVE_SELECTION = "edit_active_selection"

    hovered_frame_changed = Signal(int)
    hovered_timestamp_changed = Signal(int)
    scrubber_pressed = Signal()
    scrubber_released = Signal()
    scrubber_moved = Signal(int)
    visible_range_changed = Signal(int, int)
    go_to_frame_requested = Signal(int)
    frames_picked = Signal(int, int, object)  # first, last, keyboard modifiers: a click with Ctrl or Shift
    # A boundary between frames was chosen: insertion index and the frame to show.
    insertion_cursor_requested = Signal(int, int)
    interval_selection_started = Signal(int, bool)
    interval_selection_preview_changed = Signal(int, int, bool)
    interval_selection_finished = Signal(int, int, bool)
    active_interval_region_preview_changed = Signal(int, int)
    active_interval_region_finished = Signal(int, int)
    interval_selection_context_menu_requested = Signal(object, object)
    frame_context_menu_requested = Signal(int, object)
    interval_selection_cleared = Signal()
    interaction_mode_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._frame_count = 0
        self._frame_projection = TimelineFrameProjection(0)
        self._frame_rate = 0.0
        self._time_map = None
        self._current_frame = 0
        # The insertion cursor sits on a boundary between frames. ``accent``
        # says what the last choice named: the frame or the boundary.
        self._cursor_gap = 0
        self._cursor_accent = "frame"
        self._scrub_boundaries = False
        self._zoom_level = 1.0
        self._visible_start_frame = 0
        self._visible_end_frame = 0
        self._pressed = False
        self._selection_anchor_frame: int | None = None
        self._selection_additive = False
        self._pending_left_press = False
        self._press_position: QPointF | None = None
        self._press_frame: int | None = None
        self._press_modifiers = Qt.KeyboardModifier.NoModifier
        self._selection_ranges: list[tuple[int, int, bool]] = []
        self._selection_hit_regions: list[dict[str, object]] = []
        self._selection_backend_name = "pyqtgraph"
        self._native_selection_overlay: TimelineSelectionNativeOverlay | None = None
        self._interaction_mode = self.INTERACTION_IDLE
        self._interaction_tool = "selection"
        self._track_header_width = 0
        self._pan_origin = (0, 0)
        self._overlay_mode = False
        self.setMinimumHeight(48)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_track_header_width(self, width: int) -> None:
        width = max(0, int(width))
        if self._track_header_width == width:
            return
        self._track_header_width = width
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.update_timeline_rect(self._selection_overlay_rect())
        self.update()

    def set_frame_projection(self, projection: TimelineFrameProjection) -> None:
        if projection == self._frame_projection:
            return
        self._frame_projection = projection
        self._frame_count = projection.frame_count
        self._reset_pointer_interaction_state()
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_frame_projection(projection)
        self._recalculate_visible_range()
        self.update()

    def set_interaction_tool(self, tool: str) -> None:
        if tool not in {"selection", "navigation"}:
            raise ValueError("Unknown timeline tool")
        if self._interaction_mode != self.INTERACTION_IDLE:
            return
        self._interaction_tool = tool
        self.setCursor(Qt.CursorShape.OpenHandCursor if tool == "navigation" else Qt.CursorShape.CrossCursor)
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, tool == "navigation")

    def sizeHint(self) -> QSize:
        return QSize(320, 56)

    @Slot(bool)
    def set_overlay_mode(self, enabled: bool) -> None:
        normalized = bool(enabled)
        if normalized == self._overlay_mode:
            return
        self._overlay_mode = normalized
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.update_timeline_rect(
                self._selection_overlay_rect()
            )
        self.update()

    @property
    def interaction_mode(self) -> str:
        return self._interaction_mode

    @Slot(str)
    def set_interaction_mode(self, mode: str) -> None:
        normalized = str(mode or self.INTERACTION_IDLE).strip().lower()
        if normalized not in {
            self.INTERACTION_IDLE,
            self.INTERACTION_SCRUB,
            self.INTERACTION_PAN,
            self.INTERACTION_CREATE_SELECTION,
            self.INTERACTION_EDIT_ACTIVE_SELECTION,
        }:
            normalized = self.INTERACTION_IDLE
        if normalized == self._interaction_mode:
            return
        self._interaction_mode = normalized
        if normalized != self.INTERACTION_CREATE_SELECTION:
            self._selection_anchor_frame = None
            self._selection_additive = False
        if normalized != self.INTERACTION_SCRUB:
            self._pressed = False
        self.interaction_mode_changed.emit(self._interaction_mode)

    def _reset_pointer_interaction_state(self) -> None:
        self._pressed = False
        self._pending_left_press = False
        self._press_position = None
        self._press_frame = None
        self._press_modifiers = Qt.KeyboardModifier.NoModifier
        self._selection_anchor_frame = None
        self._selection_additive = False
        self._scrub_boundaries = False
        self.set_interaction_mode(self.INTERACTION_IDLE)
        self.set_interaction_tool(self._interaction_tool)

    @Slot(object)
    def set_selection_region_backend(self, region_backend: object) -> None:
        backend_name = getattr(
            getattr(region_backend, "capabilities", None),
            "backend_name",
            "pyqtgraph",
        )
        self._selection_backend_name = str(backend_name or "pyqtgraph")
        if self._selection_backend_name != "pyqtgraph":
            raise RuntimeError(
                f"Unsupported timeline selection backend: {self._selection_backend_name}"
            )
        if self._native_selection_overlay is None:
            self._native_selection_overlay = TimelineSelectionNativeOverlay(self)
            self._native_selection_overlay.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents,
                self._interaction_tool == "navigation")
            self._native_selection_overlay.region_preview_changed.connect(
                self.active_interval_region_preview_changed.emit
            )
            self._native_selection_overlay.region_change_finished.connect(
                self.active_interval_region_finished.emit
            )
            self._native_selection_overlay.clicked.connect(self._on_overlay_clicked)
            self._native_selection_overlay.context_menu_requested.connect(self._on_overlay_context_menu)
        self._native_selection_overlay.update_timeline_rect(
            self._selection_overlay_rect()
        )
        self._native_selection_overlay.set_frame_count(self._frame_count)
        self._native_selection_overlay.set_frame_projection(self._frame_projection)
        self._native_selection_overlay.set_time_map(self._time_map)
        self._native_selection_overlay.set_visible_range(
            self._visible_start_frame,
            self._visible_end_frame,
        )

    @Slot(int)
    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        if self._frame_projection.frame_count != self._frame_count:
            frames = self._frame_projection.frames
            self._frame_projection = TimelineFrameProjection(
                self._frame_count, None if frames is None else tuple(f for f in frames if f < self._frame_count),
                self._frame_projection.generation)
        self._current_frame = min(self._current_frame, max(0, self._frame_count - 1))
        self._recalculate_visible_range()
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_frame_count(self._frame_count)
            self._native_selection_overlay.set_frame_projection(self._frame_projection)
        self.update()

    @Slot(float)
    def set_frame_rate(self, frame_rate: float) -> None:
        self._frame_rate = max(0.0, float(frame_rate))
        self.update()

    def set_time_map(self, time_map) -> None:
        if time_map is self._time_map:
            return
        self._time_map = time_map
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_time_map(time_map)
        self.update()

    def _timestamp_for_frame(self, frame_index: int) -> int | None:
        if self._time_map is None:
            return frame_to_timestamp_ms(frame_index, self._frame_rate)
        timestamp_ns = self._time_map.frame_timing(frame_index).timeline_timestamp_ns
        return None if timestamp_ns is None else timestamp_ns // 1_000_000

    @Slot(int)
    def set_current_frame(self, frame_index: int) -> None:
        if self._frame_count <= 0:
            self._current_frame = 0
        else:
            self._current_frame = max(0, min(int(frame_index), self._frame_count - 1))
        self._recalculate_visible_range()
        self.update()

    def set_insertion_cursor(self, gap: int, accent: str) -> None:
        cursor = (max(0, min(int(gap), self._frame_count)),
                  "gap" if accent == "gap" else "frame")
        if cursor == (self._cursor_gap, self._cursor_accent):
            return
        self._cursor_gap, self._cursor_accent = cursor
        self.update()

    def insertion_cursor(self) -> tuple[int, str]:
        return self._cursor_gap, self._cursor_accent

    @Slot(float)
    def set_zoom_level(self, zoom_level: float) -> None:
        self._zoom_level = max(0.25, float(zoom_level))
        self._recalculate_visible_range()
        self.update()

    @Slot(int, int)
    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        if self._frame_projection.display_count <= 0:
            new_start = 0
            new_end = 0
        else:
            start_value = max(0, min(int(start_frame), self._frame_count - 1))
            end_value = max(start_value, min(int(end_frame), self._frame_count - 1))
            new_start = start_value
            new_end = end_value
            if self._frame_projection.is_filtered:
                new_start = self._frame_projection.frame_at_position(self._frame_projection.position_of_frame(new_start))
                new_end = self._frame_projection.frame_at_position(self._frame_projection.position_of_frame(new_end))
        changed = (
            new_start != self._visible_start_frame
            or new_end != self._visible_end_frame
        )
        self._visible_start_frame = new_start
        self._visible_end_frame = new_end
        if changed:
            self.visible_range_changed.emit(new_start, new_end)
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_visible_range(new_start, new_end)
        self.update()

    def _recalculate_visible_range(self) -> None:
        projection = self._frame_projection
        if projection.display_count <= 0:
            new_start = 0
            new_end = 0
        else:
            window_size = visible_window_size(projection.display_count, self._zoom_level)
            half_window = window_size // 2
            new_start = max(0, projection.position_of_frame(self._current_frame) - half_window)
            new_end = min(projection.display_count - 1, new_start + window_size - 1)
            new_start = max(0, new_end - window_size + 1)
            new_start, new_end = projection.frame_at_position(new_start), projection.frame_at_position(new_end)
        changed = (
            new_start != self._visible_start_frame
            or new_end != self._visible_end_frame
        )
        self._visible_start_frame = new_start
        self._visible_end_frame = new_end
        if changed:
            self.visible_range_changed.emit(
                self._visible_start_frame,
                self._visible_end_frame,
            )
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_visible_range(
                self._visible_start_frame,
                self._visible_end_frame,
            )

    def _timeline_rect(self) -> QRectF:
        if self._overlay_mode:
            return QRectF(
                12.0,
                4.0,
                max(24.0, self.width() - 24.0),
                max(24.0, self.height() - 8.0),
            )
        return QRectF(
            12.0,
            self.height() / 2.0 - 6.0,
            max(24.0, self.width() - 24.0),
            12.0,
        )

    def _selection_overlay_rect(self) -> QRectF:
        rect = self._timeline_rect()
        if self._overlay_mode:
            return rect
        return rect.adjusted(0.0, -3.0, 0.0, 3.0)

    def _selection_rect(self, start_frame: int, end_frame: int) -> QRectF:
        rect = self._timeline_rect()
        visible_start, visible_end = self._effective_visible_range()
        if (
            self._frame_projection.display_count <= 0
            or max(start_frame, end_frame) < visible_start
            or min(start_frame, end_frame) > visible_end
        ):
            return QRectF()
        first, last = self._frame_projection.position_range(
            max(min(start_frame, end_frame), visible_start), min(max(start_frame, end_frame), visible_end))
        if last < first:
            return QRectF()
        start_frame, end_frame = self._frame_projection.frame_at_position(first), self._frame_projection.frame_at_position(last)
        # A selection covers whole frames: from the boundary before its first
        # frame to the boundary after its last one.
        selection_left = self._edge_x(start_frame)
        selection_right = self._edge_x(end_frame + 1)
        return QRectF(
            min(selection_left, selection_right),
            rect.top() - (0.0 if self._overlay_mode else 3.0),
            max(6.0, abs(selection_right - selection_left)),
            rect.height() + (0.0 if self._overlay_mode else 6.0),
        )

    def frame_at_position(self, point) -> int | None:
        """Read the timeline projection without seeking or changing selection."""
        if self._frame_projection.display_count <= 0 or not self._timeline_rect().contains(point):
            return None
        return self._frame_from_x(point.x())

    def frame_marker_rect(self, frame_index: int) -> QRectF:
        """Visible marker for a frame already resolved by its source owner."""
        start, end = self._effective_visible_range()
        if not start <= frame_index <= end or not self._frame_projection.contains(frame_index):
            return QRectF()
        rect = self._timeline_rect()
        return QRectF(self._x_from_frame(frame_index) - 3.0, rect.top(), 6.0, rect.height())

    def _frame_from_x(self, x_value: float) -> int:
        if not self._frame_projection.display_count:
            return -1
        if self._frame_count <= 1:
            return 0
        rect = self._timeline_rect()
        bounded_x = max(rect.left(), min(float(x_value), rect.right()))
        ratio = (bounded_x - rect.left()) / max(1.0, rect.width())
        start_frame, end_frame = self._effective_visible_range()
        frame_index = frame_for_time_ratio(self._time_map, start_frame, end_frame, ratio,
                                           projection=self._frame_projection)
        return max(0, min(frame_index, self._frame_count - 1))

    def _x_from_frame(self, frame_index: int) -> float:
        """Centre of the frame's cell: a position that belongs to the frame."""
        rect = self._timeline_rect()
        start_frame, end_frame = self._effective_visible_range()
        if self._frame_count <= 0:
            return rect.left()
        ratio = frame_ratio_for_time_map(self._time_map, start_frame, end_frame, frame_index,
                                         projection=self._frame_projection)
        return rect.left() + rect.width() * ratio

    def _edge_x(self, frame_edge: int, *, bounded: bool = True) -> float:
        """Boundary before ``frame_edge``; the frame count names the end of the timeline.

        An unbounded boundary of a frame outside the view lies outside the strip.
        """
        rect = self._timeline_rect()
        start_frame, end_frame = self._effective_visible_range()
        if self._frame_count <= 0:
            return rect.left()
        ratio = frame_ratio_for_time_map(self._time_map, start_frame, end_frame, frame_edge,
                                         edge=True, bounded=bounded, projection=self._frame_projection)
        return rect.left() + rect.width() * ratio

    def _gap_from_x(self, x_value: float) -> tuple[int, int]:
        """Nearest boundary between shown frames: insertion index and the frame to show.

        The frame to show is the one left of the boundary; before the very
        first frame it is that first frame.
        """
        projection = self._frame_projection
        start_frame, end_frame = self._effective_visible_range()
        first, last = projection.position_range(start_frame, end_frame)
        if last < first:
            return 0, -1
        rect = self._timeline_rect()
        bounded_x = max(rect.left(), min(float(x_value), rect.right()))
        ratio = (bounded_x - rect.left()) / max(1.0, rect.width())
        cells = boundary_for_time_ratio(self._time_map, start_frame, end_frame, ratio,
                                        projection=projection)
        if cells > 0:
            left_frame = projection.frame_at_position(first + cells - 1)
            return left_frame + 1, left_frame
        first_frame = projection.frame_at_position(first)
        left_frame = projection.neighbor(first_frame, -1)
        if left_frame is None:
            return first_frame, first_frame
        return left_frame + 1, left_frame

    def gap_x(self, gap: int) -> float | None:
        """Where a boundary is drawn; ``None`` while it is outside the visible range."""
        start_frame, end_frame = self._effective_visible_range()
        if not self._frame_projection.display_count or not start_frame <= gap <= end_frame + 1:
            return None
        if self._frame_projection.is_filtered and gap > end_frame:
            # Hidden frames may follow the last shown one: its right boundary.
            return self._edge_x(end_frame + 1)
        return self._edge_x(gap)

    def _effective_visible_range(self) -> tuple[int, int]:
        if self._frame_count <= 0:
            return 0, 0
        start_frame = max(0, min(self._visible_start_frame, self._frame_count - 1))
        end_frame = max(start_frame, min(self._visible_end_frame, self._frame_count - 1))
        return start_frame, end_frame

    def _emit_hover(self, frame_index: int) -> None:
        if not self._frame_projection.contains(frame_index):
            return
        self.hovered_frame_changed.emit(frame_index)
        timestamp = self._timestamp_for_frame(frame_index)
        if timestamp is not None:
            self.hovered_timestamp_changed.emit(timestamp)

    @Slot(object)
    def set_interval_selection(self, selection_snapshot: object) -> None:
        display_selections = getattr(selection_snapshot, "display_selections", ())
        active_selection = getattr(selection_snapshot, "active", None)
        active_selection_id = str(getattr(active_selection, "selection_id", "") or "")
        ranges: list[tuple[int, int, bool]] = []
        hit_regions: list[dict[str, object]] = []
        for selection in display_selections:
            interval = getattr(selection, "interval", None)
            if interval is None:
                continue
            start_frame = getattr(interval, "normalized_start_frame", None)
            end_frame = getattr(interval, "normalized_end_frame", None)
            if start_frame is None or end_frame is None:
                continue
            if (
                active_selection_id
                and str(getattr(selection, "selection_id", "") or "") == active_selection_id
            ):
                is_active = True
            else:
                is_active = False
            region = {
                "selection_id": str(getattr(selection, "selection_id", "") or ""),
                "start_frame": int(start_frame),
                "end_frame": int(end_frame),
                "is_draft": bool(getattr(selection, "is_draft", False)),
                "is_active": is_active,
            }
            hit_regions.append(region)
            if is_active:
                continue
            ranges.append(
                (
                    int(start_frame),
                    int(end_frame),
                    bool(getattr(selection, "is_draft", False)),
                )
            )
        self._selection_ranges = ranges
        self._selection_hit_regions = sorted(
            hit_regions,
            key=lambda item: bool(item.get("is_active", False)),
        )
        if self._native_selection_overlay is not None:
            active_interval = getattr(active_selection, "interval", None)
            if active_interval is None:
                self._native_selection_overlay.set_active_interval(None, None, False)
            else:
                self._native_selection_overlay.update_timeline_rect(
                    self._selection_overlay_rect()
                )
                self._native_selection_overlay.set_visible_range(
                    self._visible_start_frame,
                    self._visible_end_frame,
                )
                self._native_selection_overlay.set_active_interval(
                    int(getattr(active_interval, "normalized_start_frame", 0)),
                    int(getattr(active_interval, "normalized_end_frame", 0)),
                    bool(getattr(active_selection, "is_draft", False)),
                )
        self.update()

    def clear_interval_selection(self) -> None:
        self._selection_ranges = []
        self._selection_hit_regions = []
        self._reset_pointer_interaction_state()
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_active_interval(None, None, False)
        self.interval_selection_cleared.emit()
        self.update()

    def _selection_payload_at_position(self, position: QPointF) -> dict[str, object] | None:
        if self._frame_count <= 0:
            return None
        for region in reversed(self._selection_hit_regions):
            if bool(region.get("is_draft", False)):
                continue
            try:
                start_frame = int(region.get("start_frame", 0))
                end_frame = int(region.get("end_frame", 0))
            except (TypeError, ValueError):
                continue
            if self._selection_rect(start_frame, end_frame).contains(position):
                return {
                    "selection_id": str(region.get("selection_id") or ""),
                    "start_frame": min(start_frame, end_frame),
                    "end_frame": max(start_frame, end_frame),
                    "is_draft": False,
                    "is_active": bool(region.get("is_active", False)),
                }
        return None

    # The handles of the active interval lie over the strip a little wider than the interval,
    # so a click on them is a click on the frame under the pointer.
    @Slot(object, object)
    def _on_overlay_clicked(self, global_position: QPointF, modifiers) -> None:
        self._click_frame(self._frame_from_x(self.mapFromGlobal(global_position).x()), modifiers)

    @Slot(object)
    def _on_overlay_context_menu(self, global_position: QPointF) -> None:
        self._request_context_menu(QPointF(self.mapFromGlobal(global_position)), global_position)

    def _click_frame(self, frame_index: int, modifiers) -> None:
        if modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.frames_picked.emit(frame_index, frame_index, modifiers)
        else:
            self.go_to_frame_requested.emit(frame_index)

    def _request_context_menu(self, position: QPointF, global_position: object) -> bool:
        """The menu is about the frame under the pointer, which becomes the current one, or about the
        selection it belongs to."""
        payload = self._selection_payload_at_position(position)
        frame_index = self.frame_at_position(position)
        if frame_index is not None:
            self.go_to_frame_requested.emit(frame_index)
        if payload is not None:
            self.interval_selection_context_menu_requested.emit(payload, global_position)
        elif frame_index is not None:
            self.frame_context_menu_requested.emit(frame_index, global_position)
        return payload is not None or frame_index is not None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if not self._frame_projection.display_count:
            event.ignore()
            return
        if event.button() == Qt.MouseButton.RightButton:
            if self._request_context_menu(event.position(), event.globalPosition()):
                event.accept()
                return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._interaction_mode == self.INTERACTION_EDIT_ACTIVE_SELECTION:
                event.accept()
                return
            frame_index = self._frame_from_x(event.position().x())
            self._pending_left_press = True
            self._press_position = QPointF(event.position())
            self._press_frame = frame_index
            self._press_modifiers = event.modifiers()
            self._pan_origin = (self._visible_start_frame, self._visible_end_frame)
            self.set_interaction_mode(self.INTERACTION_IDLE)
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self._scrub_boundaries = self._on_ruler(event.position())
            if self._scrub_boundaries or event.modifiers() & Qt.KeyboardModifier.AltModifier:
                self._start_scrub(event.position())
            else:
                # Over a thumbnail only a drag may take the visible line.
                # Keep a stationary click available to the frame or mark.
                self._scrub_boundaries = (
                    event.modifiers() == Qt.KeyboardModifier.NoModifier
                    and self._on_insertion_cursor(event.position())
                )
            event.accept()
            return
        super().mousePressEvent(event)

    def _on_ruler(self, position: QPointF) -> bool:
        return False

    def _on_insertion_cursor(self, position: QPointF) -> bool:
        return False

    def _start_scrub(self, position: QPointF) -> None:
        self._pending_left_press = False
        self.set_interaction_mode(self.INTERACTION_SCRUB)
        self._pressed = True
        self.scrubber_pressed.emit()
        self._emit_scrub_target(position.x())

    def _emit_scrub_target(self, x_value: float) -> int:
        if self._scrub_boundaries:
            gap, frame_index = self._gap_from_x(x_value)
            if frame_index >= 0:
                self.insertion_cursor_requested.emit(gap, frame_index)
            return frame_index
        frame_index = self._frame_from_x(x_value)
        self.go_to_frame_requested.emit(frame_index)
        return frame_index

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._frame_projection.display_count:
            event.ignore()
            return
        frame_index = self._frame_from_x(event.position().x())
        # Live hover can seek. A pending click or a boundary drag owns this move.
        if not self._pending_left_press and not self._scrub_boundaries:
            self._emit_hover(frame_index)
        if self._interaction_mode == self.INTERACTION_PAN:
            self._pan_from_position(event.position())
            event.accept()
            return
        if self._pending_left_press:
            if not self._left_press_moved_far_enough(event.position()):
                event.accept()
                return
            if self._scrub_boundaries:
                self._start_scrub(event.position())
                event.accept()
                return
            anchor_frame = self._press_frame if self._press_frame is not None else frame_index
            self._pending_left_press = False
            if self._interaction_tool == "navigation":
                self.set_interaction_mode(self.INTERACTION_PAN)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self._pan_from_position(event.position())
                event.accept()
                return
            self._pressed = True
            self.set_interaction_mode(self.INTERACTION_CREATE_SELECTION)
            self._selection_anchor_frame = anchor_frame
            self._selection_additive = bool(
                self._press_modifiers & Qt.KeyboardModifier.ControlModifier
            )
            self.interval_selection_started.emit(
                anchor_frame,
                self._selection_additive,
            )
            self.interval_selection_preview_changed.emit(
                anchor_frame,
                frame_index,
                self._selection_additive,
            )
            self.update()
            event.accept()
            return
        if (
            self._interaction_mode == self.INTERACTION_CREATE_SELECTION
            and self._selection_anchor_frame is not None
        ):
            self.interval_selection_preview_changed.emit(
                self._selection_anchor_frame,
                frame_index,
                self._selection_additive,
            )
            self.update()
            event.accept()
            return
        if self._interaction_mode == self.INTERACTION_SCRUB and self._pressed:
            self.scrubber_moved.emit(frame_index)
            self._emit_scrub_target(event.position().x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._pending_left_press:
            self._click_frame(self._frame_from_x(event.position().x()), event.modifiers())
            self._reset_pointer_interaction_state()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._interaction_mode == self.INTERACTION_PAN:
            self._pan_from_position(event.position())
            self._reset_pointer_interaction_state()
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._interaction_mode == self.INTERACTION_CREATE_SELECTION
        ):
            frame_index = self._frame_from_x(event.position().x())
            anchor_frame = self._selection_anchor_frame if self._selection_anchor_frame is not None else frame_index
            self.interval_selection_finished.emit(
                anchor_frame,
                frame_index,
                self._selection_additive,
            )
            self._reset_pointer_interaction_state()
            self.update()
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._interaction_mode == self.INTERACTION_SCRUB
            and self._pressed
        ):
            self.scrubber_released.emit()
            self._emit_scrub_target(event.position().x())
            self._reset_pointer_interaction_state()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _pan_from_position(self, position: QPointF) -> None:
        projection = self._frame_projection
        if self._press_position is None or not projection.display_count:
            return
        start, end = self._pan_origin
        start, end = projection.position_of_frame(start), projection.position_of_frame(end)
        span = end - start
        delta = round((self._press_position.x() - position.x()) * max(1, span)
                      / max(1.0, self._timeline_rect().width()))
        new_start = max(0, min(start + delta, projection.display_count - span - 1))
        self.set_visible_range(projection.frame_at_position(new_start), projection.frame_at_position(new_start + span))

    def _left_press_moved_far_enough(self, position: QPointF) -> bool:
        if self._press_position is None:
            return False
        delta = position - self._press_position
        return abs(delta.x()) >= 3.0 or abs(delta.y()) >= 3.0

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.update_timeline_rect(
                self._selection_overlay_rect()
            )


    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            rect = self._timeline_rect()
            if not self._overlay_mode:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self.palette().window())
                painter.drawRoundedRect(rect, 6.0, 6.0)

                painter.setBrush(self.palette().base())
                painter.drawRoundedRect(rect.adjusted(0.0, 3.0, 0.0, -3.0), 4.0, 4.0)

            if self._selection_ranges and self._frame_count > 0:
                for selection_start, selection_end, is_draft in self._selection_ranges:
                    selection_rect = self._selection_rect(selection_start, selection_end)
                    painter.setPen(QPen(QColor("#22c55e"), 1.0))
                    painter.setBrush(
                        QColor(34, 197, 94, 70 if is_draft else 110)
                    )
                    painter.drawRoundedRect(selection_rect, 5.0, 5.0)

            if self._frame_projection.display_count > 0 and not self._overlay_mode:
                start_frame, end_frame = self._effective_visible_range()
                tick_count = min(10, max(2, end_frame - start_frame + 1))
                painter.setPen(QPen(QColor("#475569"), 1.0))
                for tick_index in range(tick_count):
                    ratio = tick_index / max(1, tick_count - 1)
                    tick_x = rect.left() + rect.width() * ratio
                    painter.drawLine(
                        QPointF(tick_x, rect.top() - 4.0),
                        QPointF(tick_x, rect.bottom() + 4.0),
                    )

                if not self._frame_projection.contains(self._current_frame):
                    return
                scrubber_x = self._x_from_frame(self._current_frame)
                painter.setPen(QPen(QColor("#60a5fa"), 2.0))
                painter.drawLine(
                    QPointF(scrubber_x, rect.top() - 8.0),
                    QPointF(scrubber_x, rect.bottom() + 8.0),
                )
                painter.setBrush(QColor("#93c5fd"))
                painter.setPen(QPen(QColor("#bfdbfe"), 1.0))
                painter.drawEllipse(QPointF(scrubber_x, rect.center().y()), 5.0, 5.0)
