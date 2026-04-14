from typing import List, Tuple, Optional
from PySide6.QtCore import QPointF

from .geometry_utils import compute_bbox


def move_element(
    points: Optional[List[Tuple[float, float]]],
    delta_x: float,
    delta_y: float,
    base_points: Optional[List[Tuple[float, float]]] = None,
) -> Tuple[Optional[List[Tuple[float, float]]], Tuple[int, int, int, int]]:
    """Move geometry points by delta. If base_points provided, deltas are applied to base.
    Returns (new_points, bbox).
    """
    if points is None and base_points is None:
        return None, (0, 0, 0, 0)
    src = base_points if base_points is not None else points
    new_pts = [(float(x) + float(delta_x), float(y) + float(delta_y)) for (x, y) in src]
    return new_pts, compute_bbox(new_pts)
