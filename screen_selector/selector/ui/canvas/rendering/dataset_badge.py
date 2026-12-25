"""Dataset identity captions stay readable independently of region size/zoom."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPen


def draw_dataset_badge(
    painter,
    bounds: QRectF,
    caption: str,
    color: QColor,
    font,
    *,
    compact_caption: str | None = None,
    placement=None,
) -> None:
    if placement is not None and not placement.visible:
        return
    anchor = painter.worldTransform().mapRect(bounds)
    painter.save()
    painter.resetTransform()
    label_font = QFont(font)
    label_font.setPointSizeF(9.0)
    label_font.setBold(True)
    painter.setFont(label_font)
    metrics = painter.fontMetrics()
    shown_caption = (
        compact_caption
        if placement is not None and placement.compact and compact_caption
        else caption
    )
    lines = shown_caption.splitlines()
    viewport = QRectF(painter.viewport()).adjusted(2, 2, -2, -2)
    width = min(
        max(metrics.horizontalAdvance(line) for line in lines) + 12, viewport.width()
    )
    height = metrics.height() * len(lines) + 8
    placed = placement is not None
    if placed:
        left, top, width, height = placement.rect
    else:
        left = max(viewport.left(), min(anchor.left(), viewport.right() - width))
        top = anchor.top() - height - 3
    if not placed and top < viewport.top():
        top = anchor.top() + 3
    if not placed:
        top = max(viewport.top(), min(top, viewport.bottom() - height))
    plate = QRectF(left, top, width, height)
    painter.setPen(QPen(color, 1.2))
    painter.setBrush(QColor(17, 24, 39, 235))
    painter.drawRoundedRect(plate, 3, 3)
    painter.setPen(QColor("white"))
    for index, line in enumerate(lines):
        text_rect = QRectF(
            left + 6, top + 4 + index * metrics.height(), width - 12, metrics.height()
        )
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            metrics.elidedText(
                line, Qt.TextElideMode.ElideRight, max(1, int(width - 12))
            ),
        )
    painter.restore()


def dataset_badge_hit_test(placements: dict[str, object], point: QPointF) -> str | None:
    """Return the element key whose last placed badge contains ``point``."""
    x, y = float(point.x()), float(point.y())
    for key, placement in placements.items():
        if not placement.visible:
            continue
        left, top, width, height = placement.rect
        if left <= x <= left + width and top <= y <= top + height:
            return key
    return None
