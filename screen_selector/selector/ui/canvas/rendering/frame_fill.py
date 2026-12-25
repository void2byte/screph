"""Pane-local hover reveal for frame fills, independent of selection/hierarchy."""

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainter, QPainterPath

from screen_selector.selector.ui.canvas.geometry_qt_adapter import geometry_to_painter_path


def frame_reveal_path(elements, features, point: QPointF | None) -> QPainterPath:
    """Union of closed visible frames containing the pointer in image coordinates."""
    revealed = QPainterPath()
    if point is None:
        return revealed
    x, y = point.x(), point.y()
    # The integer frame box always encloses the exact geometry; building
    # Geometry V1 for every frame on each pointer move was the main cost.
    geometries = (
        [element.geometry_v1 for element in elements.values()
         if not element.properties.get("canvas_dataset_node")
         and element.x1 <= x <= element.x2 and element.y1 <= y <= element.y2]
        + [feature.geometry.geometry_v1 for feature in features.values()
           if feature.geometry is not None]
    )
    for geometry in geometries:
        if not geometry.closed:
            continue
        bounds = geometry.bounds
        if not (bounds.left <= point.x() <= bounds.right
                and bounds.top <= point.y() <= bounds.bottom):
            continue
        path = geometry_to_painter_path(geometry)
        if path.contains(point):
            revealed = revealed.united(path)
    return revealed


def fill_frame_path(painter: QPainter, path: QPainterPath, brush,
                    reveal_path: QPainterPath | None) -> None:
    """Remove only the fills; borders, labels and other layers keep their pixels."""
    if reveal_path is not None and not reveal_path.isEmpty():
        path = path.subtracted(reveal_path)
    painter.fillPath(path, brush)
