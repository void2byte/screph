#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Window selection tab of the WindowCommander application.
Allows choosing Windows windows to interact with.
"""

from ui_common import notifications

import os
import sys
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QTextEdit,
    QLabel,
    QGroupBox,
)
from PySide6.QtCore import QCoreApplication, Qt, Signal, Slot


class WindowTab(QWidget):
    """
    Window selection tab
    """

    # Window selection signal (passes a dictionary with window information)
    window_selected = Signal(dict)

    def __init__(self, logger, window_manager):
        """
        Initialization of the window selection tab

        Args:
            logger: Logger object
            window_manager: Window manager
        """
        super().__init__()

        self.logger = logger
        self.window_manager = window_manager

        # Interface setup
        self.setup_ui()

    def setup_ui(self):
        """Setting up the user interface"""
        # Main layout
        layout = QVBoxLayout(self)

        # Window selection group
        select_group = QGroupBox(self.tr("Выбор окна"))
        select_layout = QVBoxLayout(select_group)

        # Window selection button
        select_button = QPushButton(self.tr("Выбрать окно"))
        select_button.setMinimumHeight(40)
        select_button.clicked.connect(self.on_select_window_clicked)
        select_layout.addWidget(select_button)

        # Add a field with information about the current window
        info_label = QLabel(self.tr("Информация о выбранном окне:"))
        select_layout.addWidget(info_label)

        self.window_info_text = QTextEdit()
        self.window_info_text.setReadOnly(True)
        self.window_info_text.setMinimumHeight(100)
        select_layout.addWidget(self.window_info_text)

        # Control buttons
        buttons_layout = QHBoxLayout()

        self.refresh_button = QPushButton(self.tr("Обновить информацию"))
        self.refresh_button.clicked.connect(self.update_window_info)
        self.refresh_button.setEnabled(False)
        buttons_layout.addWidget(self.refresh_button)

        self.clear_button = QPushButton(self.tr("Очистить выбор"))
        self.clear_button.clicked.connect(self.clear_window_selection)
        self.clear_button.setEnabled(False)

        buttons_layout.addWidget(self.clear_button)

        select_layout.addLayout(buttons_layout)

        # Instructions
        instructions_group = QGroupBox(self.tr("Инструкции"))
        instructions_layout = QVBoxLayout(instructions_group)

        instructions_text = QCoreApplication.translate(
            "CodeIntegrationMessages",
            "\n        "
            "<b>Как выбрать окно для взаимодействия:</b>\n        "
            "<ol>\n            "
            "<li>Нажмите кнопку \"Выбрать окно\"</li>\n            "
            "<li>Откроется окно выбора</li>\n            "
            "<li>Наведите курсор на нужное окно</li>\n            "
            "<li>Нажмите клавишу Enter для выбора</li>\n        "
            "</ol>\n        "
            "<p>После выбора окна вы сможете взаимодействовать с ним через вкладку "
            "\"Отправка команд\".</p>\n        ",
        )

        instructions_label = QLabel()
        instructions_label.setText(instructions_text)
        instructions_label.setTextFormat(Qt.TextFormat.RichText)
        instructions_label.setWordWrap(True)
        instructions_layout.addWidget(instructions_label)

        # Adding the groups to the main layout
        layout.addWidget(select_group)
        layout.addWidget(instructions_group)
        layout.addStretch(1)

    def on_select_window_clicked(self):
        """Handler for pressing the window selection button"""
        self.logger.info("Starting window selection")

        try:
            # Start window selection through the window manager
            window_info = self.window_manager.select_window()

            if window_info:
                self.logger.info(f"Window selected: {window_info}")

                # Update the UI
                self.refresh_button.setEnabled(True)
                self.clear_button.setEnabled(True)

                # Emit the window selection signal
                self.window_selected.emit(window_info)

                # Update the information
                self.update_window_info()
            else:
                self.logger.warning("No window selected")

        except Exception as e:
            self.logger.error(f"Error while selecting a window: {str(e)}")
            notifications.critical(
                self,
                self.tr("Ошибка"),
                self.tr("Произошла ошибка при выборе окна: {error}").format(
                    error=str(e)
                ),
            )

    def update_window_info(self):
        """Updating information about the selected window"""
        window_info = self.window_manager.get_window_info()

        if not window_info:
            self.window_info_text.setPlainText(self.tr("Окно не выбрано"))
            self.refresh_button.setEnabled(False)
            self.clear_button.setEnabled(False)
            return

        # Format the window information
        unknown = QCoreApplication.translate("CodeIntegrationMessages", "Неизвестно")
        info_text = QCoreApplication.translate(
            "CodeIntegrationMessages",
            "Заголовок: {title}\n",
        ).format(
            title=window_info.get('title', unknown),
        )
        info_text += f"HWND: {window_info.get('hwnd', unknown)}\n"
        info_text += QCoreApplication.translate(
            "CodeIntegrationMessages",
            "Класс: {class_name}\n",
        ).format(
            class_name=window_info.get('class_name', unknown),
        )

        if "rect" in window_info:
            rect = window_info["rect"]
            info_text += QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Позиция: X={value}, Y={value2}, ",
            ).format(value=rect[0], value2=rect[1])
            info_text += QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Ширина={value}, Высота={value2}\n",
            ).format(value=rect[2]-rect[0], value2=rect[3]-rect[1])

        if "pid" in window_info:
            info_text += f"PID: {window_info['pid']}\n"

        # Update the text field
        self.window_info_text.setPlainText(info_text)

        # Enable the buttons
        self.refresh_button.setEnabled(True)
        self.clear_button.setEnabled(True)

    def clear_window_selection(self):
        """Clearing the window selection"""
        self.logger.info("Clearing the window selection")

        # Clear the window information in the manager
        self.window_manager.clear_window_info()

        # Update the UI
        self.window_info_text.setPlainText(self.tr("Окно не выбрано"))
        self.refresh_button.setEnabled(False)
        self.clear_button.setEnabled(False)
        self.window_selected.emit({})
