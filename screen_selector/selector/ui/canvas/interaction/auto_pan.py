from __future__ import annotations

import logging
from dataclasses import dataclass

from PySide6.QtCore import QObject, QPointF, QTimer, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication

from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _SyntheticMouseMoveEvent:
    _position: QPointF
    _buttons: object
    _modifiers: object
    _global_position: QPointF

    def position(self) -> QPointF:
        return QPointF(self._position)

    def buttons(self):
        return self._buttons

    def button(self):
        return Qt.MouseButton.NoButton

    def modifiers(self):
        return self._modifiers

    def globalPosition(self) -> QPointF:
        return QPointF(self._global_position)


class SelectionAutoPanController(QObject):
    """Auto-scroll the selector canvas while a drag operation is near the viewport edge."""

    EDGE_ZONE_PX = 48
    TIMER_INTERVAL_MS = 16
    MIN_STEP_PX = 2
    MAX_STEP_PX = 24

    def __init__(self, canvas_controller, parent=None):
        super().__init__(parent)
        self._canvas_controller = canvas_controller
        self._timer = QTimer(self)
        self._timer.setInterval(self.TIMER_INTERVAL_MS)
        self._timer.timeout.connect(self._on_timeout)
        self._last_modifiers = Qt.KeyboardModifier.NoModifier
        self._reported_unavailable = False
        self._interaction_revision = -1

    def update_from_mouse_move(self, event) -> None:
        self._last_modifiers = self._event_modifiers(event)
        if not self._should_run_for_event(event):
            self.stop()
            return
        step = self._scroll_step_for_event(event)
        if step.isNull():
            self.stop()
            return
        if not self._timer.isActive():
            self._interaction_revision = self._current_interaction_revision()
            self._timer.start()

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()

    def _on_timeout(self) -> None:
        if self._interaction_revision != self._current_interaction_revision():
            self.stop()
            return
        if not self._drag_active() or not self._left_mouse_button_down():
            self.stop()
            return
        event = self._synthetic_event_from_cursor()
        if event is None or not self._enabled():
            self.stop()
            return
        step = self._scroll_step_for_event(event)
        if step.isNull():
            self.stop()
            return
        if not self._scroll_by(step):
            self.stop()
            return
        self._dispatch_synthetic_drag_move()

    def _should_run_for_event(self, event) -> bool:
        return (
            self._enabled()
            and self._left_button_in_event(event)
            and self._drag_active()
        )

    def _enabled(self) -> bool:
        try:
            return geometry_settings_for_controller(
                self._canvas_controller
            ).auto_pan_enabled()
        except Exception:
            logger.exception(
                "SelectionAutoPanController: failed to read auto-pan setting."
            )
            return False

    def _speed_factor(self) -> float:
        try:
            return geometry_settings_for_controller(
                self._canvas_controller
            ).auto_pan_speed_factor()
        except Exception:
            logger.exception(
                "SelectionAutoPanController: failed to read auto-pan speed."
            )
            return 1.0

    def _left_button_in_event(self, event) -> bool:
        try:
            return bool(event.buttons() & Qt.MouseButton.LeftButton)
        except Exception:
            logger.exception(
                "SelectionAutoPanController: mouse event has no buttons()."
            )
            return False

    def _left_mouse_button_down(self) -> bool:
        try:
            return bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)
        except Exception:
            logger.exception(
                "SelectionAutoPanController: cannot read global mouse button state."
            )
            return False

    def _event_modifiers(self, event):
        try:
            return event.modifiers()
        except Exception:
            return Qt.KeyboardModifier.NoModifier

    def _drag_active(self) -> bool:
        return (
            getattr(self._canvas_controller, "_selection_translation", None) is not None
            or getattr(self._canvas_controller, "_universal_resize_target", None)
            is not None
            or self._element_drag_active()
            or self._feature_drag_active()
        )

    def _element_drag_active(self) -> bool:
        element = getattr(self._canvas_controller, "element_controller", None)
        if element is None:
            return False
        return any(
            bool(getattr(element, name, False))
            for name in (
                "is_creating_element",
                "is_creating_lasso",
            )
        )

    def _feature_drag_active(self) -> bool:
        feature = getattr(self._canvas_controller, "feature_controller", None)
        if feature is None:
            return False
        return any(
            bool(getattr(feature, name, False))
            for name in (
                "is_creating_feature",
                "is_creating_lasso",
            )
        )

    def _scroll_step_for_event(self, event) -> QPointF:
        scroll_area = self._scroll_area()
        view = getattr(self._canvas_controller, "view", None)
        if scroll_area is None or view is None:
            self._report_unavailable_once("scroll_area_or_view_missing")
            return QPointF(0.0, 0.0)
        viewport = scroll_area.viewport()
        if viewport is None or viewport.width() <= 0 or viewport.height() <= 0:
            self._report_unavailable_once("viewport_unavailable")
            return QPointF(0.0, 0.0)

        viewport_pos = view.mapTo(viewport, event.position().toPoint())
        width = int(viewport.width())
        height = int(viewport.height())
        zone = min(self.EDGE_ZONE_PX, max(12, min(width, height) // 3))

        dx = self._axis_step(
            float(viewport_pos.x()),
            float(width),
            zone,
            scroll_area.horizontalScrollBar(),
        )
        dy = self._axis_step(
            float(viewport_pos.y()),
            float(height),
            zone,
            scroll_area.verticalScrollBar(),
        )
        return QPointF(dx, dy)

    def _axis_step(self, pos: float, length: float, zone: int, scrollbar) -> int:
        if pos < zone:
            step = -self._step_for_pressure((zone - pos) / zone)
        elif pos > length - zone:
            step = self._step_for_pressure((pos - (length - zone)) / zone)
        else:
            return 0

        if step < 0 and scrollbar.value() <= scrollbar.minimum():
            return 0
        if step > 0 and scrollbar.value() >= scrollbar.maximum():
            return 0
        return step

    def _step_for_pressure(self, pressure: float) -> int:
        clamped = max(0.0, min(1.0, float(pressure)))
        base = self.MIN_STEP_PX + (self.MAX_STEP_PX - self.MIN_STEP_PX) * (
            clamped**1.35
        )
        return max(1, int(round(base * self._speed_factor())))

    def _scroll_by(self, step: QPointF) -> bool:
        scroll_area = self._scroll_area()
        if scroll_area is None:
            self._report_unavailable_once("scroll_area_missing_on_scroll")
            return False
        hbar = scroll_area.horizontalScrollBar()
        vbar = scroll_area.verticalScrollBar()
        old_h = int(hbar.value())
        old_v = int(vbar.value())
        hbar.setValue(old_h + int(round(step.x())))
        vbar.setValue(old_v + int(round(step.y())))
        return old_h != int(hbar.value()) or old_v != int(vbar.value())

    def _dispatch_synthetic_drag_move(self) -> None:
        event = self._synthetic_event_from_cursor()
        if event is None:
            return
        controller = self._canvas_controller
        view = getattr(controller, "view", None)
        if view is not None:
            controller.current_mouse_pos = view.map_widget_to_canvas(event.position())
        if getattr(controller, "_selection_translation", None) is not None:
            from screen_selector.selector.ui.canvas.interaction.frames.translation import (
                update_selection_translation,
            )

            update_selection_translation(controller, controller.current_mouse_pos)
            return
        mode = getattr(controller, "mode", None)
        if getattr(controller, "_universal_resize_target", None) is not None:
            from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
                update_resize,
            )

            update_resize(controller, event)
            return
        if self._feature_drag_active():
            feature = getattr(controller, "feature_controller", None)
            if feature is not None:
                feature.handle_mouse_move(event, mode)
                return
        if self._element_drag_active():
            element = getattr(controller, "element_controller", None)
            if element is not None:
                element.handle_mouse_move(event, mode)

    def _synthetic_event_from_cursor(self) -> _SyntheticMouseMoveEvent | None:
        view = getattr(self._canvas_controller, "view", None)
        if view is None:
            self._report_unavailable_once("view_missing_for_synthetic_event")
            return None
        global_pos = QCursor.pos()
        widget_pos = view.mapFromGlobal(global_pos)
        return _SyntheticMouseMoveEvent(
            QPointF(widget_pos),
            Qt.MouseButton.LeftButton,
            self._last_modifiers,
            QPointF(global_pos),
        )

    def _scroll_area(self):
        main_window = getattr(self._canvas_controller, "main_window_logic", None)
        return getattr(main_window, "active_scroll_area", None) or getattr(
            main_window,
            "scroll_area",
            None,
        )

    def _current_interaction_revision(self) -> int:
        context = getattr(self._canvas_controller, "interaction_context", None)
        return int(getattr(context, "interaction_revision", 0))

    def _report_unavailable_once(self, reason: str) -> None:
        if self._reported_unavailable:
            return
        self._reported_unavailable = True
        message = (
            "SelectionAutoPanController: canvas auto-pan is enabled but "
            f"cannot run because {reason}."
        )
        logger.error(message)
        updater = getattr(
            getattr(self._canvas_controller, "main_window_logic", None),
            "update_status_bar",
            None,
        )
        if callable(updater):
            updater(message)
