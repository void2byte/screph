"""
CV UI widgets module.

Contains reusable widgets for the CV panel.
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
