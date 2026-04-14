"""
Модуль для диалога настройки горячих клавиш.
"""

import logging
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QComboBox, QPushButton

from screen_selector.tray.hotkeys import HOTKEY_MAPPING

# Настройка логгера
logger = logging.getLogger(__name__)


class HotkeySettingsDialog(QDialog):
    """Диалог настройки горячих клавиш"""

    def __init__(self, parent=None, current_hotkey="Alt+Shift+E"):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Настройка горячих клавиш"))
        self.resize(400, 150)

        self.current_hotkey = current_hotkey
        self.init_ui()
        self.retranslate_ui()

    def init_ui(self):
        """Инициализация интерфейса"""
        self.layout = QVBoxLayout(self)

        # Настройка горячей клавиши для выделения элементов
        self.element_label = QLabel()
        self.layout.addWidget(self.element_label)

        # Добавляем выпадающий список с предустановленными комбинациями
        self.combo_box = QComboBox()
        self.combo_box.addItems(list(HOTKEY_MAPPING.keys()))

        # Устанавливаем текущее значение
        index = self.combo_box.findText(self.current_hotkey)
        if index >= 0:
            self.combo_box.setCurrentIndex(index)

        self.layout.addWidget(self.combo_box)

        # Кнопка сохранения
        self.save_button = QPushButton()
        self.save_button.clicked.connect(self.accept)
        self.layout.addWidget(self.save_button)

    def get_selected_hotkey(self):
        """Возвращает выбранное сочетание клавиш"""
        return self.combo_box.currentText()

    def retranslate_ui(self):
        """Обновляет тексты в диалоговом окне."""
        self.setWindowTitle(self.tr("Настройка горячих клавиш"))
        self.element_label.setText(
            self.tr("Выберите сочетание клавиш для выделения элементов на экране:")
        )
        self.save_button.setText(self.tr("Сохранить"))
