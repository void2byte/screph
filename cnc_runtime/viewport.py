"""Camera image viewport; one transform owns painting and pointer coordinates."""
from PySide6 import QtCore, QtGui, QtWidgets as W


class ImageViewport(W.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 320)
        self.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setAccessibleName(self.tr("Рабочая область камеры"))
        self.image = QtGui.QImage()
        self.zoom = 1.0
        self.offset = QtCore.QPointF()
        self.pan = None
        self.empty_text = None

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.LanguageChange:
            self.setAccessibleName(self.tr("Рабочая область камеры"))
            self.update()
        super().changeEvent(event)

    def set_image(self, image):
        if self.image.size() != image.size():
            self.fit()
        self.image = image
        self.update()

    def fit(self):
        self.zoom = 1.0
        self.offset = QtCore.QPointF()
        self.update()

    def image_rect(self):
        if self.image.isNull():
            return QtCore.QRectF()
        scale = min(self.width()/self.image.width(), self.height()/self.image.height()) * self.zoom
        size = QtCore.QSizeF(self.image.width()*scale, self.image.height()*scale)
        return QtCore.QRectF(QtCore.QPointF((self.width()-size.width())/2,
                              (self.height()-size.height())/2)+self.offset, size)

    def source_position(self, position):
        rect = self.image_rect()
        if rect.isEmpty() or not rect.contains(position):
            return None
        return ((position.x()-rect.x())*self.image.width()/rect.width(),
                (position.y()-rect.y())*self.image.height()/rect.height())

    def paintEvent(self, event):
        with QtGui.QPainter(self) as painter:
            painter.fillRect(self.rect(), self.palette().brush(QtGui.QPalette.Base))
            if self.image.isNull():
                painter.setPen(self.palette().color(QtGui.QPalette.Text))
                painter.drawText(self.rect().adjusted(24,24,-24,-24), QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap,
                                 self.empty_text or self.tr("Настройте камеру и загрузите калибровку стола\nв параметрах процесса"))
            else:
                painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
                painter.drawImage(self.image_rect(), self.image)

    def wheelEvent(self, event):
        if self.image.isNull():
            return
        factor = 1.2 if event.angleDelta().y() > 0 else 1/1.2
        new_zoom = max(1.0, min(12.0, self.zoom*factor))
        factor = new_zoom/self.zoom
        center = QtCore.QPointF(self.width()/2,self.height()/2)
        self.offset = self.offset*factor + (event.position()-center)*(1-factor)
        self.zoom = new_zoom
        if self.zoom == 1:
            self.offset = QtCore.QPointF()
        self.update()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.MiddleButton:
            self.pan = (event.position(), QtCore.QPointF(self.offset))
            event.accept()

    def mouseMoveEvent(self, event):
        if self.pan:
            self.offset = self.pan[1] + event.position()-self.pan[0]
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MiddleButton:
            self.pan = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == QtCore.Qt.MiddleButton:
            self.fit()
