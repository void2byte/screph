"""Cooperative presentation helpers for reviewed agent regions."""

from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, QRect, Qt
from shiboken6 import isValid

from application_test_lab.demo_gestures import click_widget, key_stroke,fill_value
from application_test_lab.demo_choices import choose_combo
from application_test_lab.guided_tour.overlay import TourCursor, TourOverlay
from application_test_lab.guided_tour.visibility import (
    PositionedTarget,
    VisibleTarget,
    clipped_rect,
    reveal_target,
)
from ui_common.demo_timing import DemoTiming
from application_test_lab.guided_tour.panel_focus import CapturePanelFocus


class _ScenePointTarget:
    def __init__(self, view, scene_point, host):
        self.view, self.scene_point, self.host = view, QPointF(scene_point), host

    def isVisible(self):
        return self.view.isVisible() and self.view.viewport().rect().contains(
            self.view.mapFromScene(self.scene_point)
        )

    def rect(self):
        return QRect(-5, -5, 11, 11)

    def mapTo(self, parent, point):
        viewport_point = self.view.mapFromScene(self.scene_point)
        return self.view.viewport().mapTo(parent, viewport_point + point)


class DemoPresentation:
    def __init__(self, ex, host):
        self.ex = ex
        self._closed = False
        self.host = host
        self.parameters = ex.parameters
        self.timing = DemoTiming.from_parameters(ex.parameters)
        # These parameters are explicit scenario controls, with their own reason
        # to depart from the shared default. They still honor the chosen speed.
        speed_scale = 100 / ex.parameters.get("speed_percent", 100)
        attention_scale = ex.parameters.get("action_pause_percent", 100) / 100
        overrides = {}
        for parameter, field in (("pointer_move_s", "pointer_move"),
                                 ("feedback_s", "feedback"),
                                 ("animation_ms", "region_reveal"),
                                 ("box_dwell_s", "region_dwell")):
            if parameter in ex.parameters:
                value = ex.parameters[parameter]
                overrides[field] = ((value / 1000 if parameter == "animation_ms" else value)
                                    * speed_scale
                                    * (attention_scale if field in {"feedback", "region_dwell"} else 1))
        if overrides:
            self.timing = self.timing.with_overrides(
                reason="Explicit timing parameters for this presentation", **overrides)
        self.timing = self.timing.for_description_mode(
            show_hints=ex.parameters.get("show_hints", False),
            narration_enabled=ex.parameters.get("narration_enabled", True))
        selector = getattr(ex, "selector", None)
        self._magnifier_manager = getattr(selector, "ui_manager", None)
        self._magnifier_connection = None
        self._owns_magnifier_restore = not getattr(ex, "_owns_demonstration_magnifier", False)
        if self._magnifier_manager is not None:
            if self._owns_magnifier_restore:
                self._original_magnifier = self._magnifier_manager.is_magnifier_visible()
                ex.audit.watch("demonstration_magnifier", self._magnifier_manager.is_magnifier_visible)
            self._magnifier_connection = selector.canvas_controller.source_image_changed.connect(
                self._hide_magnifier)
            self._hide_magnifier()
        self.panel_focus = (CapturePanelFocus(selector, ex.settle, timing=self.timing)
                            if selector is not None and hasattr(selector, "capture_dock") else None)
        self.overlay = TourOverlay(host, max_width=380)
        self.overlay.set_hints_enabled(ex.parameters.get("show_hints", False))
        self.cursor = TourCursor(host, active_clock=getattr(ex, "clock", None), timing=self.timing)
        self.overlay.pause_button.hide()
        self.overlay.narration.hide()
        self.overlay.status.hide()
        self.overlay.badge.setText(QCoreApplication.translate("TourOverlay", "Демонстрация агента"))
        self.cursor.position_changed.connect(self.overlay.follow_cursor)
        self.overlay.cancel_requested.connect(ex.cancel)
        ex.defer(self.close)

    def set_host(self, host):
        self.host = host
        self.overlay.set_host(host)
        self.cursor.set_host(host)

    def _hide_magnifier(self, *_):
        self._magnifier_manager.toggle_magnifier(False, persist=False)

    def present(self, title, text):
        step = {"id": "AI", "title": str(title), "on_screen": str(text)}
        self.overlay.present(step, str(text))

    def avoid(self, widget):
        self.overlay.avoid(widget.rect().translated(widget.mapTo(self.host, QPoint())))

    def _settle(self, seconds):
        return self.ex.settle(seconds)

    def _click_widget(self, widget, *, position=None,
                      modifiers=Qt.KeyboardModifier.NoModifier, feedback=True):
        yield from self.click(widget, position=position, modifiers=modifiers, feedback=feedback)

    def key(self, widget, key, *, modifiers=Qt.KeyboardModifier.NoModifier):
        yield from key_stroke(self, widget, key, modifiers=modifiers)

    def fill(self,widget,value,*,explain=False):
        yield from fill_value(self,widget,value,explain=explain)

    def point(self, widget, *, position=None, allow_disabled=False):
        from ..demo_timing import emit_timing
        target_widget = PositionedTarget(widget, position) if position is not None else widget
        yield from reveal_target(self, target_widget, allow_disabled=allow_disabled)
        if not widget.isVisible() or (not allow_disabled and not widget.isEnabled()):
            raise RuntimeError("Presentation target is hidden or disabled")
        rectangle = clipped_rect(target_widget, self.host, allow_disabled=allow_disabled)
        if rectangle.isEmpty():
            raise RuntimeError("Presentation target is outside the visible host")
        self.overlay.avoid(rectangle.translated(widget.mapTo(self.host, QPoint())))
        seconds = self.timing.pointer_move
        target = widget.objectName() or type(widget).__name__
        travel_s = self.cursor.point(
            lambda: VisibleTarget(target_widget, self.host, allow_disabled=allow_disabled),
            round(seconds * 1000),
            reduced_motion=self.ex.parameters.get("reduced_motion", False),
            adaptive=True,
        ) / 1000
        emit_timing(self.ex, "pointer_start", target=target, enabled=widget.isEnabled(),
                    planned_s=round(travel_s, 3))
        yield self.ex.settle(travel_s)
        self.cursor.finish_point()
        emit_timing(self.ex, "pointer_end", target=target, enabled=widget.isEnabled())

    def click(self, widget, *, position=None,
              modifiers=Qt.KeyboardModifier.NoModifier, after_click=None, feedback=True):
        move = (self.point if position is None else
                lambda target: self.point(target, position=position))
        yield from click_widget(self, widget, move=move, position=position,
                                modifiers=modifiers, after_click=after_click, feedback=feedback)

    def choose(self, widget, value, *, role=Qt.ItemDataRole.UserRole, index=None):
        yield from choose_combo(self, widget, value, move=self.point, role=role, index=index)

    def processing_method(self, panel, key):
        from ..processing_choices import choose_method
        yield from choose_method(self, panel, key, move=self.point)

    def processing_view(self, panel, key):
        from ..processing_choices import choose_view
        yield from choose_view(self, panel, key, move=self.point)

    def reveal(self, review, index, label=""):
        from ..demo_timing import emit_timing
        region = review.regions[index]
        bounds = region.bounds
        start_target = _ScenePointTarget(
            review,
            QPointF(bounds.left, bounds.top),
            self.host,
        )
        self.avoid(review)
        pointer_seconds = self.timing.pointer_move
        travel_s = self.cursor.point(
            lambda: start_target,
            round(pointer_seconds * 1000),
            reduced_motion=self.ex.parameters.get("reduced_motion", False),
            adaptive=True,
        ) / 1000
        emit_timing(self.ex, "pointer_start", target="review-region", region=index,
                    planned_s=round(travel_s, 3))
        yield self.ex.settle(travel_s)
        emit_timing(self.ex, "pointer_end", target="review-region", region=index)
        duration = round(self.timing.region_reveal * 1000)
        emit_timing(self.ex, "region_reveal_start", region=index, planned_s=round(duration / 1000, 3))
        self.cursor.trace(
            lambda progress: _ScenePointTarget(
                review, QPointF(bounds.left + bounds.width * progress,
                                bounds.top + bounds.height * progress), self.host),
            duration,
            on_progress=lambda progress: review.reveal_region(index, progress, label=label),
            reduced_motion=self.ex.parameters.get("reduced_motion", False),
        )
        try:
            yield self.ex.wait(lambda: not self.cursor.tracing, "Cursor finished drawing the object", duration / 1000 + 5)
            if self.cursor.trace_error:
                raise RuntimeError(self.cursor.trace_error)
        finally:
            if self.cursor.tracing:
                self.cursor.stop()
        emit_timing(self.ex, "region_reveal_end", region=index)
        yield self.ex.settle(self.timing.region_dwell)

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._magnifier_connection is not None:
            QObject.disconnect(self._magnifier_connection)
            self._magnifier_connection = None
        if self._magnifier_manager is not None and self._owns_magnifier_restore:
            self._magnifier_manager.toggle_magnifier(self._original_magnifier, persist=False)
        if self.panel_focus is not None:
            self.panel_focus.close()
        if hasattr(self.ex, "demo_narration"):
            self.ex.demo_narration.stop()
        if isValid(self.cursor):
            self.cursor.stop()
            self.cursor.deleteLater()
        if isValid(self.overlay):
            self.overlay.dispose()
