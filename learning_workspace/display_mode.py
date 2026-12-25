"""Presentation modes for the Learning workspace."""

from __future__ import annotations

from enum import StrEnum


class LearningDisplayMode(StrEnum):
    """Controls presentation density without changing Learning domain state."""

    SIMPLE = "simple"
    ADVANCED = "advanced"


def learning_display_mode(value: object) -> LearningDisplayMode:
    """Return a supported mode, defaulting invalid persisted values to SIMPLE."""

    try:
        return LearningDisplayMode(str(value))
    except ValueError:
        return LearningDisplayMode.SIMPLE


__all__ = ["LearningDisplayMode", "learning_display_mode"]
