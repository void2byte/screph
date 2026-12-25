from PySide6.QtCore import QCoreApplication, QPoint, QPointF

from screen_selector.selector.application.canvas.workspace.viewport_update import (
    canvas_viewport_update, place_canvas_point_at_viewport_position,
)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.ui.zoom.smooth_wheel import SmoothWheelZoom


class ViewTransformController:
    def __init__(
        self,
        main_window,
        canvas_view,
        scroll_area,
        zoom_manager,
    ):
        self.main_window = main_window
        self.canvas_view = canvas_view
        self.scroll_area = scroll_area
        self.zoom_manager = zoom_manager
        self.smooth_wheel = SmoothWheelZoom()
        # Called for every explicit camera command (Fit, 100 %, the zoom buttons, focus on an
        # object), also when it changes nothing. A repeated Fit publishes the same view state
        # as a new image does, so the project map could not tell that the user asked for the
        # image and stayed in its overview.
        self.camera_commanded: list = []

    def _commanded(self) -> None:
        for listener in tuple(self.camera_commanded):
            listener()

    def bind_view(self, canvas_view, scroll_area) -> None:
        """Route subsequent zoom/pan commands to the active canvas pane."""

        if canvas_view is None or scroll_area is None:
            raise ValueError("canvas_view and scroll_area are required")
        self.smooth_wheel.stop()
        self.canvas_view = canvas_view
        self.scroll_area = scroll_area

    def zoom_in(self) -> float:
        self._commanded()
        return self.apply_zoom_at_viewport_center(
            CANVAS_ZOOM.step(self.canvas_view.scale_factor, 1)
        )

    def zoom_out(self) -> float:
        self._commanded()
        return self.apply_zoom_at_viewport_center(
            CANVAS_ZOOM.step(self.canvas_view.scale_factor, -1)
        )

    def reset_zoom(self) -> float:
        self._commanded()
        return self.apply_zoom_at_viewport_center(CANVAS_ZOOM.default)

    def fit_to_viewport(self):
        self._commanded()
        self.smooth_wheel.stop()
        try:
            scale = self.zoom_manager.fit_to_viewport(
                self.canvas_view,
                self.scroll_area,
            )
        except RuntimeError:
            self.main_window.update_status_bar(
                QCoreApplication.translate(
                    "ViewTransformController",
                    "Невозможно вписать изображение: источник недоступен.",
                )
            )
            return None
        return scale

    def focus_canvas_bounds(self, bounds):
        self._commanded()
        self.smooth_wheel.stop()
        try:
            scale = self.zoom_manager.fit_bounds_to_viewport(
                self.canvas_view,
                self.scroll_area,
                bounds,
            )
        except (RuntimeError, ValueError) as error:
            self.main_window.update_status_bar(
                QCoreApplication.translate(
                    "ViewTransformController",
                    "Невозможно сфокусироваться на объекте: {error}",
                ).format(error=str(error))
            )
            return
        self.main_window.update_status_bar(
            QCoreApplication.translate(
                "ViewTransformController",
                "Объект в фокусе. Масштаб: {scale}x",
            ).format(scale=f"{scale:.2f}")
        )

    def zoom_in_at(self, widget_pos: QPointF) -> float:
        self.smooth_wheel.stop()
        new_scale = self.zoom_manager.zoom_in_at(
            self.canvas_view, self.scroll_area, widget_pos
        )
        return new_scale

    def zoom_out_at(self, widget_pos: QPointF) -> float:
        self.smooth_wheel.stop()
        new_scale = self.zoom_manager.zoom_out_at(
            self.canvas_view, self.scroll_area, widget_pos
        )
        return new_scale

    def smooth_wheel_zoom_at(self, widget_pos: QPointF, angle_delta: float, pixel_delta: float = 0.0) -> float:
        """A wheel turn from the user: eased one-level steps, touchpads at once."""
        view, area = self.canvas_view, self.scroll_area
        viewport = area.viewport()
        origin = QPointF(view.mapTo(viewport, QPoint(0, 0)))
        pointer = QPointF(widget_pos)
        # Fix the image point once per turn (on the margin: the nearest image point)
        # and put it back at the same viewport point on every frame: no rounding drift.
        pasteboard = getattr(view, "pasteboard", None)
        held = pasteboard.pointer_anchor(pointer) if pasteboard is not None else pointer
        anchor_canvas = view.map_widget_to_canvas(held)
        anchor = origin + held
        pointer_in_viewport = origin + pointer

        def apply(scale: float, anchor_in_viewport: QPointF) -> None:
            if view is not self.canvas_view:
                return
            with canvas_viewport_update(view):
                view.set_scale_factor(CANVAS_ZOOM.clamp(scale))
                place_canvas_point_at_viewport_position(view, area, anchor_canvas, anchor_in_viewport)
                if pasteboard is not None:
                    pasteboard.pull_toward_pointer(pointer_in_viewport)

        target = self.smooth_wheel.turn(view.scale_factor, angle_delta, anchor, apply, pixel_delta=pixel_delta)
        return target

    def wheel_zoom_at(self, widget_pos: QPointF, angle_delta: float) -> float:
        self.smooth_wheel.stop()
        new_scale = self.zoom_manager.wheel_zoom_at(
            self.canvas_view, self.scroll_area, widget_pos, angle_delta
        )
        return new_scale

    def apply_zoom_with_anchor(
        self,
        new_scale: float,
        anchor_widget_pos: QPointF,
    ) -> float:
        self.smooth_wheel.stop()
        applied_scale = self.zoom_manager.apply_zoom_with_anchor(
            self.canvas_view, self.scroll_area, new_scale, anchor_widget_pos
        )
        return applied_scale

    def apply_zoom_at_viewport_center(self, new_scale: float) -> float:
        self.smooth_wheel.stop()
        # The point at the viewport centre stays there, even on the margin
        # around the image; a small image is centred by its scroll area.
        viewport = self.scroll_area.viewport()
        center = QPointF(viewport.rect().center())
        anchor = self.canvas_view.mapFrom(viewport, center)
        canvas_point = self.canvas_view.map_widget_to_canvas(QPointF(anchor))
        applied_scale = self.zoom_manager.apply_zoom_at_viewport_position(
            self.canvas_view,
            self.scroll_area,
            float(new_scale),
            canvas_point,
            center,
        )
        return applied_scale

    def pan_by(self, delta: QPointF):
        hbar = self.scroll_area.horizontalScrollBar()
        vbar = self.scroll_area.verticalScrollBar()
        with canvas_viewport_update(self.canvas_view):
            hbar.setValue(int(round(hbar.value() - float(delta.x()))))
            vbar.setValue(int(round(vbar.value() - float(delta.y()))))
