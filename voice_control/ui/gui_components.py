"""
Basic graphical interface components for speech recognition.
"""

import logging
from typing import Dict, Any, List, Optional, Tuple, Union

from PySide6.QtWidgets import (
    QWidget,
    QPushButton,
    QLabel,
    QTextEdit,
    QVBoxLayout,
    QHBoxLayout,
    QComboBox,
    QLineEdit,
    QGroupBox,
    QFormLayout,
    QRadioButton,
    QButtonGroup,
    QStatusBar,
    QProgressBar,
    QScrollArea,
)

from ui_common.scroll_area import install_scroll_area_content_guard
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont

from ui_common.assets import load_icon

# Logging setup
logger = logging.getLogger(__name__)


class VolumeIndicator(QWidget):
    """Volume indicator for showing the sound level."""

    def __init__(self, parent=None):
        """
        Initialization of the volume indicator.

        Args:
            parent: Parent widget
        """
        super().__init__(parent)

        # Size setup
        self.setMinimumHeight(20)
        self.setMaximumHeight(20)

        # Current volume level (0.0 - 1.0)
        self.volume_level = 0.0

        # Colours for different volume levels
        self.low_color = Qt.GlobalColor.green
        self.medium_color = Qt.GlobalColor.yellow
        self.high_color = Qt.GlobalColor.red

        self.retranslate_ui()

    def retranslate_ui(self):
        """Updates the interface translations."""
        # This widget has no text elements to translate,
        # but the method is needed to follow the pattern
        pass

    def set_volume(self, level: float):
        """
        Setting the volume level.

        Args:
            level: Volume level (0.0 - 1.0)
        """
        self.volume_level = max(0.0, min(1.0, level))
        self.update()

    def paintEvent(self, event):
        """Painting of the volume indicator."""
        with QPainter(self) as painter:

            # Widget dimensions
            width = self.width()
            height = self.height()

            # Determine the colour depending on the volume level
            if self.volume_level < 0.3:
                color = self.low_color
            elif self.volume_level < 0.7:
                color = self.medium_color
            else:
                color = self.high_color

            # Draw the background
            painter.fillRect(0, 0, width, height, Qt.GlobalColor.black)

            # Draw the volume indicator
            bar_width = int(width * self.volume_level)
            painter.fillRect(0, 0, bar_width, height, color)


class StatusBar(QWidget):
    """Status bar for showing state information."""

    def __init__(self, parent=None):
        """
        Initialization of the status bar.

        Args:
            parent: Parent widget
        """
        super().__init__(parent)

        # Size setup
        self.setMinimumHeight(30)
        self.setMaximumHeight(30)

        # Create the layout
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 0, 5, 0)

        # Label for showing the status
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setFont(QFont("Arial", 10))
        layout.addWidget(self.status_label)

        # Stretch element
        layout.addStretch()

        # Label for showing information
        self.info_label = QLabel("")
        self.info_label.setTextFormat(Qt.TextFormat.PlainText)
        self.info_label.setFont(QFont("Arial", 10))
        layout.addWidget(self.info_label)

        self.retranslate_ui()

    def retranslate_ui(self):
        """Updates the interface translations."""
        self.status_label.setText(self.tr("Готов"))

    def set_status(self, text: str):
        """
        Setting the status text.

        Args:
            text: Status text
        """
        self.status_label.setText(text)

    def set_info(self, text: str):
        """
        Setting the information text.

        Args:
            text: Information text
        """
        self.info_label.setText(text)


# Import QPainter here to avoid circular import errors
from PySide6.QtGui import QPainter


def create_button(
    text: str, parent: QWidget = None, on_click: callable = None, icon_path: str = None
) -> QPushButton:
    """Creates and returns a QPushButton."""
    button = QPushButton(text, parent)
    if on_click:
        button.clicked.connect(on_click)
    if icon_path:
        icon = load_icon(icon_path)
        if not icon.isNull():
            button.setIcon(icon)
    return button


def create_label(text: str, parent: QWidget = None) -> QLabel:
    """Creates and returns a QLabel."""
    return QLabel(text, parent)


def create_text_edit(parent: QWidget = None, read_only: bool = False) -> QTextEdit:
    """Creates and returns a QTextEdit."""
    text_edit = QTextEdit(parent)
    text_edit.setReadOnly(read_only)
    return text_edit


def create_progress_bar(parent: QWidget = None) -> "QProgressBar":
    """Creates and returns a QProgressBar."""
    return QProgressBar(parent)


def create_status_indicator(parent: QWidget = None) -> QLabel:
    """Creates and returns a QLabel for indicating status."""
    label = QLabel(parent)
    label.setFixedSize(16, 16)
    label.setStyleSheet("border-radius: 8px; background-color: palette(dark);")
    return label


def create_scroll_area(widget: QWidget) -> "QScrollArea":
    """Creates and returns a QScrollArea with a widget inside."""
    scroll_area = QScrollArea()
    scroll_area.setWidgetResizable(True)
    scroll_area.setWidget(widget)
    install_scroll_area_content_guard(scroll_area, widget)
    return scroll_area
