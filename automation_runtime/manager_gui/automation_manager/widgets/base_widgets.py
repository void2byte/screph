"""
Basic widgets: ImagePreviewWidget, LogPanel.
Moved from the old widgets.py for compatibility.
"""

from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import QLabel, QGroupBox, QVBoxLayout, QTextEdit, QPushButton


class ImagePreviewWidget(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(260, 180)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet(
            "QLabel {"
            "background-color: palette(base);"
            "border: 1px solid palette(mid);"
            "border-radius: 4px;"
            "}"
        )
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setText(self.tr("Нет изображения"))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def set_image(self, image: np.ndarray, description: str = ""):
        if image is None:
            self.setText(self.tr("Нет изображения"))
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
        super().__init__(parent)
        self._max_lines = max_lines
        self._setup_ui()
        self.retranslate_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet(
            "QTextEdit {"
            "background-color: palette(base);"
            "color: palette(text);"
            "font-family: Consolas, monospace;"
            "font-size: 11px;"
            "}"
        )
        layout.addWidget(self.log_text)
        # The clear button has been moved to LogToolbar

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Лог"))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
    
    def log(self, message: str):
        self.log_text.append(message)
        self._trim_log()
        scrollbar = self.log_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
    
    def clear(self):
        """Clears the log."""
        self.log_text.clear()
    
    def toPlainText(self) -> str:
        """Returns the log text."""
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
