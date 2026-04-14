"""
Модуль с виджетом настроек пользовательского интерфейса.
"""

import logging
import os
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QDoubleSpinBox,
    QLineEdit,
    QGroupBox,
    QCheckBox,
    QPushButton,
    QFileDialog,
    QColorDialog,
    QSizePolicy,
    QFormLayout,
    QScrollArea,
)
from PySide6.QtGui import QColor

from settings_modules.tabs.base_settings_tab import BaseSettingsTab
from utils.app_paths import get_runtime_file

logger = logging.getLogger(__name__)


class UISettingsTab(BaseSettingsTab):
    """Вкладка настроек пользовательского интерфейса"""

    def __init__(self, settings_manager, parent=None):
        """
        Инициализация вкладки настроек пользовательского интерфейса

        Args:
            settings_manager: Менеджер настроек
            parent: Родительский виджет
        """
        super().__init__(settings_manager, parent)
        self.highlight_color = QColor("#FF0000")  # Красный по умолчанию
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

        # Группа настроек выделения
        self.highlight_group = QGroupBox(self.tr("Настройки выделения"))
        highlight_layout = QFormLayout()
        highlight_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.highlight_group.setLayout(highlight_layout)

        # Цвет выделения
        self.color_label = QLabel(self.tr("Цвет выделения:"))
        self.color_button = QPushButton()
        self.color_button.setFixedSize(24, 24)
        self.color_button.setStyleSheet(
            f"background-color: {self.highlight_color.name()}; border: 1px solid gray;"
        )
        self.color_button.clicked.connect(self._select_color)
        self.color_value = QLabel(self.highlight_color.name())
        color_field = QWidget()
        _color_field_layout = QHBoxLayout(color_field)
        _color_field_layout.setContentsMargins(0, 0, 0, 0)
        _color_field_layout.setSpacing(8)
        _color_field_layout.addWidget(self.color_button)
        _color_field_layout.addWidget(self.color_value)
        _color_field_layout.addStretch()
        highlight_layout.addRow(self.color_label, color_field)

        # Настройка ширины границы выделения
        self.border_label = QLabel(self.tr("Ширина границы (px):"))
        self.border_spin = QSpinBox()
        self.border_spin.setRange(1, 10)
        self.border_spin.setSingleStep(1)
        highlight_layout.addRow(self.border_label, self.border_spin)

        layout.addWidget(self.highlight_group)

        # Группа настроек сохранения
        self.save_group = QGroupBox(self.tr("Настройки сохранения"))
        save_layout = QFormLayout()
        save_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.save_group.setLayout(save_layout)

        # Каталог для автоматического сохранения
        self.path_label = QLabel(self.tr("Каталог автосохранения:"))
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.browse_button = QPushButton(self.tr("Обзор..."))
        self.browse_button.clicked.connect(self._browse_save_path)
        path_field = QWidget()
        _path_field_layout = QHBoxLayout(path_field)
        _path_field_layout.setContentsMargins(0, 0, 0, 0)
        _path_field_layout.setSpacing(8)
        _path_field_layout.addWidget(self.path_edit)
        _path_field_layout.addWidget(self.browse_button)
        save_layout.addRow(self.path_label, path_field)

        # Запоминать последний каталог сохранения
        self.remember_path = QCheckBox(
            self.tr("Запоминать последний каталог сохранения")
        )
        save_layout.addRow(self.remember_path)

        layout.addWidget(self.save_group)

        # Группа настроек лупы
        self.magnifier_group = QGroupBox(self.tr("Настройки лупы"))
        magnifier_layout = QFormLayout()
        magnifier_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.magnifier_group.setLayout(magnifier_layout)

        # Включение/выключение лупы
        self.enable_magnifier = QCheckBox(self.tr("Включить лупу"))
        magnifier_layout.addRow(self.enable_magnifier)

        # Размер лупы
        self.magnifier_size_label = QLabel(self.tr("Размер лупы (px):"))
        self.magnifier_size_spin = QSpinBox()
        self.magnifier_size_spin.setRange(50, 500)
        self.magnifier_size_spin.setSingleStep(10)
        magnifier_layout.addRow(self.magnifier_size_label, self.magnifier_size_spin)

        # Коэффициент увеличения
        self.magnifier_zoom_label = QLabel(self.tr("Коэффициент увеличения:"))
        self.magnifier_zoom_spin = QDoubleSpinBox()
        self.magnifier_zoom_spin.setRange(1.0, 10.0)
        self.magnifier_zoom_spin.setSingleStep(0.5)
        self.magnifier_zoom_spin.setDecimals(1)
        magnifier_layout.addRow(self.magnifier_zoom_label, self.magnifier_zoom_spin)

        # Включение/выключение сетки
        self.enable_grid = QCheckBox(self.tr("Показывать сетку в лупе"))
        magnifier_layout.addRow(self.enable_grid)

        layout.addWidget(self.magnifier_group)
        layout.addStretch()

        # Подключаем сигналы
        self.border_spin.valueChanged.connect(self._on_settings_changed)
        self.path_edit.textChanged.connect(self._on_settings_changed)
        self.remember_path.toggled.connect(self._on_settings_changed)

        # Сигналы для лупы
        self.enable_magnifier.toggled.connect(self._on_settings_changed)
        self.magnifier_size_spin.valueChanged.connect(self._on_settings_changed)
        self.magnifier_zoom_spin.valueChanged.connect(self._on_settings_changed)
        self.enable_grid.toggled.connect(self._on_settings_changed)

        self.retranslate_ui()
        self._apply_layout_standards()

    def _load_settings(self):
        """Загрузка настроек"""
        # Цвет выделения
        color_str = self.settings_manager.get_setting("ui.highlight_color", "#FF0000")
        self.highlight_color = QColor(color_str)
        self.color_button.setStyleSheet(
            f"background-color: {self.highlight_color.name()}; border: 1px solid gray;"
        )
        self.color_value.setText(self.highlight_color.name())

        # Ширина границы
        self.border_spin.setValue(
            self.settings_manager.get_setting("ui.selection_border_width", 2)
        )

        # Путь автосохранения
        self.path_edit.setText(
            self.settings_manager.get_setting(
                "ui.auto_save_path",
                os.fspath(get_runtime_file("ui", "autosave")),
            )
        )

        # Запоминать путь
        self.remember_path.setChecked(
            self.settings_manager.get_setting("ui.remember_last_save_location", True)
        )

        # Настройки лупы
        self.enable_magnifier.setChecked(
            self.settings_manager.get_setting("magnifier.enabled", True)
        )
        self.magnifier_size_spin.setValue(
            self.settings_manager.get_setting("magnifier.size", 200)
        )
        self.magnifier_zoom_spin.setValue(
            self.settings_manager.get_setting("magnifier.zoom_factor", 2.0)
        )
        self.enable_grid.setChecked(
            self.settings_manager.get_setting("magnifier.grid_enabled", True)
        )

    def _select_color(self):
        """Открывает диалог выбора цвета"""
        color = QColorDialog.getColor(
            self.highlight_color, self, self.tr("Выберите цвет выделения")
        )
        if color.isValid():
            self.highlight_color = color
            self.color_button.setStyleSheet(
                f"background-color: {color.name()}; border: 1px solid gray;"
            )
            self.color_value.setText(color.name())
            self._on_settings_changed()

    def _browse_save_path(self):
        """Открывает диалог выбора каталога для автосохранения"""
        dir_path = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите каталог для автосохранения"), self.path_edit.text()
        )
        if dir_path:
            self.path_edit.setText(dir_path)

    def _on_settings_changed(self):
        """Обработчик изменения настроек"""
        settings = {
            "ui": {
                "highlight_color": self.highlight_color.name(),
                "selection_border_width": self.border_spin.value(),
                "auto_save_path": self.path_edit.text(),
                "remember_last_save_location": self.remember_path.isChecked(),
            },
            "magnifier": {
                "enabled": self.enable_magnifier.isChecked(),
                "size": self.magnifier_size_spin.value(),
                "zoom_factor": self.magnifier_zoom_spin.value(),
                "grid_enabled": self.enable_grid.isChecked(),
            },
        }
        self.settings_changed.emit(settings)

    def get_settings(self) -> dict:
        """Получение текущих настроек вкладки"""
        return {
            "ui": {
                "highlight_color": self.highlight_color.name(),
                "selection_border_width": self.border_spin.value(),
                "auto_save_path": self.path_edit.text(),
                "remember_last_save_location": self.remember_path.isChecked(),
            },
            "magnifier": {
                "enabled": self.enable_magnifier.isChecked(),
                "size": self.magnifier_size_spin.value(),
                "zoom_factor": self.magnifier_zoom_spin.value(),
                "grid_enabled": self.enable_grid.isChecked(),
            },
        }

    def retranslate_ui(self):
        """Обновляет переводы интерфейса"""
        # Обновляем тексты групп
        self.highlight_group.setTitle(self.tr("Настройки выделения"))
        self.save_group.setTitle(self.tr("Настройки сохранения"))
        self.magnifier_group.setTitle(self.tr("Настройки лупы"))

        # Обновляем метки
        self.color_label.setText(self.tr("Цвет выделения:"))
        self.border_label.setText(self.tr("Ширина границы (px):"))
        self.path_label.setText(self.tr("Каталог автосохранения:"))

        # Обновляем кнопки
        self.browse_button.setText(self.tr("Обзор..."))

        # Обновляем чекбокс
        self.remember_path.setText(self.tr("Запоминать последний каталог сохранения"))
        self.color_button.setToolTip(self.tr("Выбрать цвет выделения"))
        self.border_spin.setToolTip(self.tr("Толщина рамки выделения"))
        self.path_edit.setToolTip(self.tr("Каталог, куда сохранять файлы"))
        self.browse_button.setToolTip(self.tr("Выбрать каталог"))
        self.remember_path.setToolTip(self.tr("Запоминать последний выбранный каталог"))

        # Лупа
        self.enable_magnifier.setText(self.tr("Включить лупу"))
        self.magnifier_size_label.setText(self.tr("Размер лупы (px):"))
        self.magnifier_zoom_label.setText(self.tr("Коэффициент увеличения:"))
        self.enable_grid.setText(self.tr("Показывать сетку в лупе"))
        self.enable_magnifier.setToolTip(self.tr("Включает/выключает лупу"))
        self.magnifier_size_spin.setToolTip(self.tr("Размер окна лупы"))
        self.magnifier_zoom_spin.setToolTip(self.tr("Коэффициент увеличения"))
        self.enable_grid.setToolTip(self.tr("Показывать сетку поверх лупы"))

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (self.highlight_group, self.save_group, self.magnifier_group):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)
        self.path_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.browse_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
