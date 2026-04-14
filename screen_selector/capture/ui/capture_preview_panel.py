"""Detached preview window for capture sources and playback frames."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from screen_selector.shared.translation import TranslationManager


class _ScaledPreviewLabel(QLabel):
    """Preview surface that scales the current pixmap to the available size."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pixmap: Optional[QPixmap] = None
        self._placeholder = ""
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setWordWrap(True)
        self.setStyleSheet(
            "QLabel {"
            " border: 1px solid #6b7280;"
            " border-radius: 8px;"
            " background: #0f172a;"
            " color: #e2e8f0;"
            " padding: 12px;"
            "}"
        )

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self._pixmap = None
        self.setPixmap(QPixmap())
        self.setText(text)

    def set_preview(self, pixmap: Optional[QPixmap]) -> None:
        self._pixmap = pixmap if pixmap is not None and not pixmap.isNull() else None
        self._update_display()

    def has_preview(self) -> bool:
        return self._pixmap is not None and not self._pixmap.isNull()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_display()

    def _update_display(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            self.setPixmap(QPixmap())
            self.setText(self._placeholder)
            return
        scaled = self._pixmap.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.setText("")
        self.setPixmap(scaled)


class CapturePreviewPanel(QWidget):
    """Standalone preview window that can be opened on demand."""

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.preview_label: Optional[_ScaledPreviewLabel] = None
        self.status_label: Optional[QLabel] = None
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.resize(960, 640)
        self._setup_ui()
        self.retranslate_ui()

    def tr(self, text: str) -> str:
        if self.translation_manager:
            return self.translation_manager.translate(text)
        return text

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.preview_label = _ScaledPreviewLabel(self)
        layout.addWidget(self.preview_label, 1)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("QLabel { color: #6b7280; }")
        layout.addWidget(self.status_label)

    def show_preview_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.hide()
        event.accept()

    def set_preview(self, pixmap: Optional[QPixmap]) -> None:
        if self.preview_label:
            self.preview_label.set_preview(pixmap)

    def clear_preview(self, text: Optional[str] = None) -> None:
        if self.preview_label:
            self.preview_label.set_placeholder(
                text or self.tr("Выберите источник или начните запись")
            )

    def set_status(self, text: str) -> None:
        if self.status_label:
            self.status_label.setText(text)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Превью захвата"))
        if self.preview_label and not self.preview_label.has_preview():
            self.clear_preview()
        if self.status_label and not self.status_label.text():
            self.status_label.setText(self.tr("Источник не активен"))
