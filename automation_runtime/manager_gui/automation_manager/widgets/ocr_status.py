"""
OCR Status: Индикатор доступности OCR и выбор языка.
"""

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QLabel,
    QComboBox,
)


class OcrStatusWidget(QWidget):
    """Индикатор статуса OCR и выбор языка."""
    
    language_changed = Signal(str)
    _status_ready = Signal(bool, str)
    
    LANGUAGES = [
        ("rus", "Русский"),
        ("eng", "English"),
        ("rus+eng", "Русский + English"),
    ]
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._ocr_available = False
        self._setup_ui()
        self._status_ready.connect(self._apply_status)
        self._check_ocr_async()
    
    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        # Status indicator
        self.status_label = QLabel("⚫ OCR")
        self.status_label.setToolTip("Статус OCR не проверен")
        layout.addWidget(self.status_label)
        
        # Language selector
        self.lang_combo = QComboBox()
        self.lang_combo.setFixedWidth(150)
        for code, name in self.LANGUAGES:
            self.lang_combo.addItem(name, code)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        layout.addWidget(self.lang_combo)
    
    def _check_ocr_async(self):
        thread = threading.Thread(target=self._check_ocr_worker, daemon=True)
        thread.start()

    def _check_ocr_worker(self):
        try:
            import pytesseract
            pytesseract.get_tesseract_version()
            self._status_ready.emit(True, "Tesseract OCR доступен")
        except Exception as e:
            self._status_ready.emit(False, f"OCR недоступен: {e}")

    def _apply_status(self, available: bool, tooltip: str):
        self._ocr_available = available
        self.status_label.setText("🟢 OCR" if available else "🔴 OCR")
        self.status_label.setToolTip(tooltip)
        self.lang_combo.setEnabled(available)
    
    def _on_language_changed(self, index: int):
        code = self.lang_combo.itemData(index)
        if code:
            self.language_changed.emit(code)
    
    # Публичные методы
    def is_ocr_available(self) -> bool:
        """Проверяет доступность OCR."""
        return self._ocr_available
    
    def get_language(self) -> str:
        """Возвращает текущий выбранный язык."""
        return self.lang_combo.currentData() or "rus"
    
    def set_language(self, lang: str):
        """Устанавливает язык."""
        for i in range(self.lang_combo.count()):
            if self.lang_combo.itemData(i) == lang:
                self.lang_combo.setCurrentIndex(i)
                break
    
    def refresh_status(self):
        """Перепроверяет статус OCR."""
        self._check_ocr_async()
