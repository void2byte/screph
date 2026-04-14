from typing import Optional
from PySide6.QtCore import QPointF, Qt, QRectF
from PySide6.QtGui import QPolygonF, QPainterPath, QPainterPathStroker

from .settings_adapter import GeometrySettingsAccessor


def _is_closed_path(pts: list[tuple[float, float]], eps: float = 1.0) -> bool:
    if len(pts) < 3:
        return False
    x0, y0 = float(pts[0][0]), float(pts[0][1])
    xN, yN = float(pts[-1][0]), float(pts[-1][1])
    return abs(x0 - xN) <= eps and abs(y0 - yN) <= eps


def element_contains_point(
    point: QPointF, element, settings: GeometrySettingsAccessor
) -> bool:
    """Precise hit-test for element by geometry type."""
    gtype = getattr(element, "geometry_type", "rect")
    try:
        if gtype == "polygon":
            poly = QPolygonF(
                [
                    QPointF(float(x), float(y))
                    for (x, y) in getattr(element, "geometry_data", [])
                ]
            )
            return poly.containsPoint(point, Qt.OddEvenFill)
        elif gtype == "ellipse":
            path = QPainterPath()
            rect = element.rect_qrectf
            path.addEllipse(rect)
            return path.contains(point)
        elif gtype == "path":
            pts = getattr(element, "geometry_data", [])
            if pts:
                # Если путь закрыт — считаем область заполненной, как у полигона
                if _is_closed_path(pts):
                    poly = QPolygonF([QPointF(float(x), float(y)) for (x, y) in pts])
                    return poly.containsPoint(point, Qt.OddEvenFill)
                # Иначе — хитовое попадание по ширине линии
                path = QPainterPath(QPointF(float(pts[0][0]), float(pts[0][1])))
                for x, y in pts[1:]:
                    path.lineTo(QPointF(float(x), float(y)))
                stroker = QPainterPathStroker()
                stroker.setWidth(settings.get_path_hit_width())
                hit_area = stroker.createStroke(path)
                return hit_area.contains(point)
        else:
            return element.rect_qrectf.contains(point)
    except Exception:
        return element.rect_qrectf.contains(point)


def vertex_index_at_point(element, point: QPointF, handle_size: float) -> Optional[int]:
    """Return vertex index if the point lies within the vertex handle rectangle.
    Works for polygon/path.
    """
    gtype = getattr(element, "geometry_type", "rect")
    if gtype not in ["polygon", "path"]:
        return None
    pts = getattr(element, "geometry_data", [])
    half = handle_size / 2.0
    for idx, (x, y) in enumerate(pts):
        rect = QRectF(float(x) - half, float(y) - half, handle_size, handle_size)
        if rect.contains(point):
            return idx
    return None
