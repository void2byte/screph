"""
Модуль с виджетом настроек файлов и форматирования.
"""

import logging
import datetime
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QCheckBox,
    QGroupBox,
    QLineEdit,
    QRadioButton,
    QButtonGroup,
    QSlider,
    QPushButton,
    QSizePolicy,
    QFormLayout,
    QWidget,
    QScrollArea,
)

logger = logging.getLogger(__name__)


class FileSettingsTab(QWidget):
    """Вкладка настроек файлов"""

    settings_changed = Signal(dict)

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Инициализация интерфейса"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)

        layout = QVBoxLayout(content)

        # Группа настроек имени файла
        self.naming_group = QGroupBox(self.tr("Именование файлов"))
        naming_layout = QFormLayout()
        naming_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.naming_group.setLayout(naming_layout)

        # Добавление временной метки
        self.add_timestamp = QCheckBox(
            self.tr("Добавлять временную метку к имени файла")
        )
        naming_layout.addRow(self.add_timestamp)

        # Формат временной метки
        self.timestamp_label = QLabel(self.tr("Формат временной метки:"))
        self.timestamp_format = QLineEdit()
        self.timestamp_preview = QLabel()
        naming_layout.addRow(self.timestamp_label, self.timestamp_format)

        # Предпросмотр временной метки
        self.preview_label = QLabel(self.tr("Пример:"))
        naming_layout.addRow(self.preview_label, self.timestamp_preview)

        # Создание подпапок по дате
        self.create_subdirs = QCheckBox(self.tr("Создавать подпапки по дате"))
        naming_layout.addRow(self.create_subdirs)

        layout.addWidget(self.naming_group)

        # Группа настроек формата файла
        self.format_group_widget = QGroupBox(self.tr("Формат изображения"))
        format_layout = QFormLayout()
        format_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.format_group_widget.setLayout(format_layout)

        # Выбор формата
        self.format_group = QButtonGroup(self)
        self.png_format = QRadioButton(self.tr("PNG (без потерь)"))
        self.jpg_format = QRadioButton(self.tr("JPEG (с сжатием)"))

        format_layout.addRow(self.png_format)
        format_layout.addRow(self.jpg_format)

        self.format_group.addButton(self.png_format)
        self.format_group.addButton(self.jpg_format)

        # Настройки JPEG
        self.jpeg_label = QLabel(self.tr("Качество JPEG:"))
        self.jpeg_quality = QSlider(Qt.Orientation.Horizontal)
        self.jpeg_quality.setRange(0, 100)
        self.jpeg_quality.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.jpeg_quality.setTickInterval(10)

        self.quality_label = QLabel("90%")
        self.jpeg_quality.valueChanged.connect(
            lambda v: self.quality_label.setText(f"{v}%")
        )
        jpeg_field = QWidget()
        _jpeg_layout = QHBoxLayout(jpeg_field)
        _jpeg_layout.setContentsMargins(0, 0, 0, 0)
        _jpeg_layout.setSpacing(8)
        _jpeg_layout.addWidget(self.jpeg_quality)
        _jpeg_layout.addWidget(self.quality_label)
        format_layout.addRow(self.jpeg_label, jpeg_field)

        layout.addWidget(self.format_group_widget)
        layout.addStretch()

        # Подключение сигналов
        self.add_timestamp.toggled.connect(self._on_settings_changed)
        self.timestamp_format.textChanged.connect(self._update_timestamp_preview)
        self.timestamp_format.textChanged.connect(self._on_settings_changed)
        self.create_subdirs.toggled.connect(self._on_settings_changed)
        self.png_format.toggled.connect(self._on_settings_changed)
        self.jpg_format.toggled.connect(self._on_settings_changed)
        self.jpeg_quality.valueChanged.connect(self._on_settings_changed)

        self.retranslate_ui()
        self._apply_layout_standards()

    def _load_settings(self):
        """Загрузка настроек"""
        # Настройки временной метки
        self.add_timestamp.setChecked(
            self.settings_manager.get_setting("files.add_timestamp", True)
        )
        self.timestamp_format.setText(
            self.settings_manager.get_setting("files.timestamp_format", "%Y%m%d_%H%M%S")
        )
        self._update_timestamp_preview()

        # Подпапки по дате
        self.create_subdirs.setChecked(
            self.settings_manager.get_setting("files.create_subdirs_by_date", False)
        )

        # Формат изображения
        image_format = self.settings_manager.get_setting("files.image_format", "png")
        if image_format == "jpg":
            self.jpg_format.setChecked(True)
        else:
            self.png_format.setChecked(True)

        # Качество JPEG
        self.jpeg_quality.setValue(
            self.settings_manager.get_setting("files.jpg_quality", 90)
        )

        # Активация/деактивация слайдера качества в зависимости от формата
        self.jpeg_quality.setEnabled(image_format == "jpg")

    def _update_timestamp_preview(self):
        """Обновление предпросмотра временной метки"""
        try:
            timestamp = datetime.datetime.now().strftime(self.timestamp_format.text())
            self.timestamp_preview.setText(f"screenshot_{timestamp}.png")
            self.timestamp_preview.setStyleSheet("")
        except ValueError as e:
            self.timestamp_preview.setText(self.tr("Неверный формат!"))
            self.timestamp_preview.setStyleSheet("color: red;")

    def _on_settings_changed(self):
        """Обработчик изменения настроек"""
        # Активация/деактивация слайдера качества
        self.jpeg_quality.setEnabled(self.jpg_format.isChecked())

        settings = {
            "files": {
                "add_timestamp": self.add_timestamp.isChecked(),
                "timestamp_format": self.timestamp_format.text(),
                "create_subdirs_by_date": self.create_subdirs.isChecked(),
                "image_format": "jpg" if self.jpg_format.isChecked() else "png",
                "jpg_quality": self.jpeg_quality.value(),
            }
        }
        self.settings_changed.emit(settings)

    def retranslate_ui(self):
        """Обновляет переводы интерфейса"""
        # Обновляем тексты групп
        self.naming_group.setTitle(self.tr("Именование файлов"))
        self.format_group_widget.setTitle(self.tr("Формат изображения"))

        # Обновляем чекбоксы
        self.add_timestamp.setText(self.tr("Добавлять временную метку к имени файла"))
        self.create_subdirs.setText(self.tr("Создавать подпапки по дате"))

        # Обновляем метки
        self.timestamp_label.setText(self.tr("Формат временной метки:"))
        self.preview_label.setText(self.tr("Пример:"))
        self.jpeg_label.setText(self.tr("Качество JPEG:"))
        self.add_timestamp.setToolTip(self.tr("Добавлять дату/время в имя файла"))
        self.timestamp_format.setToolTip(self.tr("Формат по правилам strftime"))
        self.create_subdirs.setToolTip(self.tr("Создавать подпапки по дате"))
        self.png_format.setToolTip(self.tr("Без потерь"))
        self.jpg_format.setToolTip(self.tr("Сжатие с потерями"))
        self.jpeg_quality.setToolTip(self.tr("Качество JPEG (%)"))

        # Обновляем радиокнопки
        self.png_format.setText(self.tr("PNG (без потерь)"))
        self.jpg_format.setText(self.tr("JPEG (с сжатием)"))

        # Обновляем предпросмотр временной метки
        self._update_timestamp_preview()

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (self.naming_group, self.format_group_widget):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)
        self.timestamp_format.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.jpeg_quality.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.quality_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def get_settings(self) -> dict:
        """Получение текущих настроек вкладки"""
        return {
            "files": {
                "add_timestamp": self.add_timestamp.isChecked(),
                "timestamp_format": self.timestamp_format.text(),
                "create_subdirs_by_date": self.create_subdirs.isChecked(),
                "image_format": "jpg" if self.jpg_format.isChecked() else "png",
                "jpg_quality": self.jpeg_quality.value(),
            }
        }
