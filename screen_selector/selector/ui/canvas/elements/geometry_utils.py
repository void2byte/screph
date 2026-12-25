from typing import List, Tuple


def simplify_polyline(
    pts: List[Tuple[float, float]], tol: float
) -> List[Tuple[float, float]]:
    """Douglas–Peucker simplification for a polyline.
    Returns a simplified list of (x,y) points.
    """
    if tol <= 0 or len(pts) < 3:
        return pts

    def perpendicular_distance(p, a, b):
        ax, ay = a
        bx, by = b
        px, py = p
        dx = bx - ax
        dy = by - ay
        if dx == 0 and dy == 0:
            return ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
        sx = ax + t * dx
        sy = ay + t * dy
        return ((px - sx) ** 2 + (py - sy) ** 2) ** 0.5

    def simplify_segment(points, start_idx, end_idx, threshold, out):
        if end_idx <= start_idx + 1:
            return
        ax, ay = points[start_idx]
        bx, by = points[end_idx]
        max_dist = -1.0
        index = -1
        for i in range(start_idx + 1, end_idx):
            d = perpendicular_distance(points[i], (ax, ay), (bx, by))
            if d > max_dist:
                max_dist = d
                index = i
        if max_dist > threshold:
            simplify_segment(points, start_idx, index, threshold, out)
            out.append(points[index])
            simplify_segment(points, index, end_idx, threshold, out)

    result = [pts[0]]
    simplify_segment(pts, 0, len(pts) - 1, tol, result)
    result.append(pts[-1])
    cleaned = []
    for x, y in result:
        if not cleaned or (cleaned[-1][0] != x or cleaned[-1][1] != y):
            cleaned.append((x, y))
    return cleaned


def compute_bbox(points: List[Tuple[float, float]]) -> Tuple[int, int, int, int]:
    """Compute bounding box (x1,y1,x2,y2) for a list of points."""
    if not points:
        return 0, 0, 0, 0
    xs = [x for (x, _y) in points]
    ys = [y for (_x, y) in points]
    return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))
