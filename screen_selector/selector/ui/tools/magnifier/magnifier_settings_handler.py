"""
Модуль обработки настроек лупы.
"""

import logging
from PySide6.QtCore import QObject, Slot

logger = logging.getLogger(__name__)


class MagnifierSettingsHandler(QObject):
    """Класс для обработки настроек лупы"""

    def __init__(self, parent=None):
        """
        Инициализация обработчика настроек лупы

        Args:
            parent: Родительский объект
        """
        super().__init__(parent)
        self.enabled = True
        self.zoom_factor = 2.0
        self.size = 200
        self.grid_enabled = True

    @Slot(dict)
    def update_settings(self, settings, *args, **kwargs):
        """
        Обновление настроек лупы

        Args:
            settings: Словарь с настройками лупы
        """
        if not settings.get("magnifier"):
            logger.warning("Настройки не содержат раздел 'magnifier'")
            return

        magnifier_settings = settings["magnifier"]

        # Обновляем состояние лупы
        if "enabled" in magnifier_settings:
            self.enabled = magnifier_settings["enabled"]
            logger.debug(
                f"Состояние лупы: {'включена' if self.enabled else 'выключена'}"
            )

        # Обновляем коэффициент увеличения
        if "zoom_factor" in magnifier_settings:
            self.zoom_factor = magnifier_settings["zoom_factor"]
            logger.debug(f"Установлен коэффициент увеличения: {self.zoom_factor}")

        # Обновляем размер лупы
        if "size" in magnifier_settings:
            self.size = magnifier_settings["size"]
            logger.debug(f"Установлен размер лупы: {self.size}")

        # Обновляем настройку сетки
        if "grid_enabled" in magnifier_settings:
            self.grid_enabled = magnifier_settings["grid_enabled"]
            logger.debug(
                f"Сетка в лупе: {'включена' if self.grid_enabled else 'выключена'}"
            )

    def apply_to_magnifier(self, magnifier_widget):
        """
        Применяет настройки к виджету лупы

        Args:
            magnifier_widget: Виджет лупы
        """
        if not magnifier_widget:
            logger.warning("Виджет лупы не указан")
            return

        # Применяем настройки к виджету лупы
        magnifier_widget.set_zoom_factor(self.zoom_factor)
        magnifier_widget.set_size(self.size)
        magnifier_widget.set_grid_enabled(self.grid_enabled)

        # Управляем видимостью лупы
        if self.enabled:
            magnifier_widget.show()
        else:
            magnifier_widget.hide()

    def is_enabled(self):
        """
        Проверяет, включена ли лупа

        Returns:
            bool: True, если лупа включена, иначе False
        """
        return self.enabled
