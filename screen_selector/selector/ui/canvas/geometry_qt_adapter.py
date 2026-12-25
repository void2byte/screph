"""Qt drawing adapter for the Qt-free Geometry V1 contract."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QPainterPath, QPolygonF

from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.features import FeatureGeometry, FeaturePoint


def geometry_to_painter_path(geometry: GeometryV1) -> QPainterPath:
    if not isinstance(geometry, GeometryV1):
        raise TypeError("geometry_to_painter_path requires GeometryV1.")
    path = QPainterPath()
    bounds = geometry.bounds
    rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
    if geometry.kind == GeometryKind.RECT:
        path.addRect(rect)
    elif geometry.kind == GeometryKind.ELLIPSE:
        path.addEllipse(rect)
    elif geometry.kind == GeometryKind.POLYGON:
        path.addPolygon(
            QPolygonF([QPointF(float(x), float(y)) for x, y in geometry.points])
        )
        path.closeSubpath()
    elif geometry.points:
        path.moveTo(QPointF(*geometry.points[0]))
        for point in geometry.points[1:]:
            path.lineTo(QPointF(*point))
        if geometry.closed:
            path.closeSubpath()
    return path


def geometry_from_rect(rect: QRectF, geometry_type: str = "rect") -> FeatureGeometry:
    normalized = QRectF(rect).normalized()
    return FeatureGeometry(
        type=str(geometry_type or "rect"),
        bbox={
            "x": int(round(normalized.x())),
            "y": int(round(normalized.y())),
            "w": int(round(normalized.width())),
            "h": int(round(normalized.height())),
        },
    )


def point_from_qpoint(point: QPointF) -> FeaturePoint:
    return FeaturePoint(int(round(point.x())), int(round(point.y())))
