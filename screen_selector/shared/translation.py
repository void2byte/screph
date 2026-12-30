"""Shared translation entrypoints for screen_selector packages."""

from i18n.translation_manager import (
    TranslationManager,
    cleanup_translation_manager,
    get_translation_manager,
)

__all__ = [
    "TranslationManager",
    "cleanup_translation_manager",
    "get_translation_manager",
]
