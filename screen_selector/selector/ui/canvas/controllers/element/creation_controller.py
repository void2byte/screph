from typing import List, Tuple
from PySide6.QtCore import QPointF

from .geometry_utils import compute_bbox, simplify_polyline


def finalize_polygon(
    points_q: List[QPointF], force_close: bool, close_default: bool
) -> Tuple[List[Tuple[float, float]], Tuple[int, int, int, int]]:
    """Return numeric points list and bbox for polygon creation with optional closure."""
    pts_q = list(points_q)
    if (force_close or close_default) and pts_q:
        a = pts_q[0]
        b = pts_q[-1]
        if a.x() != b.x() or a.y() != b.y():
            pts_q.append(QPointF(a))
    pts = [(float(p.x()), float(p.y())) for p in pts_q]
    bbox = compute_bbox(pts)
    return pts, bbox


def finalize_lasso(
    points_q: List[QPointF],
    always_close: bool,
    snap_to_start: bool,
    simplify_tol: float,
) -> Tuple[List[Tuple[float, float]], Tuple[int, int, int, int]]:
    """Return numeric points list and bbox for lasso path creation, closure optional, simplifying optional."""
    pts = [(float(p.x()), float(p.y())) for p in points_q]
    # Замыкание по настройке или по факту примагничивания
    if pts:
        x0, y0 = pts[0]
        xN, yN = pts[-1]
        should_close = always_close or snap_to_start
        if should_close and (abs(x0 - xN) > 0.0 or abs(y0 - yN) > 0.0):
            pts.append((x0, y0))
    if simplify_tol > 0:
        pts = simplify_polyline(pts, simplify_tol)
    bbox = compute_bbox(pts)
    return pts, bbox
