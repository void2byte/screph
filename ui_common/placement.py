"""Where a small panel stands so that it does not cover what the person works with."""

from PySide6.QtCore import QRect, QSize


def free_place(
    available: QRect, owner: QRect, avoid: QRect, preferred: QSize, minimum: QSize,
    *, gap: int = 12,
) -> QRect | None:
    """Fit into ``available``, in its coordinates, without covering ``avoid``: the actual target.

    A narrow free strip may reduce the text viewport, but never the controls.
    If the target occupies the entire usable area, there is no safe position. Of equal ones the nearest
    to the lower right corner of ``owner`` is taken.
    """
    bounds = available.adjusted(gap, gap, -gap, -gap)
    if bounds.width() < minimum.width() or bounds.height() < minimum.height():
        return None
    obstacle = avoid.adjusted(-gap, -gap, gap, gap).intersected(bounds) if not avoid.isEmpty() else QRect()
    spaces = [bounds] if obstacle.isEmpty() else [
        QRect(bounds.left(), bounds.top(), obstacle.left() - bounds.left(), bounds.height()),
        QRect(obstacle.right() + 1, bounds.top(), bounds.right() - obstacle.right(), bounds.height()),
        QRect(bounds.left(), bounds.top(), bounds.width(), obstacle.top() - bounds.top()),
        QRect(bounds.left(), obstacle.bottom() + 1, bounds.width(), bounds.bottom() - obstacle.bottom()),
    ]
    anchor = owner.bottomRight() if not owner.isEmpty() else bounds.bottomRight()
    candidates = []
    for space in spaces:
        if space.width() < minimum.width() or space.height() < minimum.height():
            continue
        width = min(preferred.width(), space.width())
        height = min(preferred.height(), space.height())
        x = max(space.left(), min(anchor.x() - width - gap, space.right() - width + 1))
        y = max(space.top(), min(anchor.y() - height - gap, space.bottom() - height + 1))
        rect = QRect(x, y, width, height)
        distance = (rect.bottomRight() - anchor).manhattanLength()
        candidates.append((width * height, -distance, rect))
    return max(candidates, key=lambda item: item[:2])[2] if candidates else None
