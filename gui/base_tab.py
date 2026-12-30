"""Base class for settings tabs"""

from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6.QtCore import QEvent
import logging
from i18n.translation_manager import get_translation_manager

logger = logging.getLogger(__name__)


class BaseTab(QWidget):
    """Base class for all settings tabs"""

    def __init__(self, parent=None, *, settings_manager=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.setLayout(self.layout)
        if settings_manager is None:
            self.translation_manager = get_translation_manager()
        else:
            self.translation_manager = get_translation_manager(settings_manager)
        self.translation_manager.language_changed.connect(self.retranslate_ui)

    def changeEvent(self, event):
        """Handling widget change events

        Args:
            event: Qt event
        """
        if event.type() == QEvent.Type.LanguageChange:
            logger.debug(f"Language change event received in {self.__class__.__name__}")
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        """Updating interface translations

        This method must be overridden in child classes
        to update widget texts.
        """
        logger.debug(f"retranslate_ui called for {self.__class__.__name__}")
        pass

    def load_config(self, config_data):
        """Loading settings from the configuration

        Args:
            config_data: Dictionary with settings
        """
        pass

    def get_config(self):
        """Getting the current settings

        Returns:
            dict: Dictionary with settings
        """
        return {}
