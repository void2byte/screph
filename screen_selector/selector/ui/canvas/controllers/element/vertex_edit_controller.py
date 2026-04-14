from typing import List, Tuple, Optional
from PySide6.QtCore import QPointF

from .geometry_utils import compute_bbox


def delete_vertex(
    points: List[Tuple[float, float]], index: int
) -> Tuple[List[Tuple[float, float]], Tuple[int, int, int, int]]:
    if index < 0 or index >= len(points):
        return points, compute_bbox(points)
    new_pts = list(points)
    new_pts.pop(index)
    return new_pts, compute_bbox(new_pts)


def insert_vertex_on_nearest_edge(
    points: List[Tuple[float, float]], pos: QPointF
) -> Tuple[List[Tuple[float, float]], Optional[int], Tuple[int, int, int, int]]:
    if len(points) < 2:
        return points, None, compute_bbox(points)
    pts_q = [QPointF(float(x), float(y)) for (x, y) in points]
    min_dist = 1e9
    insert_index = None
    p = QPointF(pos)
    for i in range(len(pts_q) - 1):
        a = pts_q[i]
        b = pts_q[i + 1]
        abx = b.x() - a.x()
        aby = b.y() - a.y()
        apx = p.x() - a.x()
        apy = p.y() - a.y()
        t = 0.0
        denom = abx * abx + aby * aby
        if denom > 0:
            t = max(0.0, min(1.0, (apx * abx + apy * aby) / denom))
        proj = QPointF(a.x() + t * abx, a.y() + t * aby)
        dist2 = (proj.x() - p.x()) ** 2 + (proj.y() - p.y()) ** 2
        if dist2 < min_dist:
            min_dist = dist2
            insert_index = i + 1
    if insert_index is not None:
        new_pts_q = list(pts_q)
        new_pts_q.insert(insert_index, QPointF(p))
        new_pts = [(float(pt.x()), float(pt.y())) for pt in new_pts_q]
        return new_pts, insert_index, compute_bbox(new_pts)
    return points, None, compute_bbox(points)
