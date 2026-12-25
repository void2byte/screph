"""
Dialog window for speech recognition settings.
"""

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
)
from PySide6.QtCore import Signal

from voice_control.recognizers.base_recognizer import BaseRecognizer

from .settings_tab import SettingsTabRecognizer


class SettingsDialog(QDialog):
    """Settings dialog window."""

    settings_applied = Signal(BaseRecognizer)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Настройки распознавания речи"))
        self.resize(820, 720)
        self.setMinimumSize(720, 560)

        self.settings_tab = SettingsTabRecognizer()
        self.settings_tab.settings_applied.connect(self.on_settings_applied)

        self.close_button = QPushButton(self.tr("Закрыть"))
        self.close_button.setMaximumWidth(140)
        self.close_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.close_button.clicked.connect(self.accept)

        button_row = QHBoxLayout()
        button_row.addStretch()
        button_row.addWidget(self.close_button)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addWidget(self.settings_tab)
        layout.addLayout(button_row)
        self.setLayout(layout)

    def on_settings_applied(self, recognizer: BaseRecognizer):
        self.settings_applied.emit(recognizer)
