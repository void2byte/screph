from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QMouseEvent, QPaintEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .selection_native_overlay import TimelineSelectionNativeOverlay
from .state import frame_to_timestamp_ms, visible_window_size


class TimelineCanvas(QWidget):
    INTERACTION_IDLE = "idle"
    INTERACTION_SCRUB = "scrub"
    INTERACTION_CREATE_SELECTION = "create_selection"
    INTERACTION_EDIT_ACTIVE_SELECTION = "edit_active_selection"

    hovered_frame_changed = Signal(int)
    hovered_timestamp_changed = Signal(int)
    scrubber_pressed = Signal()
    scrubber_released = Signal()
    scrubber_moved = Signal(int)
    visible_range_changed = Signal(int, int)
    go_to_frame_requested = Signal(int)
    interval_selection_started = Signal(int, bool)
    interval_selection_preview_changed = Signal(int, int, bool)
    interval_selection_finished = Signal(int, int, bool)
    active_interval_region_preview_changed = Signal(int, int)
    active_interval_region_finished = Signal(int, int)
    interval_selection_cleared = Signal()
    interaction_mode_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._frame_count = 0
        self._frame_rate = 0.0
        self._current_frame = 0
        self._zoom_level = 1.0
        self._visible_start_frame = 0
        self._visible_end_frame = 0
        self._pressed = False
        self._selection_anchor_frame: int | None = None
        self._selection_additive = False
        self._selection_ranges: list[tuple[int, int, bool]] = []
        self._selection_backend_name = "pyqtgraph"
        self._native_selection_overlay: TimelineSelectionNativeOverlay | None = None
        self._interaction_mode = self.INTERACTION_IDLE
        self.setMinimumHeight(48)
        self.setMouseTracking(True)

    def sizeHint(self) -> QSize:
        return QSize(320, 56)

    @property
    def interaction_mode(self) -> str:
        return self._interaction_mode

    @Slot(str)
    def set_interaction_mode(self, mode: str) -> None:
        normalized = str(mode or self.INTERACTION_IDLE).strip().lower()
        if normalized not in {
            self.INTERACTION_IDLE,
            self.INTERACTION_SCRUB,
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
        self._selection_anchor_frame = None
        self._selection_additive = False
        self.set_interaction_mode(self.INTERACTION_IDLE)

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
            self._native_selection_overlay.region_preview_changed.connect(
                self.active_interval_region_preview_changed.emit
            )
            self._native_selection_overlay.region_change_finished.connect(
                self.active_interval_region_finished.emit
            )
        self._native_selection_overlay.update_timeline_rect(
            self._selection_overlay_rect()
        )
        self._native_selection_overlay.set_frame_count(self._frame_count)
        self._native_selection_overlay.set_visible_range(
            self._visible_start_frame,
            self._visible_end_frame,
        )

    @Slot(int)
    def set_frame_count(self, frame_count: int) -> None:
        self._frame_count = max(0, int(frame_count))
        self._current_frame = min(self._current_frame, max(0, self._frame_count - 1))
        self._recalculate_visible_range()
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_frame_count(self._frame_count)
        self.update()

    @Slot(float)
    def set_frame_rate(self, frame_rate: float) -> None:
        self._frame_rate = max(0.0, float(frame_rate))
        self.update()

    @Slot(int)
    def set_current_frame(self, frame_index: int) -> None:
        if self._frame_count <= 0:
            self._current_frame = 0
        else:
            self._current_frame = max(0, min(int(frame_index), self._frame_count - 1))
        self._recalculate_visible_range()
        self.update()

    @Slot(float)
    def set_zoom_level(self, zoom_level: float) -> None:
        self._zoom_level = max(0.25, float(zoom_level))
        self._recalculate_visible_range()
        self.update()

    @Slot(int, int)
    def set_visible_range(self, start_frame: int, end_frame: int) -> None:
        if self._frame_count <= 0:
            new_start = 0
            new_end = 0
        else:
            start_value = max(0, min(int(start_frame), self._frame_count - 1))
            end_value = max(start_value, min(int(end_frame), self._frame_count - 1))
            new_start = start_value
            new_end = end_value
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
        if self._frame_count <= 0:
            new_start = 0
            new_end = 0
        else:
            window_size = visible_window_size(self._frame_count, self._zoom_level)
            half_window = window_size // 2
            new_start = max(0, self._current_frame - half_window)
            new_end = min(self._frame_count - 1, new_start + window_size - 1)
            new_start = max(0, new_end - window_size + 1)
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
        return QRectF(
            12.0,
            self.height() / 2.0 - 6.0,
            max(24.0, self.width() - 24.0),
            12.0,
        )

    def _selection_overlay_rect(self) -> QRectF:
        rect = self._timeline_rect()
        return rect.adjusted(0.0, -3.0, 0.0, 3.0)

    def _frame_from_x(self, x_value: float) -> int:
        if self._frame_count <= 1:
            return 0
        rect = self._timeline_rect()
        bounded_x = max(rect.left(), min(float(x_value), rect.right()))
        ratio = (bounded_x - rect.left()) / max(1.0, rect.width())
        start_frame, end_frame = self._effective_visible_range()
        visible_span = max(1, end_frame - start_frame)
        frame_index = start_frame + int(round(ratio * visible_span))
        return max(0, min(frame_index, self._frame_count - 1))

    def _x_from_frame(self, frame_index: int) -> float:
        rect = self._timeline_rect()
        start_frame, end_frame = self._effective_visible_range()
        if self._frame_count <= 1 or end_frame <= start_frame:
            return rect.left()
        ratio = max(
            0.0,
            min(float(frame_index - start_frame) / float(end_frame - start_frame), 1.0),
        )
        return rect.left() + rect.width() * ratio

    def _effective_visible_range(self) -> tuple[int, int]:
        if self._frame_count <= 0:
            return 0, 0
        start_frame = max(0, min(self._visible_start_frame, self._frame_count - 1))
        end_frame = max(start_frame, min(self._visible_end_frame, self._frame_count - 1))
        return start_frame, end_frame

    def _emit_hover(self, frame_index: int) -> None:
        self.hovered_frame_changed.emit(frame_index)
        self.hovered_timestamp_changed.emit(
            frame_to_timestamp_ms(frame_index, self._frame_rate)
        )

    @Slot(object)
    def set_interval_selection(self, selection_snapshot: object) -> None:
        display_selections = getattr(selection_snapshot, "display_selections", ())
        active_selection = getattr(selection_snapshot, "active", None)
        active_selection_id = str(getattr(active_selection, "selection_id", "") or "")
        ranges: list[tuple[int, int, bool]] = []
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
                continue
            ranges.append(
                (
                    int(start_frame),
                    int(end_frame),
                    bool(getattr(selection, "is_draft", False)),
                )
            )
        self._selection_ranges = ranges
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
        self._reset_pointer_interaction_state()
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.set_active_interval(None, None, False)
        self.interval_selection_cleared.emit()
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._interaction_mode == self.INTERACTION_EDIT_ACTIVE_SELECTION:
                event.accept()
                return
            frame_index = self._frame_from_x(event.position().x())
            if bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self.set_interaction_mode(self.INTERACTION_CREATE_SELECTION)
                self._selection_anchor_frame = frame_index
                self._selection_additive = bool(
                    event.modifiers() & Qt.KeyboardModifier.ControlModifier
                )
                self.interval_selection_started.emit(
                    frame_index,
                    self._selection_additive,
                )
                self.interval_selection_preview_changed.emit(
                    frame_index,
                    frame_index,
                    self._selection_additive,
                )
                self.update()
                event.accept()
                return
            self._pressed = True
            self.set_interaction_mode(self.INTERACTION_SCRUB)
            self.scrubber_pressed.emit()
            self.scrubber_moved.emit(frame_index)
            self.go_to_frame_requested.emit(frame_index)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        frame_index = self._frame_from_x(event.position().x())
        self._emit_hover(frame_index)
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
            self.go_to_frame_requested.emit(frame_index)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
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
            frame_index = self._frame_from_x(event.position().x())
            self.scrubber_released.emit()
            self.go_to_frame_requested.emit(frame_index)
            self._reset_pointer_interaction_state()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._native_selection_overlay is not None:
            self._native_selection_overlay.update_timeline_rect(
                self._selection_overlay_rect()
            )


    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = self._timeline_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#1f2937"))
        painter.drawRoundedRect(rect, 6.0, 6.0)

        painter.setBrush(QColor("#334155"))
        painter.drawRoundedRect(rect.adjusted(0.0, 3.0, 0.0, -3.0), 4.0, 4.0)

        if self._selection_ranges and self._frame_count > 0:
            for selection_start, selection_end, is_draft in self._selection_ranges:
                selection_left = self._x_from_frame(selection_start)
                selection_right = self._x_from_frame(selection_end)
                selection_rect = QRectF(
                    min(selection_left, selection_right),
                    rect.top() - 3.0,
                    max(6.0, abs(selection_right - selection_left) + 6.0),
                    rect.height() + 6.0,
                )
                painter.setPen(QPen(QColor("#22c55e"), 1.0))
                painter.setBrush(
                    QColor(34, 197, 94, 70 if is_draft else 110)
                )
                painter.drawRoundedRect(selection_rect, 5.0, 5.0)

        if self._frame_count > 0:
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

            scrubber_x = self._x_from_frame(self._current_frame)
            painter.setPen(QPen(QColor("#60a5fa"), 2.0))
            painter.drawLine(
                QPointF(scrubber_x, rect.top() - 8.0),
                QPointF(scrubber_x, rect.bottom() + 8.0),
            )
            painter.setBrush(QColor("#93c5fd"))
            painter.setPen(QPen(QColor("#bfdbfe"), 1.0))
            painter.drawEllipse(QPointF(scrubber_x, rect.center().y()), 5.0, 5.0)
