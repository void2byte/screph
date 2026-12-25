"""Explicit review and irreversible additional masking of a window-region image."""

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ui_common.agent_dialogs import mark_human_only


class ImageMaskCanvas(QWidget):
    mask_requested = Signal(object)

    def __init__(self, image, parent=None):
        super().__init__(parent)
        self.setObjectName("feedbackImageMaskCanvas")
        self.image = image.copy()
        self._origin = None
        self._drag = QRect()
        self.setMinimumSize(240, 180)

    def image_rect(self):
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRect(QPoint((self.width() - size.width()) // 2,
                            (self.height() - size.height()) // 2), size)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), self.palette().base())
            painter.drawImage(self.image_rect(), self.image)
            if not self._drag.isEmpty():
                painter.setPen(QPen(self.palette().highlight().color(), 2))
                painter.drawRect(self._drag)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.image_rect().contains(event.position().toPoint()):
            self._origin = event.position().toPoint()
            self._drag = QRect()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._origin is not None:
            self._drag = QRect(self._origin, event.position().toPoint()).normalized().intersected(self.image_rect())
            self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._origin is not None and event.button() == Qt.MouseButton.LeftButton:
            drawn = self.image_rect()
            chosen = QRect(self._origin, event.position().toPoint()).normalized().intersected(drawn)
            self._origin = None
            self._drag = QRect()
            if not chosen.isEmpty():
                scale_x, scale_y = self.image.width() / drawn.width(), self.image.height() / drawn.height()
                pixel = QRectF((chosen.x() - drawn.x()) * scale_x,
                               (chosen.y() - drawn.y()) * scale_y,
                               chosen.width() * scale_x, chosen.height() * scale_y).toAlignedRect()
                painter = QPainter(self.image)
                painter.fillRect(pixel, Qt.GlobalColor.black)
                painter.end()
                self.mask_requested.emit(pixel)
            self.update()
        event.accept()


class MediaReview(QDialog):
    approve_requested = Signal(object, int)

    def __init__(self, capture, parent=None):
        super().__init__(parent)
        self.setObjectName("feedbackImageReview")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(720, 560)
        self.mask_count = capture.mask_count
        root = QVBoxLayout(self)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.description)
        self.canvas = ImageMaskCanvas(capture.image, self)
        self.canvas.mask_requested.connect(self._masked)
        root.addWidget(self.canvas, 1)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.status)
        row = QHBoxLayout()
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("feedbackDiscardImage")
        self.cancel_button.clicked.connect(self.reject)
        self.approve_button = QPushButton(self)
        self.approve_button.setObjectName("feedbackApproveImage")
        mark_human_only(self.approve_button)
        self.approve_button.clicked.connect(self._approve)
        row.addWidget(self.cancel_button)
        row.addStretch(1)
        row.addWidget(self.approve_button)
        root.addLayout(row)
        self.retranslate_ui()

    def _masked(self, _rect):
        self.mask_count += 1
        self.approve_button.setEnabled(self.mask_count <= 4096)

    def _approve(self):
        self.set_busy(True)
        self.approve_requested.emit(self.canvas.image.copy(), self.mask_count)

    def set_busy(self, busy):
        self.canvas.setEnabled(not busy)
        self.approve_button.setEnabled(not busy and self.mask_count <= 4096)
        self.status.setText(self.tr("Подготовка одобренного изображения…") if busy else "")

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Просмотр изображения для поддержки"))
        self.description.setText(self.tr("Это повторная отрисовка выбранной области окна. Поля ввода закрыты. Проверьте изображение и выделите мышью дополнительные сведения, которые нужно скрыть. Только после нажатия «Приложить изображение» оно сохранится в черновике."))
        self.cancel_button.setText(self.tr("Закрыть без добавления"))
        self.approve_button.setText(self.tr("Приложить изображение"))
        self.canvas.setAccessibleName(self.tr("Изображение; выделите прямоугольник для скрытия сведений"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
