"""
Вкладка настроек приложения в системном трее
"""

import os
import sys
import logging
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QCheckBox,
    QPushButton,
    QGroupBox,
    QFileDialog,
    QScrollArea,
)
from PySide6.QtCore import Qt, QEvent

from gui.base_tab import BaseTab
from settings_modules.settings_manager import SettingsManager
from translation_manager import get_translation_manager
from utils.app_paths import get_runtime_file

# Настройка логирования
logger = logging.getLogger(__name__)


class TrayAppTab(BaseTab):
    """Вкладка настроек приложения в системном трее"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings_manager = SettingsManager.instance()

        # Инициализация UI
        self.setup_ui()

    def setup_ui(self):
        """Настройка интерфейса"""
        # Используем self.layout от BaseTab
        self.layout.setContentsMargins(0, 0, 0, 0)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # Группа основных настроек
        self.main_group = QGroupBox(self.tr("Основные настройки трея"))
        main_layout = QVBoxLayout()

        # Настройка автозапуска в трее
        autostart_layout = QHBoxLayout()
        self.autostart_label = QLabel(self.tr("Автозапуск в трее:"))
        self.autostart_checkbox = QCheckBox()
        self.autostart_checkbox.setChecked(
            self.settings_manager.get_setting(
                "tray.autostart", False, expected_type=bool
            )
        )
        autostart_layout.addWidget(self.autostart_label)
        autostart_layout.addWidget(self.autostart_checkbox)
        autostart_layout.addStretch()

        # Настройка директории для сохранения
        save_dir_layout = QHBoxLayout()
        self.save_dir_label = QLabel(self.tr("Директория сохранения:"))
        stored_save_dir = self.settings_manager.get_setting(
            "tray.save_dir",
            os.fspath(get_runtime_file("tray", "autosave")),
            expected_type=str,
        )
        self.save_dir_edit = QLineEdit(str(stored_save_dir))
        self.save_dir_button = QPushButton(self.tr("Обзор..."))
        save_dir_layout.addWidget(self.save_dir_label)
        save_dir_layout.addWidget(self.save_dir_edit)
        save_dir_layout.addWidget(self.save_dir_button)

        # Настройка горячих клавиш
        hotkey_layout = QHBoxLayout()
        self.hotkey_label = QLabel(self.tr("Горячая клавиша для захвата:"))
        stored_hotkey = self.settings_manager.get_setting(
            "tray.hotkey", "Ctrl+Alt+S", expected_type=str
        )
        self.hotkey_edit = QLineEdit(str(stored_hotkey))
        hotkey_layout.addWidget(self.hotkey_label)
        hotkey_layout.addWidget(self.hotkey_edit)
        hotkey_layout.addStretch()

        # Настройка «Закрывать программу при закрытии окна»
        close_on_exit_layout = QHBoxLayout()
        self.close_on_exit_label = QLabel(self.tr("Закрывать программу при закрытии окна:"))
        self.close_on_exit_checkbox = QCheckBox()
        self.close_on_exit_checkbox.setChecked(
            self.settings_manager.get_setting(
                "tray.close_app_on_window_close", True, expected_type=bool
            )
        )
        close_on_exit_layout.addWidget(self.close_on_exit_label)
        close_on_exit_layout.addWidget(self.close_on_exit_checkbox)
        close_on_exit_layout.addStretch()

        # Добавляем виджеты в макет
        main_layout.addLayout(autostart_layout)
        main_layout.addLayout(save_dir_layout)
        main_layout.addLayout(hotkey_layout)
        main_layout.addLayout(close_on_exit_layout)

        # Устанавливаем макет для группы
        self.main_group.setLayout(main_layout)

        # Добавляем группу в content layout
        content_layout.addWidget(self.main_group)

        # Добавляем растягивающийся виджет
        content_layout.addStretch(1)

        # Завершаем scroll area
        scroll.setWidget(content)
        self.layout.addWidget(scroll)

        # Подключаем сигналы
        self.connect_signals()

    def connect_signals(self):
        """Подключение сигналов"""
        # Подключаем кнопку выбора директории сохранения
        self.save_dir_button.clicked.connect(self.on_save_dir_button_clicked)
        self.autostart_checkbox.toggled.connect(self._sync_tray_settings_to_manager)
        self.save_dir_edit.editingFinished.connect(self._sync_tray_settings_to_manager)
        self.hotkey_edit.editingFinished.connect(self._sync_tray_settings_to_manager)
        self.close_on_exit_checkbox.toggled.connect(self._sync_tray_settings_to_manager)

    def on_save_dir_button_clicked(self):
        """Обработчик нажатия кнопки выбора директории сохранения"""
        directory = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите директорию для сохранения")
        )
        if directory:
            self.save_dir_edit.setText(directory)
            self._sync_tray_settings_to_manager()

    def _sync_tray_settings_to_manager(self):
        if not self.settings_manager:
            return
        self.settings_manager.set_setting(
            "tray.autostart", self.autostart_checkbox.isChecked()
        )
        self.settings_manager.set_setting("tray.save_dir", self.save_dir_edit.text())
        self.settings_manager.set_setting("tray.hotkey", self.hotkey_edit.text())
        self.settings_manager.set_setting(
            "tray.close_app_on_window_close",
            self.close_on_exit_checkbox.isChecked(),
        )

    def load_config(self, config_data):
        """Загрузка настроек из конфигурации

        Args:
            config_data: Словарь с настройками
        """
        try:
            stored_autostart = self.settings_manager.get_setting(
                "tray.autostart", None, expected_type=bool
            )
            if stored_autostart is not None:
                self.autostart_checkbox.setChecked(bool(stored_autostart))
            elif "TRAY_APP" in config_data and "autostart" in config_data["TRAY_APP"]:
                self.autostart_checkbox.setChecked(config_data["TRAY_APP"]["autostart"])

            stored_save_dir = self.settings_manager.get_setting(
                "tray.save_dir", "", expected_type=str
            )
            if stored_save_dir:
                self.save_dir_edit.setText(str(stored_save_dir))

            stored_hotkey = self.settings_manager.get_setting(
                "tray.hotkey", "", expected_type=str
            )
            if stored_hotkey:
                self.hotkey_edit.setText(str(stored_hotkey))
            elif "TRAY_APP" in config_data and "hotkey" in config_data["TRAY_APP"]:
                self.hotkey_edit.setText(str(config_data["TRAY_APP"]["hotkey"]))

            stored_close_on_exit = self.settings_manager.get_setting(
                "tray.close_app_on_window_close", None, expected_type=bool
            )
            if stored_close_on_exit is not None:
                self.close_on_exit_checkbox.setChecked(bool(stored_close_on_exit))
            elif "TRAY_APP" in config_data and "close_app_on_window_close" in config_data["TRAY_APP"]:
                self.close_on_exit_checkbox.setChecked(config_data["TRAY_APP"]["close_app_on_window_close"])

            self._sync_tray_settings_to_manager()
            logger.debug("Настройки трея загружены из настроек")
        except Exception as e:
            logger.error(f"Ошибка при загрузке настроек трея: {str(e)}", exc_info=True)

    def get_config(self):
        """Получение текущих настроек

        Returns:
            dict: Словарь с настройками
        """
        self._sync_tray_settings_to_manager()
        return {
            "TRAY_APP": {
                "autostart": self.autostart_checkbox.isChecked(),
                "save_dir": self.save_dir_edit.text(),
                "hotkey": self.hotkey_edit.text(),
                "close_app_on_window_close": self.close_on_exit_checkbox.isChecked(),
            }
        }

    def retranslate_ui(self):
        """Обновление переводов интерфейса"""
        try:
            # Обновляем заголовок группы
            self.main_group.setTitle(self.tr("Основные настройки трея"))

            # Обновляем метки и кнопки
            self.autostart_label.setText(self.tr("Автозапуск в трее:"))
            self.save_dir_label.setText(self.tr("Директория сохранения:"))
            self.save_dir_button.setText(self.tr("Обзор..."))
            self.hotkey_label.setText(self.tr("Горячая клавиша для захвата:"))
            self.close_on_exit_label.setText(self.tr("Закрывать программу при закрытии окна:"))

            logger.debug("Tray app tab UI retranslated")

        except Exception as e:
            logger.error(f"Error retranslating tray app tab UI: {e}")
