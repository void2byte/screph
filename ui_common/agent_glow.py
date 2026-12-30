"""The agent's frame accent, in logical screen pixels on every surface."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen


def agent_ink(alpha=255):
    # The system highlight already belongs to the person's playhead and selections.
    return QColor(246, 57, 78, alpha)


def draw_unreviewed_dot(painter: QPainter, center: QPointF, radius: float = 3.5) -> None:
    """Like the dot of an unread message: a person has not looked at this work of an agent yet."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(QPen(QColor(0, 0, 0, 160), max(1., radius / 2.5)))
    painter.setBrush(agent_ink())
    painter.drawEllipse(center, radius, radius)
    painter.restore()


def draw_agent_border(painter: QPainter, rect: QRectF, depth: float) -> None:
    """Fade inward from the perimeter without tinting the centre of the image."""
    depth = min(depth, rect.width() / 3., rect.height() / 3.)
    if depth < 1:
        return
    painter.save()
    x, y, w, h = rect.getRect()
    for band, dx, dy in (
        (QRectF(x, y, w, depth), 0, depth),
        (QRectF(x, y + h - depth, w, depth), 0, -depth),
        (QRectF(x, y, depth, h), depth, 0),
        (QRectF(x + w - depth, y, depth, h), -depth, 0),
    ):
        start = band.topLeft() if dx + dy > 0 else band.bottomRight()
        fade = QLinearGradient(start, start + QPointF(dx, dy))
        fade.setColorAt(0., agent_ink(170))
        fade.setColorAt(.32, agent_ink(68))
        fade.setColorAt(1., agent_ink(0))
        painter.fillRect(band, fade)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(agent_ink(213), 1.4))
    painter.drawRect(rect.adjusted(.7, .7, -.7, -.7))
    painter.restore()


def draw_agent_cursor(painter: QPainter, strip: QRectF, x: float) -> None:
    """Mark one exact position even when many frames share one thumbnail."""
    painter.save()
    painter.setClipRect(strip, Qt.ClipOperation.IntersectClip)
    spread = 10.
    fade = QLinearGradient(x - spread, 0., x + spread, 0.)
    for stop, alpha in ((0., 0), (.35, 75), (.5, 194), (.65, 75), (1., 0)):
        fade.setColorAt(stop, agent_ink(alpha))
    painter.fillRect(QRectF(x - spread, strip.top(), 2 * spread, strip.height()), fade)
    painter.setPen(QPen(agent_ink(), 2.))
    painter.drawLine(QPointF(x, strip.top()), QPointF(x, strip.bottom()))
    painter.restore()
