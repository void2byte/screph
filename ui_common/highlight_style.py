"""High-contrast presentation frames shared by every live UI highlight."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPen


BLUE = QColor("#298cff")
YELLOW = QColor("#ffe16a")
FRAME_STROKE = 7.0
FRAME_OUTSET = FRAME_STROKE / 2 + 1


def highlight_frame(rectangle: QRectF, bounds: QRectF) -> QRectF:
    """Expand around the object; only obstructed sides move to a visible edge."""
    if not rectangle.isValid() or not bounds.isValid():
        return QRectF()
    half_stroke = FRAME_STROKE / 2
    frame = rectangle.adjusted(-FRAME_OUTSET, -FRAME_OUTSET, FRAME_OUTSET, FRAME_OUTSET)
    frame.setLeft(max(frame.left(), bounds.left() + half_stroke))
    frame.setTop(max(frame.top(), bounds.top() + half_stroke))
    frame.setRight(min(frame.right(), bounds.right() - half_stroke))
    frame.setBottom(min(frame.bottom(), bounds.bottom() - half_stroke))
    return frame if frame.isValid() else QRectF()


def paint_highlight(painter: QPainter, rectangle: QRectF, *, bounds: QRectF,
                    opacity=1.0, selected=False):
    frame = highlight_frame(rectangle, bounds)
    if not frame.isValid():
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(opacity)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    radius = min(3, frame.width() / 3, frame.height() / 3)
    painter.setPen(QPen(QColor("#142433"), FRAME_STROKE))
    painter.drawRoundedRect(frame, radius, radius)
    gradient = QLinearGradient(frame.topLeft(), frame.topRight())
    gradient.setColorAt(0, YELLOW)
    gradient.setColorAt(.5, BLUE)
    gradient.setColorAt(1, YELLOW)
    pen = QPen(gradient, 3)
    if selected:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.drawRoundedRect(frame, radius, radius)
    painter.restore()
