"""Read-only source image inspection shared by Agent and Learning dialogs."""

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView


class ImageRegionReview(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self._regions = ()
        self._staged = False
        self._region_items = {}

    @property
    def regions(self):
        return self._regions

    def set_staged_regions(self, staged: bool):
        self._staged = bool(staged)

    def _add_region(self, index, region, *, progress=1.0, label=""):
        colors = ("#ffbf69", "#00b6a0", "#5cabff", "#ee85b5", "#b9db6b")
        color = QColor(colors[index % len(colors)])
        pen = QPen(color, 2)
        pen.setCosmetic(True)
        bounds = region.bounds
        right = bounds.left + bounds.width * progress
        bottom = bounds.top + bounds.height * progress
        rect = QRectF(bounds.left, bounds.top, right - bounds.left, bottom - bounds.top)
        path = QPainterPath()
        if region.shape == "rect" or progress < 1.0:
            path.addRect(rect)
        elif region.shape == "ellipse":
            path.addEllipse(rect)
        else:
            path.moveTo(QPointF(*region.points[0]))
            for point in region.points[1:]:
                path.lineTo(QPointF(*point))
            path.closeSubpath()
        path_item = self.scene().addPath(path, pen)
        text_item = None
        if label:
            text_item = self.scene().addSimpleText(str(label))
            text_item.setBrush(color)
            text_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            text_item.setPos(bounds.left, bounds.top)
        self._region_items[index] = (path_item, text_item)

    def show_image(self, image, regions=()):
        self.scene().clear()
        self._region_items.clear()
        self._regions = tuple(regions)
        self.scene().addPixmap(QPixmap.fromImage(image))
        self.scene().setSceneRect(0, 0, image.width(), image.height())
        if not self._staged:
            for index, region in enumerate(self._regions):
                self._add_region(index, region, label=str(index + 1))
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def reveal_region(self, index, progress=1.0, label=""):
        if not 0 <= index < len(self._regions):
            raise IndexError(index)
        progress = float(progress)
        if not 0.0 <= progress <= 1.0:
            raise ValueError("progress must be between 0 and 1")
        old = self._region_items.pop(index, None)
        if old:
            for item in old:
                if item is not None:
                    self.scene().removeItem(item)
                    del item
        self._add_region(index, self._regions[index], progress=progress, label=label)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
