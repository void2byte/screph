"""
Базовые виджеты: ImagePreviewWidget, LogPanel.
Перенесены из старого widgets.py для совместимости.
"""

from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import QLabel, QGroupBox, QVBoxLayout, QTextEdit, QPushButton


class ImagePreviewWidget(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(260, 180)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            "QLabel {"
            "background-color: #2d2d2d;"
            "border: 1px solid #555;"
            "border-radius: 4px;"
            "}"
        )
        self.setText("Нет изображения")

    def set_image(self, image: np.ndarray, description: str = ""):
        if image is None:
            self.setText("Нет изображения")
            self.setPixmap(QPixmap())
            return

        if len(image.shape) == 3:
            image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        else:
            image_rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)

        h, w = image_rgb.shape[:2]
        bytes_per_line = 3 * w
        q_image = QImage(
            image_rgb.data,
            w,
            h,
            bytes_per_line,
            QImage.Format_RGB888,
        )
        pixmap = QPixmap.fromImage(q_image)
        scaled = pixmap.scaled(
            self.size(),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        self.setPixmap(scaled)
        if description:
            self.setToolTip(description)


class LogPanel(QGroupBox):
    def __init__(self, parent=None, max_lines: int = 2000):
        super().__init__("Лог", parent)
        self._max_lines = max_lines
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet(
            "QTextEdit {"
            "background-color: #1e1e1e;"
            "color: #d4d4d4;"
            "font-family: Consolas, monospace;"
            "font-size: 11px;"
            "}"
        )
        layout.addWidget(self.log_text)
        # Кнопка очистки перенесена в LogToolbar
    
    def log(self, message: str):
        self.log_text.append(message)
        self._trim_log()
        scrollbar = self.log_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
    
    def clear(self):
        """Очищает лог."""
        self.log_text.clear()
    
    def toPlainText(self) -> str:
        """Возвращает текст лога."""
        return self.log_text.toPlainText()

    def _trim_log(self):
        doc = self.log_text.document()
        if doc.blockCount() <= self._max_lines:
            return
        cursor = QTextCursor(doc)
        cursor.movePosition(QTextCursor.Start)
        while doc.blockCount() > self._max_lines:
            cursor.select(QTextCursor.LineUnderCursor)
            cursor.removeSelectedText()
            cursor.deleteChar()
