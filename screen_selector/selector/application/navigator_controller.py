"""Project selector scroll state into a resizable viewport navigator."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, QSize, Signal

from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (CanvasPixelLayer, CanvasPixelSourceResolver)
from screen_selector.selector.application.canvas.workspace.viewport_update import (canvas_viewport_update)
from screen_selector.selector.domain.viewport_state import ViewportState
from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM


class NavigatorController(QObject):
    enabled_changed = Signal(bool)

    def __init__(
        self,
        *,
        canvas_view,
        scroll_area,
        overlay,
        pixel_source_resolver=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._canvas_view = None
        self._scroll_area = None
        self._overlay = overlay
        self._source = None
        self._pixel_sources = pixel_source_resolver or CanvasPixelSourceResolver(
            source_provider=lambda: self._source,
        )
        self._overlay_source_key: tuple[object, ...] | None = None
        self._enabled = True
        self._covered_view = None
        self._viewport = None
        self._overlay.recenter_requested.connect(self.recenter)
        size_changed = getattr(self._overlay, "size_changed", None)
        if size_changed is not None:
            size_changed.connect(self._on_overlay_size_changed)
        self.bind_view(canvas_view, scroll_area)

    def bind_view(self, canvas_view, scroll_area) -> None:
        if canvas_view is None or scroll_area is None:
            raise ValueError("canvas_view and scroll_area are required")
        if canvas_view is self._canvas_view and scroll_area is self._scroll_area:
            self.update_state()
            return
        self._disconnect_view()
        self._canvas_view = canvas_view
        self._scroll_area = scroll_area
        self._viewport = scroll_area.viewport()
        if self._overlay.parent() is not self._viewport:
            self._overlay.setParent(self._viewport)
        self._viewport.installEventFilter(self)
        self._scroll_area.horizontalScrollBar().valueChanged.connect(
            self._on_viewport_signal
        )
        self._scroll_area.horizontalScrollBar().rangeChanged.connect(
            self._on_viewport_signal
        )
        self._scroll_area.verticalScrollBar().valueChanged.connect(
            self._on_viewport_signal
        )
        self._scroll_area.verticalScrollBar().rangeChanged.connect(
            self._on_viewport_signal
        )
        self._canvas_view.view_state_changed.connect(self._on_viewport_signal)
        self.update_state()

    def _disconnect_view(self) -> None:
        if self._viewport is not None:
            self._viewport.removeEventFilter(self)
        if self._scroll_area is not None:
            for signal in (
                self._scroll_area.horizontalScrollBar().valueChanged,
                self._scroll_area.horizontalScrollBar().rangeChanged,
                self._scroll_area.verticalScrollBar().valueChanged,
                self._scroll_area.verticalScrollBar().rangeChanged,
            ):
                try:
                    signal.disconnect(self._on_viewport_signal)
                except (RuntimeError, TypeError):
                    pass
        if self._canvas_view is not None:
            try:
                self._canvas_view.view_state_changed.disconnect(
                    self._on_viewport_signal
                )
            except (RuntimeError, TypeError):
                pass

    def eventFilter(self, watched, event) -> bool:
        if watched is getattr(self, "_viewport", None) and event.type() in {
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
        }:
            self._on_viewport_signal()
        return super().eventFilter(watched, event)

    def _on_viewport_signal(self, *_args) -> None:
        if self._canvas_view.viewport_update_in_progress:
            return
        self.update_state()

    def set_source(self, source) -> None:
        self._source = source
        self._pixel_sources.invalidate()
        self._overlay_source_key = None
        self.update_state()

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        changed = enabled != self._enabled
        self._enabled = enabled
        self.update_state()
        if changed:
            self.enabled_changed.emit(enabled)

    def is_enabled(self) -> bool:
        return bool(self._enabled)

    def set_covered_view(self, view) -> None:
        """The project overview has its own navigator. Keep the user's toggle unchanged."""
        self._covered_view = view
        self.update_state()

    def navigator_size(self) -> QSize:
        return QSize(self._overlay.size())

    def set_navigator_size(self, width: int, height: int) -> QSize:
        setter = getattr(self._overlay, "set_navigator_size", None)
        if callable(setter):
            size = setter(width, height)
        else:
            self._overlay.resize(int(width), int(height))
            size = QSize(self._overlay.size())
        self._position_overlay()
        return QSize(size)

    def update_state(self, *_args) -> ViewportState:
        self._sync_overlay_source()
        hbar = self._scroll_area.horizontalScrollBar()
        vbar = self._scroll_area.verticalScrollBar()
        scale = CANVAS_ZOOM.clamp(self._canvas_view.scale_factor)
        if self._source is None:
            image_width = 0
            image_height = 0
        else:
            image_width = int(self._source.width)
            image_height = int(self._source.height)
        viewport_width = max(0, int(self._viewport.width()))
        viewport_height = max(0, int(self._viewport.height()))
        # The viewport in image pixels, cut to the image: the margin around
        # the image and the centring of a small image are not image area.
        origin = self._canvas_view.pos()
        visible_x, visible_width = _visible_span(
            -float(origin.x()) / scale, float(viewport_width) / scale, image_width
        )
        visible_y, visible_height = _visible_span(
            -float(origin.y()) / scale, float(viewport_height) / scale, image_height
        )
        view_state = self._canvas_view.view_state()
        state = ViewportState(
            scale=scale,
            image_size=(image_width, image_height),
            viewport_size=(viewport_width, viewport_height),
            scroll_position=(int(hbar.value()), int(vbar.value())),
            # How much the Canvas exceeds the viewport: zero when it fits.
            # The scroll bars move even then, within the margin.
            scroll_range=(
                max(0, int(self._canvas_view.width()) - viewport_width),
                max(0, int(self._canvas_view.height()) - viewport_height),
            ),
            visible_image_rect=(
                visible_x,
                visible_y,
                visible_width,
                visible_height,
            ),
            interpolation=str(
                view_state.get("interpolation", "nearest") or "nearest"
            ),
            grid_enabled=bool(view_state.get("grid_enabled", False)),
            device_pixel_ratio=float(self._canvas_view.devicePixelRatioF()),
        )
        self._overlay.set_viewport_state(state)
        self._position_overlay()
        self._overlay.setVisible(
            self._enabled and self._canvas_view is not self._covered_view and state.has_source and state.has_overflow
        )
        if self._overlay.isVisible():
            self._overlay.raise_()
        return state

    def _sync_overlay_source(self) -> None:
        """Keep the minimap thumbnail aligned with the active pane raster."""
        resolution = self._pixel_sources.resolve(
            CanvasPixelLayer.DISPLAY,
            canvas_view=self._canvas_view,
        )
        overlay_source = resolution.source
        key = (
            resolution.sampled_layer,
            resolution.source_revision,
            resolution.context_revision,
            resolution.material_revision,
            id(overlay_source),
            resolution.error_code,
        )
        if key == self._overlay_source_key:
            return
        self._overlay_source_key = key
        self._overlay.set_source(overlay_source)

    def recenter(self, image_position: QPointF) -> None:
        if self._source is None:
            return
        scale = CANVAS_ZOOM.clamp(self._canvas_view.scale_factor)
        hbar = self._scroll_area.horizontalScrollBar()
        vbar = self._scroll_area.verticalScrollBar()
        target_x = (
            float(image_position.x()) * scale
            - self._viewport.width() / 2.0
        )
        target_y = (
            float(image_position.y()) * scale
            - self._viewport.height() / 2.0
        )
        with canvas_viewport_update(self._canvas_view):
            hbar.setValue(
                max(hbar.minimum(), min(hbar.maximum(), int(round(target_x))))
            )
            vbar.setValue(
                max(vbar.minimum(), min(vbar.maximum(), int(round(target_y))))
            )

    def _position_overlay(self) -> None:
        margin = 8
        self._overlay.move(
            max(
                margin,
                self._viewport.width() - self._overlay.width() - margin,
            ),
            margin,
        )

    def _on_overlay_size_changed(self, _width: int, _height: int) -> None:
        self._position_overlay()
        if self._overlay.isVisible():
            self._overlay.raise_()


def _visible_span(start: float, length: float, image_length: int) -> tuple[float, float]:
    """Cut one axis of the viewport, in image pixels, to the image."""
    low = max(0.0, start)
    high = min(float(image_length), start + length)
    return (low, max(0.0, high - low)) if high > low else (min(low, float(image_length)), 0.0)
