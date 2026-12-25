"""User-facing settings shared by duplicate canvas panes."""

from __future__ import annotations

from enum import StrEnum


class CanvasCropSourceMode(StrEnum):
    """Choose which presentation supplies pixels for a selection crop."""

    ACTIVE_PANE = "active_pane"
    CANONICAL_SOURCE = "canonical_source"

    @classmethod
    def normalize(cls, value: object) -> "CanvasCropSourceMode":
        try:
            return cls(str(value or cls.ACTIVE_PANE.value))
        except ValueError:
            return cls.ACTIVE_PANE
