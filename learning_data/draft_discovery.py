"""Read-only identification of editable Learning dataset databases."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3

from project_core import validate_artifact_ref

from .classification_store import CLASSIFICATION_DRAFT_SCHEMA_VERSION
from .detection_store import DETECTION_DRAFT_SCHEMA_VERSION, DETECTION_TASK_REF
from .image_draft import (
    CLASSIFICATION_TASK_REF,
    require_display_name,
    require_stable_id,
)
from .segmentation_store import (
    INSTANCE_SEGMENTATION_TASK_REF,
    SEGMENTATION_DRAFT_SCHEMA_VERSION,
)


class DatasetDraftInspectionError(ValueError):
    """The database is not a readable draft of the current Learning format."""


class UnsupportedDatasetDraftSchemaError(DatasetDraftInspectionError):
    """A strict draft reader encountered an older or newer schema version."""

    def __init__(
        self,
        *,
        database_path: Path,
        name: str,
        task_ref: str,
        found_version: int,
        expected_version: int,
    ) -> None:
        self.database_path = database_path
        self.name = str(name or database_path.parent.name).strip()
        self.task_ref = task_ref
        self.found_version = int(found_version)
        self.expected_version = int(expected_version)
        super().__init__(
            f"Unsupported Learning draft schema version {self.found_version}; "
            f"expected {self.expected_version} for {self.task_ref}"
        )


@dataclass(frozen=True, slots=True)
class DatasetDraftIdentity:
    database_path: str
    draft_id: str
    name: str
    description: str
    task_ref: str
    revision: int
    parent_version_ref: str | None
    correction_sample_count: int


def inspect_dataset_draft(database_path: str | Path) -> DatasetDraftIdentity:
    path = Path(database_path).resolve(strict=True)
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        try:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            header = connection.execute(
                "SELECT name, task_ref FROM draft WHERE singleton = 1"
            ).fetchone()
        except sqlite3.DatabaseError as error:
            raise DatasetDraftInspectionError(
                "Learning draft schema is incomplete"
            ) from error
        if header is None:
            raise DatasetDraftInspectionError("Learning draft metadata is missing")
        task_ref = str(header["task_ref"])
        expected_version = {
            CLASSIFICATION_TASK_REF: CLASSIFICATION_DRAFT_SCHEMA_VERSION,
            DETECTION_TASK_REF: DETECTION_DRAFT_SCHEMA_VERSION,
            INSTANCE_SEGMENTATION_TASK_REF: SEGMENTATION_DRAFT_SCHEMA_VERSION,
        }.get(task_ref)
        if expected_version is None:
            raise DatasetDraftInspectionError(
                f"Unsupported Learning dataset task: {task_ref}"
            )
        if version != expected_version:
            raise UnsupportedDatasetDraftSchemaError(
                database_path=path,
                name=str(header["name"] or ""),
                task_ref=task_ref,
                found_version=version,
                expected_version=expected_version,
            )
        try:
            row = connection.execute("""
                SELECT draft_id, name, description, task_ref, revision,
                       parent_version_ref,
                       (SELECT COUNT(*) FROM correction_samples)
                           AS correction_sample_count
                FROM draft
                WHERE singleton = 1
                """).fetchone()
        except sqlite3.DatabaseError as error:
            raise DatasetDraftInspectionError(
                "Learning draft schema is incomplete"
            ) from error
    finally:
        connection.close()
    if row is None:
        raise DatasetDraftInspectionError("Learning draft metadata is missing")
    task_ref = str(row["task_ref"])
    parent_version_ref = (
        validate_artifact_ref(str(row["parent_version_ref"]))
        if row["parent_version_ref"] is not None
        else None
    )
    return DatasetDraftIdentity(
        database_path=str(path),
        draft_id=require_stable_id(str(row["draft_id"]), "draft_id"),
        name=require_display_name(str(row["name"]), "draft name"),
        description=str(row["description"] or "").strip(),
        task_ref=task_ref,
        revision=int(row["revision"]),
        parent_version_ref=parent_version_ref,
        correction_sample_count=int(row["correction_sample_count"]),
    )


__all__ = [
    "DatasetDraftIdentity",
    "DatasetDraftInspectionError",
    "UnsupportedDatasetDraftSchemaError",
    "inspect_dataset_draft",
]
