"""Operation-local OCR selection guidance and managed runtime navigation."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget


class OCRRuntimeInfo(QWidget):
    dependency_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.description = QLabel(self)
        self.description.setTextFormat(Qt.TextFormat.PlainText)
        self.description.setWordWrap(True)
        self.description.setObjectName("ocrEngineModelGuidance")
        layout.addWidget(self.description)
        self.open_button = QPushButton(self)
        self.open_button.setObjectName("ocrNeuralRuntimeDependencies")
        self.open_button.clicked.connect(
            lambda: self.dependency_requested.emit("ocr.neural.runtime")
        )
        layout.addWidget(self.open_button)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.description.setText(self.tr(
            "Движок и модель выбираются в параметрах операции Text / OCR и сохраняются "
            "в схеме обработки, включая цепочки и графы.\n"
            "Модели RapidOCR: PP-OCRv6 tiny и small — английский (EN); "
            "PP-OCRv5 Cyrillic — русский и английский (RU/EN). "
            "По умолчанию RapidOCR работает на CPU; потоки и устройство выполнения "
            "задаются ниже для этого компьютера. "
            "Пакеты и модели скачиваются отдельно при установке через «Компоненты и среды» "
            "или по запросу агенту. По умолчанию выбран Small; новые операции используют "
            "последний выбранный движок в текущем режиме обработки.\n"
            "Путь и языки на вкладке Tesseract, а также psm, oem и dpi в параметрах операции относятся только к Tesseract. "
            "Масштаб, предобработка, инверсия и порог уверенности применяются к обоим движкам."
        ))
        self.open_button.setText(self.tr("RapidOCR: компоненты и среды…"))
        self.open_button.setToolTip(self.tr(
            "Проверить готовность, скачать или восстановить RapidOCR"
        ))
