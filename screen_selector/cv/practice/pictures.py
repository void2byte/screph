"""Image previews whose source dimensions never become a layout minimum."""
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget


class PracticePicture(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = QImage()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

    def minimumSizeHint(self):
        return QSize(self.fontMetrics().averageCharWidth() * 12, self.fontMetrics().height() * 6)

    def sizeHint(self):
        return self.minimumSizeHint() * 2

    def set_image(self, image):
        self.image = QImage() if image is None else image
        self.update()

    def paintEvent(self, event):
        del event
        if self.image.isNull():
            return
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        rect = QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                      size.width(), size.height())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(rect, self.image)
        painter.end()
