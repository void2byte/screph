import math
from PySide6.QtCore import QPointF, QRectF


def overlap_amount(a1: float, a2: float, b1: float, b2: float) -> float:
    return min(a2, b2) - max(a1, b1)


def start_anchor(rect: QRectF) -> QPointF:
    return QPointF(rect.left(), rect.top())


def end_anchor(rect: QRectF) -> QPointF:
    return QPointF(rect.left() + rect.width() / 6.0, rect.top() + rect.height() / 6.0)


def anchor_key(point: QPointF) -> tuple[float, float]:
    return (round(point.x(), 2), round(point.y(), 2))


def apply_anchor_offset(point: QPointF, index: int, count: int, step: float) -> QPointF:
    if count <= 1:
        return point
    side = int(math.ceil(math.sqrt(count)))
    row = index // side
    col = index % side
    center = (side - 1) / 2.0
    dx = (col - center) * step
    dy = (row - center) * step
    return QPointF(point.x() + dx, point.y() + dy)


def ensure_min_edge_length(
    p1: QPointF, p2: QPointF, min_len: float
) -> tuple[QPointF, QPointF]:
    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    length = math.hypot(dx, dy)
    if length >= min_len:
        return p1, p2
    if length == 0.0:
        dx, dy = 1.0, 0.0
        length = 1.0
    ux = dx / length
    uy = dy / length
    mx = (p1.x() + p2.x()) / 2.0
    my = (p1.y() + p2.y()) / 2.0
    half = min_len / 2.0
    np1 = QPointF(mx - ux * half, my - uy * half)
    np2 = QPointF(mx + ux * half, my + uy * half)
    return np1, np2


def apply_parallel_offset(
    p1: QPointF, p2: QPointF, offset: float
) -> tuple[QPointF, QPointF]:
    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    length = math.hypot(dx, dy)
    if length == 0.0:
        nx, ny = 0.0, -1.0
    else:
        nx = -dy / length
        ny = dx / length
    ox = nx * offset
    oy = ny * offset
    return QPointF(p1.x() + ox, p1.y() + oy), QPointF(p2.x() + ox, p2.y() + oy)


def offset_point_by_normal(
    p1: QPointF, p2: QPointF, point: QPointF, offset: float
) -> QPointF:
    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    length = math.hypot(dx, dy)
    if length == 0.0:
        nx, ny = 0.0, -1.0
    else:
        nx = -dy / length
        ny = dx / length
    return QPointF(point.x() + nx * offset, point.y() + ny * offset)


def path_length(points: list[QPointF]) -> float:
    total = 0.0
    for i in range(len(points) - 1):
        dx = points[i + 1].x() - points[i].x()
        dy = points[i + 1].y() - points[i].y()
        total += math.hypot(dx, dy)
    return total


def orthogonal_path(p1: QPointF, p2: QPointF) -> list[QPointF]:
    c1 = [p1, QPointF(p2.x(), p1.y()), p2]
    c2 = [p1, QPointF(p1.x(), p2.y()), p2]
    if path_length(c1) <= path_length(c2):
        return c1
    return c2


def arc_points(p1: QPointF, p2: QPointF, amplitude: float) -> list[QPointF]:
    if amplitude == 0.0:
        return [p1, p2]
    dx = p2.x() - p1.x()
    dy = p2.y() - p1.y()
    length = math.hypot(dx, dy)
    if length == 0.0:
        return [p1, p2]
    nx = -dy / length
    ny = dx / length
    steps = 16
    points = []
    for i in range(steps + 1):
        t = i / steps
        ox = math.sin(t * math.pi) * amplitude
        px = p1.x() + dx * t + nx * ox
        py = p1.y() + dy * t + ny * ox
        points.append(QPointF(px, py))
    return points


def point_at_fraction(points: list[QPointF], t: float) -> QPointF:
    if not points:
        return QPointF()
    if len(points) == 1:
        return QPointF(points[0])
    total = path_length(points)
    if total == 0:
        return QPointF(points[0])
    target = total * t
    acc = 0.0
    for i in range(len(points) - 1):
        a = points[i]
        b = points[i + 1]
        seg = math.hypot(b.x() - a.x(), b.y() - a.y())
        if acc + seg >= target:
            if seg == 0:
                return QPointF(a)
            r = (target - acc) / seg
            return QPointF(a.x() + (b.x() - a.x()) * r, a.y() + (b.y() - a.y()) * r)
        acc += seg
    return QPointF(points[-1])


def distance_sq_point_to_segment(point: QPointF, a: QPointF, b: QPointF) -> float:
    apx = point.x() - a.x()
    apy = point.y() - a.y()
    abx = b.x() - a.x()
    aby = b.y() - a.y()
    denom = abx * abx + aby * aby
    if denom == 0.0:
        dx = point.x() - a.x()
        dy = point.y() - a.y()
        return dx * dx + dy * dy
    t = max(0.0, min(1.0, (apx * abx + apy * aby) / denom))
    cx = a.x() + abx * t
    cy = a.y() + aby * t
    dx = point.x() - cx
    dy = point.y() - cy
    return dx * dx + dy * dy


def segment_distance_sq(a1: QPointF, a2: QPointF, b1: QPointF, b2: QPointF) -> float:
    return min(
        distance_sq_point_to_segment(a1, b1, b2),
        distance_sq_point_to_segment(a2, b1, b2),
        distance_sq_point_to_segment(b1, a1, a2),
        distance_sq_point_to_segment(b2, a1, a2),
    )


def polyline_segments(points: list[QPointF]) -> list[tuple[QPointF, QPointF]]:
    segments = []
    for i in range(len(points) - 1):
        segments.append((points[i], points[i + 1]))
    return segments
