"""Stable failure catalog owned by the dataset domain."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class LearningDataFailureCode(str, Enum):
    ANNOTATION_INVALID = "learning_data.annotation_invalid"
    ANNOTATION_REVISION_CONFLICT = "learning_data.annotation_revision_conflict"
    ONTOLOGY_INCOMPATIBLE = "learning_data.ontology_incompatible"
    MEDIA_MISSING = "learning_data.media_missing"
    MEDIA_INTEGRITY_FAILED = "learning_data.media_integrity_failed"
    DATASET_VERSION_INVALID = "learning_data.dataset_version_invalid"
    DATASET_VERSION_REFERENCED = "learning_data.dataset_version_referenced"


@dataclass(frozen=True, slots=True)
class LearningDataFailureDefinition:
    code: LearningDataFailureCode
    message_key: str
    retryable: bool
    safe_action_ids: tuple[str, ...]


LEARNING_DATA_FAILURES = {
    definition.code: definition
    for definition in (
        LearningDataFailureDefinition(
            LearningDataFailureCode.ANNOTATION_INVALID,
            "learning_data.error.annotation_invalid",
            False,
            ("open_validation_report", "show_technical_details"),
        ),
        LearningDataFailureDefinition(
            LearningDataFailureCode.ANNOTATION_REVISION_CONFLICT,
            "learning_data.error.annotation_revision_conflict",
            True,
            ("reload_document", "save_recovery_draft"),
        ),
        LearningDataFailureDefinition(
            LearningDataFailureCode.ONTOLOGY_INCOMPATIBLE,
            "learning_data.error.ontology_incompatible",
            False,
            ("open_ontology", "show_technical_details"),
        ),
        LearningDataFailureDefinition(
            LearningDataFailureCode.MEDIA_MISSING,
            "learning_data.error.media_missing",
            True,
            ("relink_media", "open_project_location"),
        ),
        LearningDataFailureDefinition(
            LearningDataFailureCode.MEDIA_INTEGRITY_FAILED,
            "learning_data.error.media_integrity_failed",
            True,
            ("reimport_media", "show_technical_details"),
        ),
        LearningDataFailureDefinition(
            LearningDataFailureCode.DATASET_VERSION_INVALID,
            "learning_data.error.dataset_version_invalid",
            False,
            ("open_validation_report", "show_technical_details"),
        ),
        LearningDataFailureDefinition(
            LearningDataFailureCode.DATASET_VERSION_REFERENCED,
            "learning_data.error.dataset_version_referenced",
            False,
            ("show_dependencies",),
        ),
    )
}


__all__ = [
    "LEARNING_DATA_FAILURES",
    "LearningDataFailureCode",
    "LearningDataFailureDefinition",
]
