"""One notification boundary for canvas scale and scroll mutations."""

from __future__ import annotations

from contextlib import contextmanager

from PySide6.QtCore import QPoint, QPointF


@contextmanager
def canvas_viewport_update(canvas_view):
    """Publish one complete viewport state after synchronous mutations.

    QWidget updates are already queued until control returns to the event loop.
    Disabling and re-enabling the viewport here forced a native repaint on every
    wheel step and was the source of visible flashing on Windows.
    """

    with canvas_view.defer_view_state_notifications():
        try:
            yield
        finally:
            canvas_view.publish_view_state()


def zoom_at_pointer(
    canvas_view,
    scroll_area,
    new_scale: float,
    pointer_widget_pos: QPointF,
) -> None:
    """Zoom with the pointer at ``pointer_widget_pos`` (Canvas widget pixels).

    The image point under the pointer stays still; on the margin the nearest
    image point does. Near a viewport edge the Canvas pasteboard then brings
    the image edge on that side into view. Views without a pasteboard keep
    the point under the pointer only.
    """
    viewport = scroll_area.viewport()
    origin = QPointF(canvas_view.mapTo(viewport, QPoint(0, 0)))
    pointer = QPointF(pointer_widget_pos)
    pasteboard = getattr(canvas_view, "pasteboard", None)
    anchor = pasteboard.pointer_anchor(pointer) if pasteboard is not None else pointer
    anchor_canvas = canvas_view.map_widget_to_canvas(anchor)
    with canvas_viewport_update(canvas_view):
        canvas_view.set_scale_factor(new_scale)
        place_canvas_point_at_viewport_position(
            canvas_view, scroll_area, anchor_canvas, origin + anchor,
        )
        if pasteboard is not None:
            pasteboard.pull_toward_pointer(origin + pointer)


def place_canvas_point_at_viewport_position(
    canvas_view,
    scroll_area,
    canvas_point: QPointF,
    viewport_position: QPointF,
) -> None:
    """Move scroll bars so one canvas point stays at one viewport position."""

    viewport = scroll_area.viewport()
    target_widget = canvas_view.map_canvas_to_widget(QPointF(canvas_point))
    view_origin = canvas_view.mapTo(viewport, QPoint(0, 0))
    target_in_viewport = QPointF(
        float(view_origin.x()) + target_widget.x(),
        float(view_origin.y()) + target_widget.y(),
    )
    horizontal = scroll_area.horizontalScrollBar()
    vertical = scroll_area.verticalScrollBar()
    horizontal.setValue(
        int(
            round(
                horizontal.value()
                + float(target_in_viewport.x())
                - float(viewport_position.x())
            )
        )
    )
    vertical.setValue(
        int(
            round(
                vertical.value()
                + float(target_in_viewport.y())
                - float(viewport_position.y())
            )
        )
    )
