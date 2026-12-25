"""Cursor-adjacent placement shared by the Canvas magnifier and tutorial cards."""
from PySide6.QtCore import QPoint, QRect, QSize


def place_near_cursor(cursor: QPoint, size: QSize, bounds: QRect, *, gap: int = 20,
                      avoid: QRect | None = None, prefer_above=False) -> QPoint:
    """Prefer below/right, flip at the edge, then clamp to the available rectangle.

    Coordinates may be screen-global (magnifier) or host-local (recorded tour).
    This is the original MagnifierHost.update_position edge policy.
    """
    width, height = size.width(), size.height()
    x, y = cursor.x() + gap, cursor.y() + gap
    if prefer_above:
        y = cursor.y() - height - gap
        if y < bounds.top():
            y = cursor.y() + gap
    if x + width > bounds.right():
        x = cursor.x() - width - gap
    if y + height > bounds.bottom():
        y = cursor.y() - height - gap
    x = max(bounds.left(), min(x, bounds.right() - width))
    y = max(bounds.top(), min(y, bounds.bottom() - height))
    preferred = QPoint(x, y)
    if avoid is None or avoid.isEmpty() or not QRect(preferred, size).intersects(avoid):
        return preferred

    def clamped(x, y):
        return QPoint(max(bounds.left(), min(x, bounds.right() - width + 1)),
                      max(bounds.top(), min(y, bounds.bottom() - height + 1)))

    candidates = [preferred]
    for x in (avoid.right() + gap, avoid.left() - width - gap, preferred.x()):
        for y in (avoid.bottom() + gap, avoid.top() - height - gap, preferred.y()):
            candidates.append(clamped(x, y))
    pointer = QRect(cursor - QPoint(12, 12), cursor + QPoint(12, 12))

    def rank(candidate):
        rectangle = QRect(candidate, size)
        overlap = rectangle.intersected(avoid)
        cursor_overlap = rectangle.intersected(pointer)
        distance = candidate - preferred
        return (overlap.width() * overlap.height(),
                cursor_overlap.width() * cursor_overlap.height(),
                distance.x() ** 2 + distance.y() ** 2)

    return min(candidates, key=rank)
