"""Qt event adapter for the Canvas local input state machine."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from screen_selector.selector.ui.canvas.interaction.input_state import (
    CanvasInputAction,
    CanvasInputCursor,
    CanvasInputPoint,
    CanvasInputStateMachine,
    CanvasInputStateSnapshot,
    CanvasPointerButton,
)


class CanvasInputAdapter:
    """Translate Qt events and execute decisions against a Canvas host protocol."""

    def __init__(self, host: object) -> None:
        self._host = host
        self._state = CanvasInputStateMachine()
        self.contour_keyboard_enabled = False

    def state_snapshot(self) -> CanvasInputStateSnapshot:
        return self._state.snapshot()

    def profile_line(self) -> tuple[QPointF, QPointF] | None:
        line = self._state.snapshot().profile_line
        if line is None:
            return None
        return (
            QPointF(line[0].x, line[0].y),
            QPointF(line[1].x, line[1].y),
        )

    def set_profile_line_mode(self, enabled: bool) -> None:
        self._apply_cursor(self._state.set_profile_line_mode(enabled))

    def set_profile_line(
        self,
        line: tuple[QPointF, QPointF] | None,
    ) -> None:
        normalized = None
        if line is not None:
            normalized = (
                self._input_point(line[0]),
                self._input_point(line[1]),
            )
        self._state.set_profile_line(normalized)

    def mouse_press(self, event, *, on_margin: bool = False) -> None:
        host = self._host
        host.setFocus(Qt.FocusReason.MouseFocusReason)
        host.interaction_started.emit()
        canvas_qpoint = host.map_widget_to_canvas(event.position())
        button = self._pointer_button(event.button())
        component_region = (
            host.view_aid_region_at("component_evidence", canvas_qpoint)
            if button is CanvasPointerButton.LEFT
            else None
        )
        temporal_region = (
            host.view_aid_region_at("temporal_cv", canvas_qpoint)
            if button is CanvasPointerButton.LEFT
            else None
        )
        transition = self._state.press(
            button=button,
            global_point=self._input_point(event.globalPosition()),
            canvas_point=self._input_point(canvas_qpoint),
            read_only=bool(host.projection_read_only),
            component_overlay_hit=component_region is not None,
            temporal_overlay_hit=temporal_region is not None,
            on_margin=on_margin,
        )
        self._apply_cursor(transition.cursor)
        if transition.action is CanvasInputAction.COMPONENT_OVERLAY_CLICKED:
            if component_region is None:
                raise RuntimeError("Canvas component hit transition lost its region.")
            host.component_evidence_overlay_clicked.emit(
                str(component_region.get("evidence_id") or ""),
                component_region,
            )
        elif transition.action is CanvasInputAction.TEMPORAL_OVERLAY_CLICKED:
            if temporal_region is None:
                raise RuntimeError("Canvas temporal hit transition lost its region.")
            host.temporal_overlay_clicked.emit(
                str(temporal_region.get("track_id") or ""),
                temporal_region,
            )
        elif transition.action is CanvasInputAction.PROFILE_STARTED:
            point = transition.profile_point
            if point is None:
                raise RuntimeError("Canvas profile start transition lost its point.")
            host.profile_line_started.emit(QPointF(point.x, point.y))
            host.update()
        elif transition.action is CanvasInputAction.FORWARD:
            host.mouse_press_signal.emit(event)
            return
        event.accept()

    def mouse_move(self, event) -> bool:
        host = self._host
        canvas_point = self._event_canvas_input_point(event)
        host.set_cursor_guides_global_point(QPointF(event.globalPosition()))
        host.inspection_pointer_signal.emit(event)
        host.viewport_pointer_moved.emit(event)
        transition = self._state.move(
            global_point=self._input_point(event.globalPosition()),
            canvas_point=canvas_point,
            read_only=bool(host.projection_read_only),
        )
        self._apply_cursor(transition.cursor)
        if transition.action is CanvasInputAction.PAN_MOVED:
            delta = transition.pan_delta
            if delta is None:
                raise RuntimeError("Canvas pan transition lost its delta.")
            host.pan_delta_signal.emit(QPointF(delta.x, delta.y))
        elif transition.action is CanvasInputAction.PROFILE_CHANGED:
            point = transition.profile_point
            if point is None:
                raise RuntimeError("Canvas profile transition lost its point.")
            host.profile_line_changed.emit(QPointF(point.x, point.y))
            host.update()
        elif transition.action is CanvasInputAction.FORWARD:
            host.mouse_move_signal.emit(event)
            return False
        event.accept()
        return True

    def mouse_release(self, event) -> bool:
        host = self._host
        transition = self._state.release(
            button=self._pointer_button(event.button()),
            canvas_point=self._event_canvas_input_point(event),
            read_only=bool(host.projection_read_only),
        )
        self._apply_cursor(transition.cursor)
        if transition.action is CanvasInputAction.PROFILE_FINISHED:
            point = transition.profile_point
            if point is None:
                raise RuntimeError("Canvas profile finish transition lost its point.")
            host.profile_line_finished.emit(QPointF(point.x, point.y))
            host.update()
        elif transition.action is CanvasInputAction.FORWARD:
            host.mouse_release_signal.emit(event)
            return False
        event.accept()
        return True

    def key_press(self, event) -> bool:
        if event.key() == Qt.Key.Key_Space:
            transition = self._state.press_space(auto_repeat=event.isAutoRepeat())
            if transition.handled:
                self._apply_cursor(transition.cursor)
                event.accept()
                return True
        event.ignore()
        self._host.frame_key_signal.emit(event)
        return event.isAccepted()

    def key_release(self, event) -> bool:
        if event.key() != Qt.Key.Key_Space:
            event.ignore()
            self._host.frame_key_signal.emit(event)
            return event.isAccepted()
        transition = self._state.release_space(auto_repeat=event.isAutoRepeat())
        if not transition.handled:
            return False
        self._apply_cursor(transition.cursor)
        event.accept()
        return True

    def focus_lost(self) -> None:
        transition = self._state.focus_lost()
        self._apply_cursor(transition.cursor)
        self._host.interaction_focus_lost.emit()

    def double_click(self, event) -> bool:
        transition = self._state.double_click(
            read_only=bool(self._host.projection_read_only),
        )
        if transition.handled:
            event.accept()
            return True
        self._host.canvas_double_click_signal.emit(event)
        return False

    @staticmethod
    def _input_point(point) -> CanvasInputPoint:
        return CanvasInputPoint(float(point.x()), float(point.y()))

    def _event_canvas_input_point(self, event) -> CanvasInputPoint:
        point = self._host.map_widget_to_canvas(event.position())
        return self._input_point(point)

    @staticmethod
    def _pointer_button(button) -> CanvasPointerButton:
        if button == Qt.MouseButton.LeftButton:
            return CanvasPointerButton.LEFT
        if button == Qt.MouseButton.MiddleButton:
            return CanvasPointerButton.MIDDLE
        if button == Qt.MouseButton.NoButton:
            return CanvasPointerButton.NONE
        return CanvasPointerButton.OTHER

    def _apply_cursor(self, cursor: CanvasInputCursor) -> None:
        cursor_shape = {
            CanvasInputCursor.DEFAULT: None,
            CanvasInputCursor.OPEN_HAND: Qt.CursorShape.OpenHandCursor,
            CanvasInputCursor.CLOSED_HAND: Qt.CursorShape.ClosedHandCursor,
            CanvasInputCursor.CROSSHAIR: Qt.CursorShape.CrossCursor,
        }[cursor]
        self._host.set_input_cursor_override(cursor_shape)
