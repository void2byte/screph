"""
CV presets module.

Contains the preset manager for saving/loading settings.
"""

from .manager import load_presets, save_current_preset, import_presets, export_presets

__all__ = [
    "load_presets",
    "save_current_preset",
    "import_presets",
    "export_presets",
]
