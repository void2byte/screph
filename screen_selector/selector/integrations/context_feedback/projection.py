"""Screen rectangles at the presentation boundary; these never define identity."""

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF

from .snapshot import geometry_for


def widget_rect(widget):
    return QRect(widget.mapToGlobal(QPoint()), widget.size())


def canvas_rect(view, value, kind, point=None):
    geometry = geometry_for(value, kind)
    if geometry is None:
        return (QRect(point.x() - 8, point.y() - 8, 17, 17)
                if point is not None else widget_rect(view))
    bounds = geometry.bounds
    rect = _visible_rect(view, bounds.left, bounds.top, bounds.right, bounds.bottom)
    if rect.isEmpty():
        if point is not None:
            raise ValueError("The selected object is no longer visible")
        return widget_rect(view)
    return rect


def image_rect(view, source):
    rect = _visible_rect(view, 0, 0, source.width, source.height)
    return widget_rect(view) if rect.isEmpty() else rect


def _visible_rect(view, left, top, right, bottom):
    mapper = view.coordinate_mapper()
    local = QRectF(mapper.canvas_to_widget(QPointF(left, top)),
                   mapper.canvas_to_widget(QPointF(right, bottom))).normalized().toAlignedRect()
    # A horizontal/vertical path still needs a usable hit highlight.
    local.setWidth(max(1, local.width()))
    local.setHeight(max(1, local.height()))
    visible = local.intersected(view.visibleRegion().boundingRect())
    return QRect(view.mapToGlobal(visible.topLeft()), visible.size())
