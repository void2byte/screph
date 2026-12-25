"""Reference-only visual context contract for semantic selection commands."""

from .context import (
    SelectionVisionContext,
    build_selection_vision_context,
)
from .selector_context_adapter import build_selection_vision_context_from_selector_context

__all__ = [
    "SelectionVisionContext",
    "build_selection_vision_context",
    "build_selection_vision_context_from_selector_context",
]
