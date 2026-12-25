#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Widgets for frame-sequence capture settings."""

from __future__ import annotations

from dataclasses import asdict

from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from ui_common.icons import themed_icon

from ..domain.capture_settings import ImageSeriesSettings
from .encoding_help import JPEG_QUALITIES, PNG_LEVELS, CaptureEncodingHelpDialog, number

# A detailed tooltip stays long enough to be read.
DETAILED_TOOLTIP_MS = 60_000


class FastCaptureSettingsWidget(QWidget):
    """Settings form for frame-by-frame capture."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        self._encoding_help_dialog = None

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.form_layout = QFormLayout()

        self._setup_widgets()
        self.layout.addLayout(self.form_layout)
        self.layout.addWidget(self._build_encoding_group())
        self.layout.addWidget(self._build_processing_group())
        self.layout.addWidget(self._build_series_group())
        self.layout.addStretch()

        self._apply_tooltips()
        self._connect_signals()
        self._sync_visibility()

    def _setup_widgets(self):
        self.info_label = QLabel(
            self.tr(
                "Эти параметры влияют на кодирование и сохранение серии кадров на диск."
            )
        )
        self.info_label.setWordWrap(True)
        self.form_layout.addRow(self.info_label)

    def _build_encoding_group(self) -> QGroupBox:
        encoding_group = QGroupBox(self.tr("Формат и кодирование"))
        encoding_layout = QFormLayout(encoding_group)

        self.format_combo = QComboBox()
        self.format_combo.addItem("PNG", "png")
        self.format_combo.addItem("JPEG", "jpeg")

        self.png_compression_spin = QSpinBox()
        self.png_compression_spin.setRange(0, 9)
        self.png_compression_spin.setValue(0)

        self.jpeg_quality_slider = QSlider(Qt.Horizontal)
        self.jpeg_quality_slider.setRange(1, 100)
        self.jpeg_quality_slider.setValue(ImageSeriesSettings().jpg_quality)
        self.jpeg_quality_label = QLabel(f"{self.jpeg_quality_slider.value()}%")

        self.strip_alpha_checkbox = QCheckBox(
            self.tr("Убирать alpha-канал перед сохранением")
        )
        self.strip_alpha_checkbox.setChecked(True)

        self.encoding_help_button = QToolButton()
        self.encoding_help_button.setObjectName("captureEncodingHelpButton")
        self.encoding_help_button.setAutoRaise(True)
        self.encoding_help_button.setIcon(themed_icon("question"))
        self.encoding_help_button.clicked.connect(self.show_encoding_help)
        format_row = QHBoxLayout()
        format_row.addWidget(self.format_combo, 1)
        format_row.addWidget(self.encoding_help_button)
        encoding_layout.addRow(self.tr("Формат:"), format_row)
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
        processing_layout.addRow(self.grayscale_checkbox)
        processing_layout.addRow(self.tr("Канал:"), self.channel_combo)
        return processing_group

    def _build_series_group(self) -> QGroupBox:
        series_group = QGroupBox(self.tr("Серия кадров"))
        series_layout = QFormLayout(series_group)

        self.max_frames_spin = QSpinBox()
        # Preserve valid owner settings up to QSpinBox's native integer ceiling.
        self.max_frames_spin.setRange(1, 2**31 - 1)
        self.max_frames_spin.setValue(1000)

        self.auto_cleanup_checkbox = QCheckBox(
            self.tr("Автоматически чистить старые серии")
        )
        self.auto_cleanup_checkbox.setChecked(True)

        self.filename_template_edit = QLineEdit()
        self.filename_template_edit.setPlaceholderText(
            "capture_{timestamp}_{index:06d}"
        )
        series_layout.addRow(self.tr("Лимит кадров:"), self.max_frames_spin)
        series_layout.addRow(self.auto_cleanup_checkbox)
        series_layout.addRow(
            self.tr("Шаблон имени файла:"), self.filename_template_edit
        )
        return series_group

    def _apply_tooltips(self) -> None:
        self.info_label.setToolTip(
            self.tr(
                "Эти настройки применяются к кадрам, сохранённым как серия изображений, и к экспорту кадров."
            )
        )
        self._apply_encoding_tooltips()
        self.strip_alpha_checkbox.setToolTip(
            self.tr(
                "Удалять alpha-канал перед записью. Это уменьшает размер файлов и избегает несовместимости с JPEG."
            )
        )
        self.grayscale_checkbox.setToolTip(
            self.tr(
                "Сохранять кадры в оттенках серого. Полезно для некоторых CV-пайплайнов и уменьшает объем данных."
            )
        )
        self.channel_combo.setToolTip(
            self.tr(
                "Оставить только один цветовой канал в результирующих кадрах. Недоступно, если включены оттенки серого."
            )
        )
        self.max_frames_spin.setToolTip(
            self.tr(
                "Максимальное количество кадров в одной серии. После достижения лимита новые кадры не должны бесконечно раздувать запись."
            )
        )
        self.auto_cleanup_checkbox.setToolTip(
            self.tr(
                "Автоматически удалять временные серии, когда они больше не нужны текущей сессии."
            )
        )
        self.filename_template_edit.setToolTip(
            self.tr(
                "Шаблон имени файлов серии. Можно использовать placeholders {timestamp} и {index}."
            )
        )

    @staticmethod
    def _detailed_tooltip(title: str, lines) -> str:
        """Rich tooltip: a heading and one paragraph per consequence."""
        body = "".join(f"<p>{escape(line)}</p>" for line in lines)
        return f"<qt><p><big><b>{escape(title)}</b></big></p>{body}</qt>"

    def _apply_encoding_tooltips(self) -> None:
        """Say what each compression choice costs; the full numbers are in the help window."""
        locale = self.locale()
        png = {level: (size, encode, rate) for level, size, encode, rate in PNG_LEVELS}
        jpeg = {quality: (size, encode, change) for quality, size, encode, change in JPEG_QUALITIES}
        more = self.tr("Все числа и влияние на распознавание — по кнопке со знаком вопроса.")

        self.format_combo.setToolTip(self._detailed_tooltip(
            self.tr("Формат файлов кадра"), (
                self.tr("PNG — без потерь: кадр сохраняется пиксель в пиксель. Нужен для кадров, "
                        "с которых делают разметку и на которых проверяют распознавание."),
                self.tr("JPEG — с потерями: файл в несколько раз меньше и пишется быстрее, но "
                        "пиксели меняются. Подходит для просмотра, отчётов и архива."),
                more,
            )))
        png_tooltip = self._detailed_tooltip(
            self.tr("PNG: без потерь"), (
                self.tr("Картинка одна и та же при любом уровне сжатия; меняются размер файла "
                        "и время записи."),
                self.tr("Кадр 1920×1032: {zero} МБ на уровне 0, {one} МБ на уровне 1.").format(
                    zero=number(locale, png[0][0], 2), one=number(locale, png[1][0], 2)),
                self.tr("Выбирайте для разметки и проверки распознавания."),
            ))
        jpeg_tooltip = self._detailed_tooltip(
            self.tr("JPEG: с потерями"), (
                self.tr("Кадр 1920×1032 при качестве 95: {size} МБ, запись {time} мс — меньше "
                        "и быстрее любого PNG.").format(
                    size=number(locale, jpeg[95][0], 2), time=number(locale, jpeg[95][1])),
                self.tr("Цвет сохраняется в полном разрешении (4:4:4). Прозрачность не сохраняется."),
                self.tr("Для разметки и проверки распознавания не подходит: цветовые привязки и "
                        "сравнение по контурам на таких кадрах дают другой результат."),
            ))
        for value, tooltip in (("png", png_tooltip), ("jpeg", jpeg_tooltip)):
            index = self.format_combo.findData(value)
            if index != -1:
                self.format_combo.setItemData(index, tooltip, Qt.ItemDataRole.ToolTipRole)

        level_line = self.tr("Уровень {level}: {size} МБ на кадр, запись {time} мс, успевает за "
                             "{rate} кадров в секунду.")
        self.png_compression_spin.setToolTip(self._detailed_tooltip(
            self.tr("Уровень сжатия PNG"), (
                self.tr("Картинка не меняется; уровень задаёт размер файла и время записи кадра "
                        "1920×1032."),
                *(level_line.format(
                    level=level, size=number(locale, png[level][0], 2),
                    time=number(locale, png[level][1]),
                    rate=number(locale, png[level][2], 0 if png[level][2] >= 2 else 1),
                ) for level in (0, 1, 3, 9)),
                self.tr("Если кадры приходят чаще, чем успевают записываться, запись "
                        "останавливается с сообщением «диск не успевает за записью»."),
                more,
            )))
        quality_line = self.tr("Качество {quality}: {size} МБ на кадр, пиксель меняется не больше "
                               "чем на {change} из 255.")
        quality_tooltip = self._detailed_tooltip(
            self.tr("Качество JPEG"), (
                self.tr("Чем ниже качество, тем меньше файл и тем сильнее меняются пиксели кадра "
                        "1920×1032."),
                *(quality_line.format(
                    quality=quality, size=number(locale, jpeg[quality][0], 2), change=jpeg[quality][2],
                ) for quality in (98, 95, 90, 80)),
                self.tr("Ниже 90 для кадров интерфейса не подходит: ошибок распознавания на таких "
                        "кадрах заметно больше."),
                more,
            ))
        self.jpeg_quality_slider.setToolTip(quality_tooltip)
        self.jpeg_quality_label.setToolTip(quality_tooltip)

        help_label = self.tr("Справка о формате и сжатии кадров")
        self.encoding_help_button.setAccessibleName(help_label)
        self.encoding_help_button.setToolTip(self._detailed_tooltip(help_label, (
            self.tr("Открывает окно с размерами, временем записи и влиянием каждого варианта "
                    "на распознавание."),
        )))
        for control in (self.format_combo, self.png_compression_spin,
                        self.jpeg_quality_slider, self.jpeg_quality_label):
            control.setToolTipDuration(DETAILED_TOOLTIP_MS)

    def show_encoding_help(self) -> None:
        """Open the reference window; it stays open beside the settings."""
        dialog = self._encoding_help_dialog
        if dialog is None or not isValid(dialog):
            dialog = CaptureEncodingHelpDialog(self.window())
            self._encoding_help_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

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
