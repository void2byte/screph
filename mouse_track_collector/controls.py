"""Small game-menu controls, styled locally without application dependencies."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import QToolButton

from .sprites import MODE_COLORS


class ModeButton(QToolButton):
    """A cartridge-like tile: real check state, keyboard focus and a check badge."""

    def __init__(self, mode, icon, parent=None):
        super().__init__(parent)
        self.setObjectName(f"trackGameMode_{mode}")
        self.mode = mode
        self.setIcon(icon)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        extent = max(56, self.fontMetrics().height() * 3)
        return QSize(extent + 8, extent)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            color = QColor(MODE_COLORS[self.mode])
            box = QRectF(self.rect()).adjusted(3, 3, -3, -5)
            base = self.palette().color(QPalette.ColorRole.Base)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.palette().color(QPalette.ColorRole.Mid))
            painter.drawRoundedRect(box.translated(0, 3), 9, 9)
            painter.setBrush(base)
            painter.setPen(
                QPen(
                    (
                        color
                        if self.isChecked()
                        else self.palette().color(QPalette.ColorRole.Mid)
                    ),
                    3 if self.isChecked() else 1,
                )
            )
            if self.isDown():
                box.translate(0, 2)
            painter.drawRoundedRect(box, 9, 9)
            if self.underMouse() or self.isChecked():
                wash = QColor(color)
                wash.setAlpha(36 if self.isChecked() else 20)
                painter.fillRect(box.adjusted(5, 5, -5, -5), wash)
            extent = int(min(box.width(), box.height()) - 12)
            icon_box = QRectF(0, 0, extent, extent)
            icon_box.moveCenter(box.center())
            self.icon().paint(painter, icon_box.toRect())
            if self.isChecked():
                center = box.bottomRight() - QPointF(6, 6)
                painter.setBrush(color)
                painter.setPen(QPen(base, 1.5))
                painter.drawEllipse(center, 8, 8)
                painter.setPen(QPen(QColor("#24344d"), 2))
                painter.drawLine(center + QPointF(-4, 0), center + QPointF(-1, 3))
                painter.drawLine(center + QPointF(-1, 3), center + QPointF(4, -3))
            if self.hasFocus():
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(
                    QPen(
                        self.palette().color(QPalette.ColorRole.Text),
                        1,
                        Qt.PenStyle.DotLine,
                    )
                )
                painter.drawRoundedRect(
                    QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 11, 11
                )
