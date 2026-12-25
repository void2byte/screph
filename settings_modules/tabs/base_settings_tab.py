"""
Base class for all settings tabs.
"""

import logging
from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)


class BaseSettingsTab(QWidget):
    """Base class for all settings tabs"""

    settings_changed = Signal(dict)

    def __init__(self, settings_manager, parent=None):
        """
        Initialization of the settings tab base class

        Args:
            settings_manager: Settings manager
            parent: Parent widget
        """
        super().__init__(parent)
        self.settings_manager = settings_manager

    def _init_ui(self):
        """
        User interface initialization.
        Must be overridden in subclasses.
        """
        raise NotImplementedError(QCoreApplication.translate(
            "ApplicationMessages",
            "Метод _init_ui должен быть переопределен",
        ))

    def _load_settings(self):
        """
        Loading the settings.
        Must be overridden in subclasses.
        """
        raise NotImplementedError(QCoreApplication.translate(
            "ApplicationMessages",
            "Метод _load_settings должен быть переопределен",
        ))

    def _on_settings_changed(self):
        """
        Handler for settings changes.
        Must be overridden in subclasses.
        """
        raise NotImplementedError(
            QCoreApplication.translate(
                "ApplicationMessages",
                "Метод _on_settings_changed должен быть переопределен",
            )
        )

    def get_settings(self) -> dict:
        """
        Getting the current tab settings.
        Must be overridden in subclasses.

        Returns:
            dict: Dictionary with the current tab settings
        """
        raise NotImplementedError(QCoreApplication.translate(
            "ApplicationMessages",
            "Метод get_settings должен быть переопределен",
        ))

    def retranslate_ui(self):
        """
        Updating the interface translations.
        Must be overridden in subclasses.
        """
        raise NotImplementedError(QCoreApplication.translate(
            "ApplicationMessages",
            "Метод retranslate_ui должен быть переопределен",
        ))

    def apply_spinbox_max_width(self, max_width: int = 120):
        apply_spinbox_max_width(self, max_width)


def apply_spinbox_max_width(widget: QWidget, max_width: int = 120):
    widget.setStyleSheet(f"QSpinBox, QDoubleSpinBox {{ max-width: {max_width}px; }}")
