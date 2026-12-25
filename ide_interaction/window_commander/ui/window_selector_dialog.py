#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Module with a dialog for selecting a window by dragging a label.
Provides a visual interface for selecting Windows windows.
"""

import os
import sys
import logging
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QApplication,
    QMessageBox,
    QFrame,
    QGroupBox,
    QStyle,
    QSizePolicy,
    QSpacerItem,
)
from PySide6.QtCore import QCoreApplication, QPoint, Qt, QTimer

from ui_common.assets import load_icon

# Import our module for searching windows
from ..core.window_finder import WindowFinder
from ..core.input_contract import InputFailure


class WindowSelectorDialog(QDialog):
    """
    Dialog for selecting a window by dragging a label
    """

    def __init__(self, logger=None):
        """
        Initialization of the window selection dialog

        Args:
            logger: Logger object
        """
        super().__init__()

        self.logger = logger or logging.getLogger(__name__)
        self.selected_window_info = None
        self.selected_target = None
        self.tracking = False
        self.window_finder = WindowFinder(logger)
        self.target_pressed = False

        # Interface setup
        self.setup_ui()

        # Timer for tracking the mouse position
        self.track_timer = QTimer(self)
        self.track_timer.timeout.connect(self.track_mouse)

        # Remember the window position to restore it on close
        self.original_position = self.pos()

    def setup_ui(self):
        """Setting up the user interface"""
        self.setWindowTitle(self.tr("Выбор окна"))
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
        self.setMinimumSize(400, 300)

        # Main layout
        layout = QVBoxLayout(self)

        # Instructions
        instructions = QLabel(
            self.tr(
                "<b>Перетащите метку на нужное окно для его выбора</b><br>"
                "Нажмите и удерживайте левую кнопку мыши на метке, затем<br>"
                "перетащите её на целевое окно и отпустите кнопку мыши."
            )
        )
        instructions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        instructions.setStyleSheet("font-size: 14px; margin: 10px;")
        layout.addWidget(instructions)

        # Create a label for dragging
        target_layout = QHBoxLayout()
        layout.addLayout(target_layout)

        target_layout.addStretch()

        self.target_frame = QFrame()
        self.target_frame.setFrameShape(QFrame.Shape.StyledPanel)
        self.target_frame.setFrameShadow(QFrame.Shadow.Raised)
        self.target_frame.setMinimumSize(120, 120)
        self.target_frame.setMaximumSize(120, 120)
        self.target_frame.setStyleSheet(
            "background-color: palette(window); "
            "border: 2px solid palette(highlight); "
            "border-radius: 10px;"
        )
        target_layout.addWidget(self.target_frame)

        target_label_layout = QVBoxLayout(self.target_frame)

        # Create a container for overlaying the image and text
        target_container = QFrame()
        target_container.setFixedSize(100, 100)
        target_container_layout = QVBoxLayout(target_container)
        target_container_layout.setContentsMargins(0, 0, 0, 0)  # Remove the margins

        # Image label for grabbing a window
        image_label = QLabel()
        target_icon = load_icon(
            "select_mode.svg",
            self.style().StandardPixmap.SP_CommandLink,
        )
        image_label.setPixmap(target_icon.pixmap(72, 72))
        image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Add both elements to the container
        target_container_layout.addWidget(image_label)

        # Add the container to the main layout
        target_label_layout.addWidget(target_container)

        # Setting the drag cursor for the label
        self.target_frame.setCursor(Qt.CursorShape.DragMoveCursor)

        # Handling mouse events for the label
        self.target_frame.mousePressEvent = self.target_mouse_press
        self.target_frame.mouseReleaseEvent = self.target_mouse_release
        self.target_frame.mouseMoveEvent = self.target_mouse_move

        target_layout.addStretch()

        # Information about the current window under the cursor
        info_group = QGroupBox(self.tr("Информация о выбранном окне"))
        info_layout = QVBoxLayout(info_group)

        self.info_label = QLabel(self.tr("Выберите окно, перетащив на него метку..."))
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info_label.setStyleSheet("font-size: 12px; margin: 5px;")
        self.info_label.setWordWrap(True)
        self.info_label.setMinimumHeight(80)
        info_layout.addWidget(self.info_label)

        layout.addWidget(info_group)

        # Buttons
        buttons_layout = QHBoxLayout()
        layout.addLayout(buttons_layout)

        select_button = QPushButton(self.tr("Выбрать текущее окно"))
        select_button.clicked.connect(self.accept_current_window)
        select_button.setEnabled(False)
        select_button.setMinimumHeight(40)
        self.select_button = select_button
        buttons_layout.addWidget(select_button)

        cancel_button = QPushButton(self.tr("Отмена"))
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addWidget(cancel_button)

    def target_mouse_press(self, event):
        """
        Handling a mouse button press on the label

        Args:
            event: Mouse button press event
        """
        if event.button() == Qt.MouseButton.LeftButton:
            self.release_selection()
            self.selected_window_info = None
            self.select_button.setEnabled(False)
            self.logger.info("Label dragging started")
            self.target_pressed = True

            # Start the tracking timer
            self.tracking = True
            self.track_timer.start(
                50
            )  # Update every 50 ms for smoother tracking

            # Change the label style on press
            self.target_frame.setStyleSheet(
                "background-color: palette(base); "
                "border: 2px solid palette(highlight); "
                "border-radius: 10px;"
            )

            event.accept()

    def target_mouse_release(self, event):
        """
        Handling the release of a mouse button on the label

        Args:
            event: Mouse button release event
        """
        if event.button() == Qt.MouseButton.LeftButton and self.target_pressed:
            self.track_mouse()  # Sample the drop point, not the last timer tick.
            self._bind_selection()
            self.logger.info("Label dragging finished")
            self.target_pressed = False

            # Stop the tracking timer
            if self.tracking:
                self.tracking = False
                self.track_timer.stop()
                self.logger.info("Tracking timer stopped")

            # Restore the label style
            self.target_frame.setStyleSheet(
                "background-color: palette(window); "
                "border: 2px solid palette(highlight); "
                "border-radius: 10px;"
            )

            # If a window was selected, enable the select button
            if self.selected_target is not None:
                self.select_button.setEnabled(True)
                self.logger.info(
                    f"Window selected: {self.selected_window_info.get('title', 'Unknown')}"
                )

            event.accept()

    def target_mouse_move(self, event):
        """
        Handling mouse movement while dragging the label

        Args:
            event: Mouse move event
        """
        if not self.target_pressed:
            return

        event.accept()

    def accept_current_window(self):
        """Accepting the currently selected window"""
        if self.tracking:
            self.track_mouse()
            self._bind_selection()
        if self.selected_target is not None:
            try:
                self.window_finder.native.check_target(self.selected_target)
            except InputFailure:
                self.release_selection()
                self.select_button.setEnabled(False)
                self.info_label.setText(
                    self.tr("Окно изменилось или закрыто. Повторите выбор.")
                )
                return
            self.accept()
        else:
            self.logger.warning("Attempt to accept a window when nothing is selected")

    def track_mouse(self):
        """Tracking the mouse position and updating the window information"""
        if not self.tracking:
            return

        try:
            self.selected_window_info = None
            # Win32 cursor coordinates avoid Qt logical/physical DPI conversion.
            hwnd = self.window_finder.get_window_under_cursor()

            if hwnd:
                # Get information about the window
                window_info = self.window_finder.get_window_info(hwnd)

                if window_info:
                    # Update the temporary information about the selected window
                    self.selected_window_info = window_info

                    # Update the label with the information
                    info_text = QCoreApplication.translate(
                        "CodeIntegrationMessages",
                        "Заголовок: {title}\n",
                    ).format(
                        title=window_info.get('title', QCoreApplication.translate(
                        "CodeIntegrationMessages",
                        "Неизвестно",
                    )),
                    )
                    info_text += (
                        QCoreApplication.translate(
                            "CodeIntegrationMessages",
                            "Класс: {class_name}\n",
                        ).format(
                            class_name=window_info.get('class_name', QCoreApplication.translate(
                            "CodeIntegrationMessages",
                            "Неизвестно",
                        )),
                        )
                    )
                    info_text += f"HWND: {hwnd}"

                    # Update the information in the dialog
                    self.info_label.setText(info_text)
            if self.selected_window_info is None:
                self.info_label.setText(self.tr("Окно не выбрано"))

        except Exception as e:
            self.logger.error(f"Error while tracking the mouse: {str(e)}")

    def keyPressEvent(self, event):
        """
        Handling key presses

        Args:
            event: Key press event
        """
        # Pressing Enter - accept the currently selected window
        if event.key() == Qt.Key.Key_Return or event.key() == Qt.Key.Key_Enter:
            self.accept_current_window()

        # Pressing Escape - cancel
        elif event.key() == Qt.Key.Key_Escape:
            self.logger.info("Window selection cancelled")
            self.selected_window_info = None

            # Stop the timer if it is running
            if self.tracking:
                self.tracking = False
                self.track_timer.stop()

            self.reject()
        else:
            # Standard key handling
            super().keyPressEvent(event)

    def closeEvent(self, event):
        """
        Handling dialog closing

        Args:
            event: Close event
        """
        # Stop the timer on close
        if self.tracking:
            self.tracking = False
            self.track_timer.stop()

        self.release_selection()
        super().closeEvent(event)

    def _bind_selection(self):
        self.release_selection()
        if self.selected_window_info is None:
            return
        try:
            self.selected_target = self.window_finder.native.bind(
                self.selected_window_info["hwnd"]
            )
        except InputFailure:
            self.selected_window_info = None
            self.info_label.setText(
                self.tr(
                    "Не удалось привязать окно. Проверьте доступ и повторите выбор."
                )
            )

    def release_selection(self):
        if self.selected_target is not None:
            self.window_finder.native.unbind(self.selected_target)
            self.selected_target = None

    def done(self, result):
        self.tracking = self.target_pressed = False
        self.track_timer.stop()
        if result != QDialog.DialogCode.Accepted:
            self.release_selection()
        super().done(result)
