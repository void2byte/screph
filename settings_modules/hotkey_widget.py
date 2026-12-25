"""
Module with a widget for editing hotkeys.
"""

import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton
from PySide6.QtGui import QKeySequence, QKeyEvent

# Set up the logger
logger = logging.getLogger(__name__)


class HotkeyEditor(QWidget):
    """Widget for editing hotkeys"""

    # Signal about a hotkey change
    key_changed = Signal(str)

    def __init__(self, label_text: str, key_sequence: str = "", parent=None):
        """
        Widget initialization

        Args:
            label_text: Label text
            key_sequence: Current hotkey value
            parent: Parent widget
        """
        super().__init__(parent)

        self.recording = False
        self.current_sequence = key_sequence

        self._init_ui(label_text)

    def _init_ui(self, label_text: str):
        """
        User interface initialization

        Args:
            label_text: Label text
        """
        layout = QHBoxLayout()
        self.setLayout(layout)

        # Minimal margins for compactness
        layout.setContentsMargins(0, 0, 0, 0)

        # Label
        self.label = QLabel(label_text)
        layout.addWidget(self.label)

        # Button for displaying and recording the hotkey
        self.key_button = QPushButton(
            self.current_sequence or self.tr("Нажмите для записи")
        )
        self.key_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.key_button.clicked.connect(self._start_recording)
        layout.addWidget(self.key_button)

        # Clear button
        self.clear_button = QPushButton(self.tr("Очистить"))
        self.clear_button.clicked.connect(self._clear_hotkey)
        layout.addWidget(self.clear_button)

    def _start_recording(self):
        """Start recording the hotkey"""
        self.recording = True
        self.key_button.setText(self.tr("Нажмите клавишу..."))
        self.key_button.setFocus()

    def _stop_recording(self):
        """Stop recording the hotkey"""
        self.recording = False
        self.key_button.setText(self.current_sequence or self.tr("Нажмите для записи"))

    def _clear_hotkey(self):
        """Clearing the hotkey"""
        self.current_sequence = ""
        self.key_button.setText(self.tr("Нажмите для записи"))
        self.key_changed.emit("")

    def keyPressEvent(self, event: QKeyEvent):
        """
        Key press handling

        Args:
            event: Key press event object
        """
        if not self.recording:
            return super().keyPressEvent(event)

        # Ignore the key modifiers, since they will be handled together with the main key
        if event.key() in (
            Qt.Key.Key_Control,
            Qt.Key.Key_Shift,
            Qt.Key.Key_Alt,
            Qt.Key.Key_Meta,
        ):
            return

        # Get the modifiers
        modifiers = event.modifiers()

        # Build the key sequence
        key_combo = QKeySequence(int(modifiers) | event.key())
        self.current_sequence = key_combo.toString()

        logger.debug(f"Hotkey recorded: {self.current_sequence}")

        # Stop recording
        self._stop_recording()

        # Send the change signal
        self.key_changed.emit(self.current_sequence)

    def focusOutEvent(self, event):
        """
        Focus loss handling

        Args:
            event: Focus loss event object
        """
        if self.recording:
            self._stop_recording()

        super().focusOutEvent(event)

    def get_key_sequence(self) -> str:
        """
        Gets the current key sequence

        Returns:
            str: String representation of the key sequence
        """
        return self.current_sequence
