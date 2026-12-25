"""
Widget package for Vosk settings.

Modules:
- constants: Size and style constants
- model_settings_group: Group of main model settings
- download_group: Model download group
- installed_models_group: Installed models group
- punctuation_group: Punctuation settings group
- ram_usage_widget: RAM display widget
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
    # Constants
    "BUTTON_MIN_WIDTH",
    "BUTTON_HEIGHT",
    "COMBO_MIN_WIDTH",
    "LINEEDIT_MIN_WIDTH",
    "FORM_LABEL_WIDTH",
    "STYLES",
    "RAM_COLORS",
    "RAM_THRESHOLDS",
    # Widgets
    "ModelSettingsGroup",
    "DownloadModelsGroup",
    "InstalledModelsGroup",
    "PunctuationSettingsGroup",
    "RamUsageWidget",
]
