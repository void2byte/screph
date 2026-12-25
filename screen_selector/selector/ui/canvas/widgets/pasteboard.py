"""Empty margin around the image in a Canvas pane, and zoom to the pointer.

The Canvas widget is exactly the shown image times the zoom, and its
coordinates are image pixels times the zoom. Nothing here changes either:
about twenty modules read the zoom and the widget position directly. The
margin is made of the ``QScrollArea`` that hosts the widget:

- the scroll values place the image at every image size: the Canvas sits at
  minus the scroll values, also when it is smaller than the viewport;
- the ranges keep the image on screen: at most a quarter of the viewport is
  empty beyond an image edge, and an image smaller than the viewport keeps a
  quarter of itself in view;
- a zoom at the pointer keeps the image point under it still; on the margin
  it keeps the nearest image point, so the image never runs away from the
  pointer; near a viewport edge the zoom also brings the image edge on that
  side to a quarter of the viewport, so zooming with the pointer in a corner
  zooms into the image corner and leaves a quarter of the viewport empty there;
- a new image is centred, and "Fit" centres the image;
- the wheel and pan gestures on the margin are passed to the Canvas, and a
  plain left drag on the margin pans too: no tool starts outside the image,
  so the empty field is the handle for dragging the view. The pointer shows
  an open hand there.

While the image is shown cropped to its markup, the shown part takes the
place of the whole image. A Canvas without an image keeps the plain
``QScrollArea`` behaviour.

``QScrollArea`` recomputes its natural ranges on every resize of the widget
or of the viewport, and it centres a widget smaller than the viewport; each
time, the ranges and the position are set again here. The scroll bars are
always shown: the image can almost always move, and a viewport that changed
size with them would shift the image under the pointer.
"""

from __future__ import annotations

import weakref

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QMouseEvent, QPalette, QWheelEvent
from PySide6.QtWidgets import QAbstractScrollArea, QScrollArea
from shiboken6 import isValid

from screen_selector.selector.domain.canvas_zoom import covered_start, covering_pixels

# The largest share of the viewport left empty beyond an image edge; also the
# width of the band along each viewport edge where a zoom pulls the image edge in.
MARGIN_SHARE = 0.25
# The share of an image smaller than the viewport that may leave the view.
HIDDEN_SHARE = 0.75


def scroll_range(start: int, end: int, extent: int) -> tuple[int, int]:
    """Scroll values that keep the widget part ``[start, end)`` on ``extent`` pixels.

    The Canvas is placed at minus the scroll value, so the part starts at
    ``start - value`` in the viewport. A part at least as large as the
    viewport leaves at most a quarter of the viewport empty beyond either
    edge. A smaller part may leave the view by a quarter of the viewport,
    but never by more than three quarters of itself. For a part exactly as
    large as the viewport both rules give the same range.
    """
    length = end - start
    margin = int(extent * MARGIN_SHARE)
    if length >= extent:
        lowest_offset, highest_offset = extent - length - margin, margin
    else:
        hidden = min(margin, int(length * HIDDEN_SHARE))
        lowest_offset, highest_offset = -hidden, extent - length + hidden
    return start - highest_offset, start - lowest_offset


def edge_pull(start: float, end: float, extent: float, pointer: float) -> float:
    """How far to shift the image so its edge by the pointer comes into view.

    ``start`` and ``end`` are the image edges in the viewport after a zoom
    that kept the point under the pointer still. With the pointer in the band
    along a viewport edge and the image edge on that side outside the quarter
    line, the edge is moved towards that line: all the way with the pointer
    on the viewport edge, less further in. An edge more than a viewport away
    is left where it is: the pointer is not asking for it.
    """
    margin = extent * MARGIN_SHARE
    if margin <= 0 or not 0.0 <= pointer <= extent:
        # A zoom anchored outside the viewport is not a pointer at its edge.
        return 0.0
    if pointer < margin and start < margin:
        closeness = (margin - pointer) / margin
        distance = margin - start
        return closeness * closeness * _reach(distance, extent) * distance
    if pointer > extent - margin and end > extent - margin:
        closeness = (pointer - (extent - margin)) / margin
        distance = end - (extent - margin)
        return -closeness * closeness * _reach(distance, extent) * distance
    return 0.0


def _reach(distance: float, extent: float) -> float:
    """Full pull for an edge within one viewport, fading out by two."""
    return min(1.0, max(0.0, 2.0 - distance / extent))


class CanvasPasteboard(QObject):
    """Owner of the scroll ranges, the position and the margin input of one Canvas.

    It holds no strong reference to the Canvas, the scroll area or the
    viewport. The scroll area owns the Canvas and the Canvas owns this
    object; a Python reference back would make a cycle, and the garbage
    collector would clear this object while it still filters viewport events.
    """

    def __init__(self, view) -> None:
        super().__init__(view)
        self._shown_rect: QRectF | None = None
        self._area_ref: weakref.ReferenceType | None = None
        self._viewport_ref: weakref.ReferenceType | None = None
        self._applying = False
        self._dispatching = False
        self._margin_gesture = False
        self._centre_pending = False

    @property
    def _view(self):
        return self.parent()

    @property
    def _area(self) -> QAbstractScrollArea | None:
        area = self._area_ref() if self._area_ref is not None else None
        return area if area is not None and isValid(area) else None

    @property
    def _viewport(self):
        viewport = self._viewport_ref() if self._viewport_ref is not None else None
        return viewport if viewport is not None and isValid(viewport) else None

    def set_shown_rect(self, rect: QRectF | None) -> None:
        """Show ``rect`` (canvas pixels) as the image; ``None`` shows all of it."""
        self._shown_rect = QRectF(rect) if rect is not None else None
        self.refresh()

    def centre_new_image(self) -> None:
        """Centre a new image, again once the scroll area is shown with its size."""
        if self.bind() is None:
            return
        self._centre_pending = True
        self.refresh()

    def settle(self) -> None:
        """Lay out the scroll area now, not on Qt's queued update.

        Ranges and position follow a new Canvas size at once, so the point
        placed under the pointer right after a zoom stays there.
        """
        area = self._area
        if area is not None:
            QCoreApplication.sendEvent(area, QEvent(QEvent.Type.LayoutRequest))

    def refresh(self) -> None:
        if self.bind() is None:
            return
        # The scroll area sets its natural ranges first: they are where the
        # ranges here start from and what a removed crop returns to.
        self.settle()
        self._apply()

    def bind(self) -> QAbstractScrollArea | None:
        """Attach to the scroll area that now hosts the view, if any."""
        view = self._view
        viewport = view.parentWidget() if view is not None else None
        area = viewport.parentWidget() if viewport is not None else None
        if not isinstance(area, QAbstractScrollArea) or area.viewport() is not viewport:
            area, viewport = None, None
        if area is self._area:
            return area
        previous, previous_viewport = self._area, self._viewport
        self._area_ref = weakref.ref(area) if area is not None else None
        self._viewport_ref = weakref.ref(viewport) if viewport is not None else None
        self._margin_gesture = False
        self._centre_pending = False
        if previous is not None:
            for bar in (previous.horizontalScrollBar(), previous.verticalScrollBar()):
                bar.rangeChanged.disconnect(self._apply)
                bar.valueChanged.disconnect(self.place)
        if previous_viewport is not None:
            previous_viewport.removeEventFilter(self)
        if area is not None:
            if isinstance(area, QScrollArea):
                area.setAlignment(Qt.AlignmentFlag.AlignCenter)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
            # The margin has its own theme colour, so the image edge shows
            # even when the image is as light as the window.
            viewport.setBackgroundRole(QPalette.ColorRole.Mid)
            viewport.setAutoFillBackground(True)
            # A click on the margin must not take the focus from the Canvas:
            # Space panning and the Canvas keys keep working. Tab still
            # reaches the scroll area.
            area.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            for bar in (area.horizontalScrollBar(), area.verticalScrollBar()):
                bar.rangeChanged.connect(self._apply)
                # Runs after QAbstractScrollArea's own slot, which moves the widget.
                bar.valueChanged.connect(self.place)
            viewport.installEventFilter(self)
            self._apply()
        return area

    def _active(self) -> bool:
        view = self._view
        if self._area is None or view is None or not isValid(view):
            return False
        surface_state = getattr(view, "raster_surface_state", None)
        return not callable(surface_state) or bool(surface_state().has_source)

    def place(self, *_args) -> None:
        """Put the Canvas at minus the scroll values, whatever its size.

        ``QScrollArea`` centres a widget smaller than the viewport. Called
        after every scroll and every move of the Canvas, this keeps the image
        where the scroll values put it.
        """
        if not self._active():
            return
        area, view = self._area, self._view
        target = QPoint(-area.horizontalScrollBar().value(), -area.verticalScrollBar().value())
        if view.pos() != target:
            view.move(target)

    def pointer_anchor(self, widget_point: QPointF) -> QPointF:
        """The Canvas point a zoom at ``widget_point`` keeps still.

        Over the image it is the point under the pointer. On the margin it is
        the nearest image point: zooming in there keeps the image edge or
        corner by the pointer instead of pushing the image away from it.
        """
        point = QPointF(widget_point)
        if not self._active():
            return point
        (_, x_low, x_high, _), (_, y_low, y_high, _) = self._axes()
        return QPointF(
            min(max(point.x(), float(x_low)), float(x_high)),
            min(max(point.y(), float(y_low)), float(y_high)),
        )

    def pull_toward_pointer(self, viewport_point: QPointF) -> None:
        """Bring the image edge by a pointer near a viewport edge into view."""
        if not self._active():
            return
        for (bar, low, high, extent), pointer in zip(
                self._axes(), (viewport_point.x(), viewport_point.y())):
            value = bar.value()
            shift = edge_pull(low - value, high - value, extent, float(pointer))
            if shift:
                bar.setValue(round(value - shift))

    def _axes(self):
        area, view = self._area, self._view
        scale = float(view.scale_factor)
        rect = self._shown_rect
        viewport = area.viewport()
        axes = []
        for bar, extent, content, start, length in (
                (area.horizontalScrollBar(), viewport.width(), view.width(),
                 rect.left() if rect is not None else None,
                 rect.width() if rect is not None else None),
                (area.verticalScrollBar(), viewport.height(), view.height(),
                 rect.top() if rect is not None else None,
                 rect.height() if rect is not None else None)):
            if start is None:
                low, high = 0, content
            else:
                low = covered_start(start * scale)
                high = covering_pixels((start + length) * scale)
            axes.append((bar, low, high, extent))
        return axes

    def _apply(self, *_args) -> None:
        if self._applying:
            return
        if not self._active():
            # No image: the plain scroll area, and no hand over its viewport.
            self._show_idle_cursor()
            return
        area = self._area
        self._applying = True
        try:
            for bar, low, high, extent in self._axes():
                bar.setRange(*scroll_range(low, high, extent))
                if self._centre_pending:
                    bar.setValue(round((low + high - extent) / 2))
            if self._centre_pending and area.isVisible():
                self._centre_pending = False
        finally:
            self._applying = False
        self.place()
        self._show_idle_cursor()

    def _show_idle_cursor(self) -> None:
        """An open hand over the margin of a shown image: it drags the view."""
        viewport = self._viewport
        if viewport is None or self._margin_gesture:
            return
        if self._active():
            if viewport.cursor().shape() != Qt.CursorShape.OpenHandCursor:
                viewport.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            viewport.unsetCursor()

    # Input on the margin -------------------------------------------------

    def eventFilter(self, watched, event) -> bool:
        view = self._view
        if (
            watched is not self._viewport
            or self._dispatching
            or view is None
            or not isValid(view)
        ):
            return False
        kind = event.type()
        if kind == QEvent.Type.Wheel:
            return self._forward_wheel(event)
        if kind == QEvent.Type.MouseButtonPress and not self._margin_gesture:
            return self._press_on_margin(event)
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove) and self._margin_gesture:
            self._forward_mouse(event)
            return True
        if kind == QEvent.Type.MouseButtonRelease and self._margin_gesture:
            self._forward_mouse(event)
            if event.buttons() == Qt.MouseButton.NoButton:
                self._margin_gesture = False
                self._viewport.unsetCursor()
                self._show_idle_cursor()
            return True
        return False

    def _forward_wheel(self, event) -> bool:
        # Ctrl+wheel scrolls (QAbstractScrollArea), the plain wheel zooms on
        # the Canvas; a turn over the margin zooms at the pointer too.
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        position = self._view_position(event.position())
        forwarded = QWheelEvent(
            position,
            event.globalPosition(),
            event.pixelDelta(),
            event.angleDelta(),
            event.buttons(),
            event.modifiers(),
            event.phase(),
            event.inverted(),
            event.source(),
            event.pointingDevice(),
        )
        self._send(forwarded)
        return forwarded.isAccepted()

    def _press_on_margin(self, event) -> bool:
        view = self._view
        view.setFocus(Qt.FocusReason.MouseFocusReason)
        button = event.button()
        left = button == Qt.MouseButton.LeftButton
        # Tools never start outside the image, so the left button is free
        # there: with an image shown it drags the view, as the middle button
        # and Space+drag do anywhere.
        pans = button == Qt.MouseButton.MiddleButton or (
            left and (view.input_state().space_pan_active or self._active())
        )
        if not pans:
            # The click only activates the pane, as a press on the Canvas does.
            view.interaction_started.emit()
            return False
        self._margin_gesture = True
        self._forward_mouse(event, margin_press=left)
        return True

    def _forward_mouse(self, event, *, margin_press: bool = False) -> None:
        forwarded = QMouseEvent(
            event.type(),
            self._view_position(event.position()),
            event.scenePosition(),
            event.globalPosition(),
            event.button(),
            event.buttons(),
            event.modifiers(),
            event.pointingDevice(),
        )
        if margin_press:
            # Not an ordinary Canvas press: the view starts a drag of itself.
            self._view.margin_press(forwarded)
        else:
            self._send(forwarded)
        # The pointer is over the margin: show the Canvas gesture cursor there.
        self._viewport.setCursor(self._view.cursor())

    def _send(self, event) -> None:
        self._dispatching = True
        try:
            QCoreApplication.sendEvent(self._view, event)
        finally:
            self._dispatching = False

    def _view_position(self, viewport_position: QPointF) -> QPointF:
        origin = self._view.pos()
        return QPointF(
            float(viewport_position.x()) - origin.x(),
            float(viewport_position.y()) - origin.y(),
        )
