"""Qt-free tracking presentation contribution.

This is a resolved contribution, not another registry or workspace owner.
"""

from __future__ import annotations

from dataclasses import dataclass

from screen_selector.cv.sequences.profile_projection import (
    GENERAL_TRACKING_PROFILE_ID,
)


@dataclass(frozen=True, slots=True)
class TrackingWorkspaceContribution:
    profile_id: str
    inventory_columns: tuple[str, ...]
    inspector_sections: tuple[str, ...]
    timeline_lanes: tuple[str, ...]
    quality_issue_codes: tuple[str, ...]


TRACKING_WORKSPACE_CONTRIBUTION = TrackingWorkspaceContribution(
    profile_id=GENERAL_TRACKING_PROFILE_ID,
    inventory_columns=("Трек", "Состояние", "Покрытие", "Разрывы", "Проверка"),
    inspector_sections=("Трек", "Наблюдение", "Проблема качества", "Provenance"),
    timeline_lanes=("Треки", "Разрывы", "Потери", "События", "Метрики", "Проверка"),
    quality_issue_codes=(
        "track.gap",
        "track.lost_range",
        "track.low_confidence",
        "track.geometry_jump",
        "track.out_of_bounds",
        "track.fragmentation",
        "track.identity_overlap",
        "track.identity_switch_hypothesis",
        "track.class_inconsistency",
        "track.coordinate_space_mismatch",
        "track.unreviewed",
        "track.stale_source_or_profile",
    ),
)


__all__ = [
    "TRACKING_WORKSPACE_CONTRIBUTION",
    "TrackingWorkspaceContribution",
]
