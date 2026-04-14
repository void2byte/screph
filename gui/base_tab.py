"""Базовый класс для вкладок настроек"""

from PySide6.QtWidgets import QWidget, QVBoxLayout
from PySide6.QtCore import QEvent
import logging
from translation_manager import get_translation_manager

logger = logging.getLogger(__name__)


class BaseTab(QWidget):
    """Базовый класс для всех вкладок настроек"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.setLayout(self.layout)
        self.translation_manager = get_translation_manager()
        self.translation_manager.language_changed.connect(self.retranslate_ui)

    def changeEvent(self, event):
        """Обработка событий изменения виджета

        Args:
            event: Событие Qt
        """
        if event.type() == QEvent.Type.LanguageChange:
            logger.debug(f"Language change event received in {self.__class__.__name__}")
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self):
        """Обновление переводов интерфейса

        Этот метод должен быть переопределен в дочерних классах
        для обновления текстов виджетов.
        """
        logger.debug(f"retranslate_ui called for {self.__class__.__name__}")
        pass

    def load_config(self, config_data):
        """Загрузка настроек из конфигурации

        Args:
            config_data: Словарь с настройками
        """
        pass

    def get_config(self):
        """Получение текущих настроек

        Returns:
            dict: Словарь с настройками
        """
        return {}
