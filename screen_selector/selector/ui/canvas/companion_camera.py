"""Temporary framing of the companion's work in the primary source pane."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QObject, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.canvas.workspace.viewport_update import (
    canvas_viewport_update,
    place_canvas_point_at_viewport_position,
)
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM


class CompanionCamera(QObject):
    """Keep control from the first close-up through the idle return, unless interrupted."""

    interrupted = Signal()

    def __init__(self, window, parent: QObject):
        super().__init__(parent)
        self._window = window
        self._pane = None
        self._revision = None
        self._applying = False
        self._returning = False
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(1300)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._animation.valueChanged.connect(self._step)
        self._animation.finished.connect(self._finished)

    @property
    def moving(self) -> bool:
        return self._animation.state() == QVariantAnimation.State.Running

    def _observe(self):
        workspace = self._window.canvas_workspace
        self._pane = workspace.primary_pane()
        view, area = self._pane.canvas_view, self._pane.scroll_area
        workspace.active_pane_changed.connect(self._interrupt)
        self._window.canvas_controller.projection_hub.source_published.connect(self._source_changed)
        view.destroyed.connect(self.cancel)
        view.interaction_started.connect(self._interrupt)
        view.mouse_wheel_signal.connect(self._interrupt)
        view.view_state_changed.connect(self._view_changed)
        for bar in (area.horizontalScrollBar(), area.verticalScrollBar()):
            bar.sliderPressed.connect(self._interrupt)
            bar.actionTriggered.connect(self._interrupt)
            bar.valueChanged.connect(self._scrolled)

    def _available(self) -> bool:
        view = self._pane.canvas_view
        return (self._window.canvas_workspace.active_pane() is self._pane
                and view.isVisible() and view.presentation_id == "source"
                and view.image_crop_rect() is None and not view.region_draft_overlay
                and not self._window.canvas_map_layer.covers_image
                and not self._window.view_transform.smooth_wheel.running
                and QApplication.mouseButtons() == Qt.MouseButton.NoButton)

    def focus(self, bounds: QRectF) -> bool:
        """Approach a small frame in source pixels, keeping some surrounding context."""
        if self._pane is None:
            self._observe()
        if not self._available():
            self._interrupt()
            return False
        surface = self._pane.canvas_view.raster_surface_state()
        frame = QRectF(0, 0, surface.width, surface.height)
        if not surface.has_source or not bounds.isValid() or not frame.contains(bounds):
            return False
        area = self._pane.scroll_area
        size = area.maximumViewportSize()
        if size.isEmpty():
            return False
        fit = CANVAS_ZOOM.fit_scale(
            content_width=frame.width(), content_height=frame.height(),
            viewport_width=size.width(), viewport_height=size.height(),
        )
        scale = CANVAS_ZOOM.fit_scale(
            content_width=bounds.width(), content_height=bounds.height(),
            viewport_width=size.width() / 3, viewport_height=size.height() / 3,
        )
        # A tiny detail should not fill the screen with a handful of pixels.
        scale = min(scale, fit * 6)
        if scale <= fit * 1.1:
            # A broad new selection can replace a close-up before the idle timeout.
            return self.fit()
        if self._revision is None and scale <= self._pane.canvas_view.scale_factor:
            return False
        # Confirmation often arrives while we are still approaching the proposal.
        # Let the same trip finish once, including at the frame's clamped edges.
        if (self._revision is not None and not self._returning and self._detail == bounds
                and scale == self._target and (self.moving or self._pane.canvas_view.scale_factor == scale)):
            return True
        if self._revision is None:
            self._window.view_transform.camera_commanded.append(self._interrupt)
        self._revision = self._window.canvas_controller.projection_hub.source_revision
        self._frame, self._detail = frame, QRectF(bounds)
        self._start(bounds.center(), scale, returning=False)
        return True

    def fit(self) -> bool:
        """Return to the whole frame only if the companion still owns this view."""
        if self._revision is None or self._returning:
            return False
        if not self._available():
            self._interrupt()
            return False
        size = self._pane.scroll_area.maximumViewportSize()
        if size.isEmpty():
            self.cancel()
            return False
        fit = CANVAS_ZOOM.fit_scale(
            content_width=self._frame.width(), content_height=self._frame.height(),
            viewport_width=size.width(), viewport_height=size.height(),
        )
        self._start(self._frame.center(), fit, returning=True)
        return True

    def hold(self):
        """Stop under the person's hand. A subsequent manual command still releases the view."""
        self._animation.stop()
        self._returning = False

    def cancel(self):
        self._animation.stop()
        if self._revision is not None:
            self._window.view_transform.camera_commanded.remove(self._interrupt)
            self._revision = None

    def _interrupt(self):
        if self._revision is not None:
            self.cancel()
            self.interrupted.emit()

    def _source_changed(self, revision, _context):
        if revision != self._revision:
            self._interrupt()

    def _view_changed(self, state):
        if self._revision is not None and not self._applying and state["scale"] != self._scale:
            self._interrupt()

    def _scrolled(self):
        if not self._applying:
            self._interrupt()

    def _start(self, target: QPointF, scale: float, *, returning: bool):
        self._animation.stop()
        self._returning = returning
        view, viewport = self._pane.canvas_view, self._pane.scroll_area.viewport()
        self._scale = self._initial = view.scale_factor
        self._target = scale
        center = QRectF(viewport.rect()).center()
        # Interpolate the detail's *screen* position. Interpolating the image
        # centre instead can push the detail out of sight halfway through a zoom.
        if scale >= self._initial:
            self._anchor = target
            self._start_pos = view.mapTo(viewport, view.map_canvas_to_widget(target))
            self._end_pos = center
        else:
            self._anchor = view.map_widget_to_canvas(view.mapFrom(viewport, center))
            self._start_pos = center
            self._end_pos = center + (self._anchor - target) * scale
        self._animation.start()

    def _step(self, progress: float):
        if not progress or self._revision is None:
            return
        if not self._available():
            self._interrupt()
            return
        view, area = self._pane.canvas_view, self._pane.scroll_area
        self._scale = (self._target if progress == 1 else
                       self._initial * (self._target / self._initial) ** progress)
        position = self._start_pos + (self._end_pos - self._start_pos) * progress
        self._applying = True
        try:
            with canvas_viewport_update(view):
                view.set_scale_factor(self._scale)
                place_canvas_point_at_viewport_position(view, area, self._anchor, position)
        finally:
            self._applying = False

    def _finished(self):
        if self._returning:
            self.cancel()
