"""Temporary presentation space for the Selector's lower tool dock."""
from math import ceil

from PySide6.QtCore import Qt
from shiboken6 import isValid
from ui_common.demo_timing import DemoTiming
from .visibility import animate_presentation


class CapturePanelFocus:
    def __init__(self, selector, settle, *, timing=None, after_resize=None):
        self.selector = selector
        self.dock = selector.capture_dock
        self.settle = settle
        self.duration = (timing or DemoTiming()).panel_resize
        self.original_height = None
        self.after_resize = after_resize
        self.canvas_restore = None
        self.dock_visible_before_canvas = None

    def present_canvas(self, restore):
        """Keep results spacious through the final snapshot, restoring at cleanup."""
        if self.canvas_restore is not None:
            raise AssertionError('Canvas comparison presentation already active')
        self.canvas_restore = restore
        self.dock_visible_before_canvas = self.dock.isVisible()
        self.dock.hide()
        yield self.settle(self.duration)

    def focus(self, widget):
        if not isValid(self.dock) or self.dock.isFloating():
            return
        if widget is self.dock or self.dock.isAncestorOf(widget):
            if self.original_height is not None:
                return
            self.original_height = self.dock.height()
            # Keep the upper canvas visible while making the current tool page
            # large enough to show its controls and the surrounding context.
            height = max(self.original_height, round(self.selector.height() * 0.58))
            yield from self._resize(height)
        elif self.selector.isAncestorOf(widget):
            yield from self.restore()

    def _resize(self, height):
        start = self.dock.height()
        if abs(start - height) < 3:
            return
        def resize(eased):
            self.selector.resizeDocks([self.dock], [round(start + (height-start)*eased)],
                                      Qt.Orientation.Vertical)
            if self.after_resize is not None:
                self.after_resize()
        yield animate_presentation(self.settle, self.duration, resize)
        resize(1.)

    def restore(self):
        if self.original_height is None:
            return
        height = self.original_height
        yield from self._resize(height)
        self.original_height = None

    def close(self):
        if self.canvas_restore is not None:
            restore, self.canvas_restore = self.canvas_restore, None
            try:
                restore()
            finally:
                self.dock.setVisible(self.dock_visible_before_canvas)
                self.dock_visible_before_canvas = None
        if self.original_height is not None and isValid(self.dock):
            self.selector.resizeDocks([self.dock], [self.original_height], Qt.Orientation.Vertical)
            if self.after_resize is not None:
                self.after_resize()
            self.original_height = None


class FullSourceFraming:
    """Keep a chapter's actual source inside the Canvas during dock animation."""

    def __init__(self, tour, source_size):
        self.tour = tour
        self.source_size = tuple(source_size)
        self.focus = tour.panel_focus
        self.previous_callback = None
        self.callback = self.fit
        self.installed = False

    def geometry(self):
        from PySide6.QtCore import QPoint, QRect, QSize

        selector = self.tour.selector
        view = self.tour.scene.view
        area = selector.active_scroll_area
        surface = view.raster_surface_state()
        if (selector.active_canvas_view is not view or area.widget() is not view
                or not surface.has_source
                or (surface.width, surface.height) != self.source_size):
            raise AssertionError('CV-источник не показан в активном Canvas')
        viewport = area.viewport()
        extent = QSize(ceil(surface.width * view.scale_factor),
                       ceil(surface.height * view.scale_factor))
        return QRect(view.mapTo(viewport, QPoint()), extent), viewport.rect()

    def fit(self):
        self.geometry()
        self.tour.selector.view_transform.focus_canvas_bounds(
            (0, 0, *self.source_size))

    def visible(self):
        source, viewport = self.geometry()
        return viewport.contains(source)

    def install(self):
        if self.installed:
            raise AssertionError('Подгонка CV-источника уже подключена')
        self.previous_callback = self.focus.after_resize
        self.focus.after_resize = self.callback
        self.installed = True

    def close(self):
        if self.installed:
            if self.focus.after_resize is self.callback:
                self.focus.after_resize = self.previous_callback
            self.installed = False
