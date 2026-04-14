"""
Модуль пресетов CV.

Содержит менеджер пресетов для сохранения/загрузки настроек.
"""

from .manager import load_presets, save_current_preset, import_presets, export_presets

__all__ = [
    "load_presets",
    "save_current_preset",
    "import_presets",
    "export_presets",
]
