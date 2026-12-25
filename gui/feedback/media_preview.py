"""View bytes verified by the immutable media owner, without GUI-thread file I/O."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout

from .media_review import ImageMaskCanvas


class MediaPreview(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("feedbackStoredImagePreview")
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.resize(720, 560)
        self._failed = False
        self._canvas = None
        self.root = QVBoxLayout(self)
        self.status = QLabel(self.tr("Проверка изображения…"), self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.root.addWidget(self.status)
        self.close_button = QPushButton(self.tr("Закрыть"), self)
        self.close_button.clicked.connect(self.close)
        self.root.addWidget(self.close_button)
        self.retranslate_ui()

    def show_image(self, image):
        self.status.hide()
        canvas = ImageMaskCanvas(image, self)
        canvas.setObjectName("feedbackStoredImageCanvas")
        canvas.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        canvas.setAccessibleName(self.tr("Точное изображение из вложения"))
        self.root.insertWidget(0, canvas, 1)
        self._canvas = canvas

    def show_error(self):
        self._failed = True
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Изображение во вложении"))
        self.close_button.setText(self.tr("Закрыть"))
        self.status.setText(self.tr("Изображение недоступно или изменено. Его отправка будет заблокирована.")
                            if self._failed else self.tr("Проверка изображения…"))
        if self._canvas is not None:
            self._canvas.setAccessibleName(self.tr("Точное изображение из вложения"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
