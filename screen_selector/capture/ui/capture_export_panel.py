"""Export and auto-save panel for capture UI."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.shared.translation import TranslationManager


class CaptureExportPanel(QWidget):
    """Shows export actions that are still relevant for frame-based capture."""

    export_png_clicked = Signal()
    clear_frames_clicked = Signal()
    auto_save_toggled = Signal(bool)

    def __init__(
        self,
        translation_manager: Optional[TranslationManager] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.translation_manager = translation_manager
        self.export_toggle_btn: Optional[QPushButton] = None
        self.export_content: Optional[QWidget] = None
        self.export_png_btn: Optional[QPushButton] = None
        self.clear_frames_btn: Optional[QPushButton] = None
        self.auto_save_checkbox: Optional[QCheckBox] = None
        self.export_progress: Optional[QProgressBar] = None
        self.export_expanded = False
        self._main_layout: Optional[QVBoxLayout] = None
        self._content_layout: Optional[QVBoxLayout] = None
        self._buttons_layout: Optional[QHBoxLayout] = None
        self._auto_save_layout: Optional[QHBoxLayout] = None
        self._compact_mode = False
        self._setup_ui()
        self.retranslate_ui()

    def tr(self, text: str) -> str:
        if self.translation_manager:
            return self.translation_manager.translate(text)
        return text

    def _setup_ui(self):
        self._main_layout = QVBoxLayout(self)
        self._main_layout.setContentsMargins(4, 4, 4, 4)
        self._main_layout.setSpacing(4)

        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(0, 0, 0, 0)
        self.export_toggle_btn = QPushButton()
        self.export_toggle_btn.setStyleSheet(
            "QPushButton { text-align: left; font-weight: bold; "
            "border: 1px solid gray; padding: 4px; }"
        )
        self.export_toggle_btn.clicked.connect(self._toggle_export_group)
        header_layout.addWidget(self.export_toggle_btn)
        header_layout.addStretch()
        self._main_layout.addLayout(header_layout)

        self.export_content = QWidget()
        self._content_layout = QVBoxLayout(self.export_content)
        self._content_layout.setContentsMargins(6, 2, 2, 2)
        self._content_layout.setSpacing(4)

        self._buttons_layout = QHBoxLayout()
        self._buttons_layout.setContentsMargins(0, 0, 0, 0)
        self._buttons_layout.setSpacing(4)

        self.export_png_btn = QPushButton()
        self.export_png_btn.setEnabled(False)
        self.export_png_btn.clicked.connect(self.export_png_clicked.emit)
        self._buttons_layout.addWidget(self.export_png_btn)

        self.clear_frames_btn = QPushButton()
        self.clear_frames_btn.setEnabled(False)
        self.clear_frames_btn.clicked.connect(self.clear_frames_clicked.emit)
        self._buttons_layout.addWidget(self.clear_frames_btn)

        self._buttons_layout.addStretch()
        self._content_layout.addLayout(self._buttons_layout)

        self._auto_save_layout = QHBoxLayout()
        self._auto_save_layout.setContentsMargins(0, 0, 0, 0)
        self.auto_save_checkbox = QCheckBox()
        self.auto_save_checkbox.toggled.connect(self.auto_save_toggled.emit)
        self._auto_save_layout.addWidget(self.auto_save_checkbox)
        self._auto_save_layout.addStretch()
        self._content_layout.addLayout(self._auto_save_layout)

        self.export_progress = QProgressBar()
        self.export_progress.setVisible(False)
        self._content_layout.addWidget(self.export_progress)

        self._main_layout.addWidget(self.export_content)
        self.export_content.setVisible(False)

    def set_compact_mode(self, enabled: bool = True) -> None:
        self._compact_mode = bool(enabled)
        if self._main_layout is not None:
            self._main_layout.setContentsMargins(
                2 if self._compact_mode else 4,
                2 if self._compact_mode else 4,
                2 if self._compact_mode else 4,
                2 if self._compact_mode else 4,
            )
            self._main_layout.setSpacing(2 if self._compact_mode else 4)
        if self._content_layout is not None:
            self._content_layout.setContentsMargins(
                4 if self._compact_mode else 6,
                2,
                2,
                2,
            )
            self._content_layout.setSpacing(2 if self._compact_mode else 4)
        if self._buttons_layout is not None:
            self._buttons_layout.setSpacing(2 if self._compact_mode else 4)
        max_height = 24 if self._compact_mode else 16777215
        for widget in (
            self.export_toggle_btn,
            self.export_png_btn,
            self.clear_frames_btn,
            self.auto_save_checkbox,
            self.export_progress,
        ):
            if widget is not None:
                widget.setMaximumHeight(max_height)

    def _toggle_export_group(self):
        self.export_expanded = not self.export_expanded
        if self.export_content:
            self.export_content.setVisible(self.export_expanded)
        self._update_toggle_text()

    def _update_toggle_text(self):
        if not self.export_toggle_btn:
            return
        prefix = "[-]" if self.export_expanded else "[+]"
        self.export_toggle_btn.setText(self.tr(f"{prefix} Экспорт"))

    def retranslate_ui(self):
        self._update_toggle_text()

        if self.export_toggle_btn:
            self.export_toggle_btn.setToolTip(
                self.tr("Показать или скрыть параметры экспорта")
            )
        if self.export_png_btn:
            self.export_png_btn.setText(self.tr("Экспорт PNG"))
            self.export_png_btn.setToolTip(
                self.tr("Сохранить все кадры в изображения PNG")
            )
        if self.clear_frames_btn:
            self.clear_frames_btn.setText(self.tr("Очистить кадры"))
            self.clear_frames_btn.setToolTip(
                self.tr("Удалить все кадры из текущей сессии")
            )
        if self.auto_save_checkbox:
            self.auto_save_checkbox.setText(
                self.tr("Автосохранение каждые 100 кадров")
            )
            self.auto_save_checkbox.setToolTip(
                self.tr("Автоматически сохранять PNG-кадры через заданный интервал")
            )

    def set_frames_available(self, has_frames: bool, is_recording: bool):
        can_export = has_frames and not is_recording
        if self.export_png_btn:
            self.export_png_btn.setEnabled(can_export)
        if self.clear_frames_btn:
            self.clear_frames_btn.setEnabled(can_export)

    def set_auto_save(self, enabled: bool):
        if not self.auto_save_checkbox:
            return
        self.auto_save_checkbox.blockSignals(True)
        self.auto_save_checkbox.setChecked(enabled)
        self.auto_save_checkbox.blockSignals(False)

    def show_export_progress(self, visible: bool = True):
        if not self.export_progress:
            return
        self.export_progress.setVisible(visible)
        if visible:
            self.export_progress.setValue(0)

    def update_export_progress(self, value: int, maximum: int = 100):
        if not self.export_progress:
            return
        self.export_progress.setMaximum(maximum)
        self.export_progress.setValue(value)
