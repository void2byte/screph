#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Widgets for frame-sequence capture settings."""

from __future__ import annotations

from dataclasses import asdict

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..domain.capture_settings import ImageSeriesSettings


class FastCaptureSettingsWidget(QWidget):
    """Settings form for frame-by-frame capture."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.form_layout = QFormLayout()

        self._setup_widgets()
        self.layout.addLayout(self.form_layout)
        self.layout.addWidget(self._build_encoding_group())
        self.layout.addWidget(self._build_processing_group())
        self.layout.addWidget(self._build_series_group())
        self.layout.addStretch()

        self._connect_signals()
        self._sync_visibility()

    def _setup_widgets(self):
        info_label = QLabel(
            self.tr(
                "Эти параметры влияют на захват серии кадров в RAM и на диск."
            )
        )
        info_label.setWordWrap(True)
        self.form_layout.addRow(info_label)

    def _build_encoding_group(self) -> QGroupBox:
        encoding_group = QGroupBox(self.tr("Формат и кодирование"))
        encoding_layout = QFormLayout(encoding_group)

        self.format_combo = QComboBox()
        self.format_combo.addItem("PNG", "png")
        self.format_combo.addItem("JPEG", "jpeg")

        self.png_compression_spin = QSpinBox()
        self.png_compression_spin.setRange(0, 9)
        self.png_compression_spin.setValue(0)
        self.png_compression_spin.setToolTip(
            self.tr("0 = PNG без сжатия, 9 = максимальное сжатие")
        )

        self.jpeg_quality_slider = QSlider(Qt.Horizontal)
        self.jpeg_quality_slider.setRange(1, 100)
        self.jpeg_quality_slider.setValue(90)
        self.jpeg_quality_slider.setToolTip(
            self.tr("Качество JPEG: 100 ближе к lossless, но файл больше")
        )
        self.jpeg_quality_label = QLabel(f"{self.jpeg_quality_slider.value()}%")

        self.strip_alpha_checkbox = QCheckBox(
            self.tr("Убирать alpha-канал перед сохранением")
        )
        self.strip_alpha_checkbox.setChecked(True)

        encoding_layout.addRow(self.tr("Формат:"), self.format_combo)
        encoding_layout.addRow(
            self.tr("PNG compression level:"), self.png_compression_spin
        )
        encoding_layout.addRow(
            self.tr("Качество JPEG:"), self.jpeg_quality_slider
        )
        encoding_layout.addRow("", self.jpeg_quality_label)
        encoding_layout.addRow(self.strip_alpha_checkbox)
        return encoding_group

    def _build_processing_group(self) -> QGroupBox:
        processing_group = QGroupBox(self.tr("Подготовка изображения"))
        processing_layout = QFormLayout(processing_group)

        self.grayscale_checkbox = QCheckBox(
            self.tr("Преобразовать в оттенки серого")
        )

        self.channel_combo = QComboBox()
        self.channel_combo.addItem(self.tr("Без фильтра"), "none")
        self.channel_combo.addItem(self.tr("Красный (R)"), "r")
        self.channel_combo.addItem(self.tr("Зеленый (G)"), "g")
        self.channel_combo.addItem(self.tr("Синий (B)"), "b")
        self.channel_combo.setToolTip(
            self.tr("Оставить только один цветовой канал в результирующих кадрах")
        )

        processing_layout.addRow(self.grayscale_checkbox)
        processing_layout.addRow(self.tr("Канал:"), self.channel_combo)
        return processing_group

    def _build_series_group(self) -> QGroupBox:
        series_group = QGroupBox(self.tr("Серия кадров"))
        series_layout = QFormLayout(series_group)

        self.max_frames_spin = QSpinBox()
        self.max_frames_spin.setRange(1, 1_000_000)
        self.max_frames_spin.setValue(1000)

        self.auto_cleanup_checkbox = QCheckBox(
            self.tr("Автоматически чистить старые серии")
        )
        self.auto_cleanup_checkbox.setChecked(True)

        self.filename_template_edit = QLineEdit()
        self.filename_template_edit.setPlaceholderText(
            "capture_{timestamp}_{index:06d}"
        )
        self.filename_template_edit.setToolTip(
            self.tr("Можно использовать placeholders {timestamp} и {index}")
        )

        series_layout.addRow(self.tr("Лимит кадров:"), self.max_frames_spin)
        series_layout.addRow(self.auto_cleanup_checkbox)
        series_layout.addRow(
            self.tr("Шаблон имени файла:"), self.filename_template_edit
        )
        return series_group

    def _connect_signals(self):
        self.format_combo.currentIndexChanged.connect(self._emit_settings)
        self.png_compression_spin.valueChanged.connect(self._emit_settings)
        self.jpeg_quality_slider.valueChanged.connect(
            self._emit_settings_on_quality_change
        )
        self.strip_alpha_checkbox.stateChanged.connect(self._emit_settings)
        self.grayscale_checkbox.stateChanged.connect(self._emit_settings)
        self.channel_combo.currentIndexChanged.connect(self._emit_settings)
        self.max_frames_spin.valueChanged.connect(self._emit_settings)
        self.auto_cleanup_checkbox.stateChanged.connect(self._emit_settings)
        self.filename_template_edit.textChanged.connect(self._emit_settings)

    def _emit_settings_on_quality_change(self, value: int):
        self.jpeg_quality_label.setText(f"{value}%")
        self._emit_settings()

    def _sync_visibility(self):
        is_png = self.format_combo.currentData() == "png"
        self.png_compression_spin.setEnabled(is_png)
        self.jpeg_quality_slider.setEnabled(not is_png)
        self.jpeg_quality_label.setEnabled(not is_png)
        self.channel_combo.setEnabled(not self.grayscale_checkbox.isChecked())

    def _emit_settings(self):
        self._sync_visibility()
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))

    def get_settings(self) -> ImageSeriesSettings:
        template = self.filename_template_edit.text().strip()
        if not template:
            template = ImageSeriesSettings().filename_template
        return ImageSeriesSettings(
            format=str(self.format_combo.currentData() or "png"),
            png_compression_level=self.png_compression_spin.value(),
            jpg_quality=self.jpeg_quality_slider.value(),
            grayscale=self.grayscale_checkbox.isChecked(),
            channel=str(self.channel_combo.currentData() or "none"),
            strip_alpha=self.strip_alpha_checkbox.isChecked(),
            max_frames=self.max_frames_spin.value(),
            auto_cleanup=self.auto_cleanup_checkbox.isChecked(),
            filename_template=template,
        )

    def set_settings(self, settings: ImageSeriesSettings):
        self._updating_ui = True
        try:
            format_index = self.format_combo.findData(settings.format)
            if format_index != -1:
                self.format_combo.setCurrentIndex(format_index)

            self.png_compression_spin.setValue(settings.png_compression_level)
            self.jpeg_quality_slider.setValue(settings.jpg_quality)
            self.jpeg_quality_label.setText(f"{settings.jpg_quality}%")
            self.strip_alpha_checkbox.setChecked(settings.strip_alpha)
            self.grayscale_checkbox.setChecked(settings.grayscale)

            channel_index = self.channel_combo.findData(settings.channel)
            if channel_index != -1:
                self.channel_combo.setCurrentIndex(channel_index)
            else:
                self.channel_combo.setCurrentIndex(0)

            self.max_frames_spin.setValue(settings.max_frames)
            self.auto_cleanup_checkbox.setChecked(settings.auto_cleanup)
            self.filename_template_edit.setText(settings.filename_template)
        finally:
            self._updating_ui = False
            self._sync_visibility()
