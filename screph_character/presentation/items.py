"""Scene-only presentation layers; input continues to belong to the source widget."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QGraphicsObject


class SnapshotItem(QGraphicsObject):
    def __init__(self, pixmap, parent):
        super().__init__(parent)
        self.pixmap = pixmap
        self.rect = QRectF()
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        # The source's visibility belongs to its presentation owner, independent
        # of the rig's power-transition opacity.
        self.setFlag(QGraphicsObject.GraphicsItemFlag.ItemIgnoresParentOpacity, True)
        self.setZValue(1)

    def set_rect(self, rect):
        if rect != self.rect:
            self.prepareGeometryChange()
            self.rect = QRectF(rect)
            self.update()

    def boundingRect(self):
        return self.rect.adjusted(-3, -3, 3, 5)

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 45))
        painter.drawRoundedRect(self.rect.translated(0, 3), 4, 4)
        painter.drawPixmap(self.rect, self.pixmap, QRectF(self.pixmap.rect()))


class HandOverlay(QGraphicsObject):
    """The same rig's hands, drawn above its carried item, without a second pose."""
    def __init__(self, robot):
        super().__init__(robot)
        self.robot = robot
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(2)
        self._bounds = QRectF(-155, -145, 310, 280)
        self.hide()

    def sync_bounds(self):
        """Declare extended carry hands before painting an overhead grip."""
        bounds = (QRectF(-155, -145, 310, 280) if self.robot.arm_reach <= 1.
                  else self.robot.boundingRect())
        if bounds != self._bounds:
            self.prepareGeometryChange()
            self._bounds = QRectF(bounds)
            self.update()

    def boundingRect(self):
        # Hands have a fixed local envelope. The parent's exhaust bounds can
        # change independently and cannot silently change this item's bounds.
        return QRectF(self._bounds)

    def paint(self, painter, option, widget=None):
        painter.setOpacity(painter.opacity()*self.robot.power_frame.shell_opacity)
        self.robot.paint_hands(painter)
