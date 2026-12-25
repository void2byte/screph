"""
ZoomManager: moving the scaling logic (including zoom to cursor) out of MainWindow.
Works with CanvasWidgetView and QScrollArea, keeping MainWindow thin.
"""

import math

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QScrollArea

from screen_selector.selector.application.canvas.workspace.viewport_update import (canvas_viewport_update, place_canvas_point_at_viewport_position, zoom_at_pointer)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM


class ZoomManager:
    """Service for managing the scale of CanvasWidgetView.

    The methods take references to canvas_view and scroll_area and keep no state.
    They return the resulting scale for displaying the status.
    """

    def fit_to_viewport(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
    ) -> float:
        if scroll_area is None:
            raise RuntimeError("Fit requires a selector canvas scroll area.")
        surface = canvas_view.raster_surface_state()
        if not surface.has_source:
            raise RuntimeError("Fit requires a selector source image.")
        crop = getattr(canvas_view, "image_crop_rect", lambda: None)()
        if crop is not None:
            # The image is shown cropped to its markup: fit what is shown.
            return self.fit_bounds_to_viewport(
                canvas_view, scroll_area, (crop.x(), crop.y(), crop.width(), crop.height()),
                padding_px=0)
        viewport_size = scroll_area.maximumViewportSize()
        viewport_width = max(1, int(viewport_size.width()))
        viewport_height = max(1, int(viewport_size.height()))
        scale = CANVAS_ZOOM.fit_scale(
            content_width=surface.width,
            content_height=surface.height,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
        )
        with canvas_viewport_update(canvas_view):
            canvas_view.set_scale_factor(scale)
            # The fitted image is centred; the scroll values place it at any
            # size. QRect.center() is half a pixel short of the middle.
            viewport = scroll_area.viewport()
            place_canvas_point_at_viewport_position(
                canvas_view,
                scroll_area,
                QPointF(surface.width / 2.0, surface.height / 2.0),
                QPointF(viewport.width() / 2.0, viewport.height() / 2.0),
            )
        return scale

    def fit_bounds_to_viewport(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
        bounds,
        padding_px: int = 32,
    ) -> float:
        """Scale and center a canvas-space rectangle in the viewport."""
        if scroll_area is None:
            raise RuntimeError("Object focus requires a selector canvas scroll area.")
        surface = canvas_view.raster_surface_state()
        if not surface.has_source:
            raise RuntimeError("Object focus requires a selector source image.")

        try:
            x, y, width, height = (float(value) for value in bounds)
        except (TypeError, ValueError):
            raise ValueError(
                "Canvas object bounds must contain four numeric values."
            ) from None
        values = (x, y, width, height)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Canvas object bounds must be finite.")
        if width < 0.0 or height < 0.0:
            raise ValueError("Canvas object bounds cannot have a negative size.")

        try:
            padding = float(padding_px)
        except (TypeError, ValueError):
            raise ValueError("Object focus padding must be numeric.") from None
        if not math.isfinite(padding) or padding < 0.0:
            raise ValueError("Object focus padding must be finite and non-negative.")

        viewport = scroll_area.viewport()
        available_width = float(viewport.width()) - 2.0 * padding
        available_height = float(viewport.height()) - 2.0 * padding
        if available_width <= 0.0 or available_height <= 0.0:
            raise ValueError("Object focus padding leaves no visible viewport area.")

        focus_width = max(8.0, width)
        focus_height = max(8.0, height)
        scale = CANVAS_ZOOM.fit_scale(
            content_width=focus_width,
            content_height=focus_height,
            viewport_width=available_width,
            viewport_height=available_height,
        )
        with canvas_viewport_update(canvas_view):
            canvas_view.set_scale_factor(scale)

            viewport_width = float(viewport.width())
            viewport_height = float(viewport.height())
            center_x = (x + width / 2.0) * scale
            center_y = (y + height / 2.0) * scale
            hbar = scroll_area.horizontalScrollBar()
            vbar = scroll_area.verticalScrollBar()
            hbar.setValue(int(round(center_x - viewport_width / 2.0)))
            vbar.setValue(int(round(center_y - viewport_height / 2.0)))
        return scale

    def apply_zoom_with_anchor(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
        new_scale: float,
        anchor_widget_pos: QPointF,
    ) -> float:
        """Zoom at the pointer: the image point under it stays still.

        On the margin the nearest image point stays; near a viewport edge the
        image edge on that side comes into view (``zoom_at_pointer``).
        """
        if scroll_area is None:
            raise RuntimeError("Anchored zoom requires a canvas scroll area.")
        old_scale = CANVAS_ZOOM.clamp(canvas_view.scale_factor)
        new_scale = CANVAS_ZOOM.clamp(new_scale)
        if abs(new_scale - old_scale) < 1e-6:
            return old_scale
        zoom_at_pointer(canvas_view, scroll_area, new_scale, QPointF(anchor_widget_pos))
        return new_scale

    def apply_zoom_at_viewport_position(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
        new_scale: float,
        anchor_canvas: QPointF,
        anchor_in_viewport: QPointF,
    ) -> float:
        """Scale once and place a canvas point at an explicit viewport point."""

        if scroll_area is None:
            raise RuntimeError("Anchored zoom requires a canvas scroll area.")
        old_scale = CANVAS_ZOOM.clamp(canvas_view.scale_factor)
        new_scale = CANVAS_ZOOM.clamp(new_scale)
        if abs(new_scale - old_scale) < 1e-6:
            return old_scale

        with canvas_viewport_update(canvas_view):
            canvas_view.set_scale_factor(new_scale)
            place_canvas_point_at_viewport_position(
                canvas_view,
                scroll_area,
                anchor_canvas,
                anchor_in_viewport,
            )

        return new_scale

    def wheel_zoom_at(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
        anchor_widget_pos: QPointF,
        angle_delta: float,
    ) -> float:
        """Zoom by a wheel turn, keeping the point under the pointer in place."""
        new_scale = CANVAS_ZOOM.wheel_scale(canvas_view.scale_factor, angle_delta)
        return self.apply_zoom_with_anchor(
            canvas_view, scroll_area, new_scale, anchor_widget_pos
        )

    def zoom_in_at(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
        anchor_widget_pos: QPointF,
    ) -> float:
        new_scale = CANVAS_ZOOM.step(canvas_view.scale_factor, 1)
        return self.apply_zoom_with_anchor(
            canvas_view, scroll_area, new_scale, anchor_widget_pos
        )

    def zoom_out_at(
        self,
        canvas_view,
        scroll_area: QScrollArea | None,
        anchor_widget_pos: QPointF,
    ) -> float:
        new_scale = CANVAS_ZOOM.step(canvas_view.scale_factor, -1)
        return self.apply_zoom_with_anchor(
            canvas_view, scroll_area, new_scale, anchor_widget_pos
        )
