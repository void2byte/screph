"""Stable failure catalog for the project-container boundary."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ProjectFailureCode(str, Enum):
    SCHEMA_INCOMPATIBLE = "project.schema_incompatible"
    UNKNOWN_MATERIAL_MODULE = "project.unknown_material_module"
    INTEGRITY_FAILED = "project.integrity_failed"
    WRITER_BUSY = "project.writer_busy"
    FILESYSTEM_UNSAFE = "project.filesystem_unsafe"
    REVISION_CONFLICT = "project.revision_conflict"
    SNAPSHOT_FAILED = "project.snapshot_failed"
    SNAPSHOT_SOURCE_CHANGED = "project.snapshot_source_changed"
    ARTIFACT_REF_UNSAFE = "project.artifact_ref_unsafe"
    PATH_CHANGED = "project.path_changed"
    COORDINATION_CHANGED = "project.coordination_changed"


@dataclass(frozen=True, slots=True)
class ProjectFailureDefinition:
    code: ProjectFailureCode
    message_key: str
    retryable: bool
    safe_action_ids: tuple[str, ...]


PROJECT_FAILURES = {
    definition.code: definition
    for definition in (
        ProjectFailureDefinition(
            ProjectFailureCode.SCHEMA_INCOMPATIBLE,
            "project.error.schema_incompatible",
            False,
            ("show_technical_details",),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.UNKNOWN_MATERIAL_MODULE,
            "project.error.unknown_material_module",
            False,
            ("show_technical_details",),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.INTEGRITY_FAILED,
            "project.error.integrity_failed",
            True,
            ("retry", "relink_artifact", "show_technical_details"),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.WRITER_BUSY,
            "project.error.writer_busy",
            True,
            ("retry", "open_project_location"),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.FILESYSTEM_UNSAFE,
            "project.error.filesystem_unsafe",
            False,
            ("save_local_copy", "show_technical_details"),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.REVISION_CONFLICT,
            "project.error.revision_conflict",
            True,
            ("reload_project", "save_recovery_draft"),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.SNAPSHOT_FAILED,
            "project.error.snapshot_failed",
            True,
            ("retry", "show_technical_details"),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.SNAPSHOT_SOURCE_CHANGED,
            "project.error.snapshot_source_changed",
            True,
            ("retry",),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.ARTIFACT_REF_UNSAFE,
            "project.error.artifact_ref_unsafe",
            False,
            ("show_technical_details",),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.PATH_CHANGED,
            "project.error.path_changed",
            False,
            ("reload_project", "save_local_copy", "show_technical_details"),
        ),
        ProjectFailureDefinition(
            ProjectFailureCode.COORDINATION_CHANGED,
            "project.error.coordination_changed",
            False,
            ("reload_project", "save_local_copy", "show_technical_details"),
        ),
    )
}


__all__ = [
    "PROJECT_FAILURES",
    "ProjectFailureCode",
    "ProjectFailureDefinition",
]
