"""
Модуль UI-виджетов CV.

Содержит переиспользуемые виджеты для панели CV.
"""

from .collapsible_group import CollapsibleGroup
from .animated_preview import AnimatedPreview, AnimatedPreviewControls
from .overlay import clear_overlay

__all__ = [
    "CollapsibleGroup",
    "AnimatedPreview",
    "AnimatedPreviewControls",
    "clear_overlay",
]
