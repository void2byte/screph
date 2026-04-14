"""
Пакет виджетов для настроек Vosk.

Модули:
- constants: Константы размеров и стилей
- model_settings_group: Группа основных настроек модели
- download_group: Группа скачивания моделей
- installed_models_group: Группа установленных моделей
- punctuation_group: Группа настроек пунктуации
- ram_usage_widget: Виджет отображения RAM
"""

from .constants import (
    BUTTON_MIN_WIDTH,
    BUTTON_HEIGHT,
    COMBO_MIN_WIDTH,
    LINEEDIT_MIN_WIDTH,
    FORM_LABEL_WIDTH,
    STYLES,
    RAM_COLORS,
    RAM_THRESHOLDS,
)

from .model_settings_group import ModelSettingsGroup
from .download_group import DownloadModelsGroup
from .installed_models_group import InstalledModelsGroup
from .punctuation_group import PunctuationSettingsGroup
from .ram_usage_widget import RamUsageWidget

__all__ = [
    # Константы
    "BUTTON_MIN_WIDTH",
    "BUTTON_HEIGHT",
    "COMBO_MIN_WIDTH",
    "LINEEDIT_MIN_WIDTH",
    "FORM_LABEL_WIDTH",
    "STYLES",
    "RAM_COLORS",
    "RAM_THRESHOLDS",
    # Виджеты
    "ModelSettingsGroup",
    "DownloadModelsGroup",
    "InstalledModelsGroup",
    "PunctuationSettingsGroup",
    "RamUsageWidget",
]
