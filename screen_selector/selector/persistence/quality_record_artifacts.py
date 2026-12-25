"""Selector project binding for owner-owned Plan 40 quality records."""

from __future__ import annotations

import base64
from typing import Mapping

from screen_selector.cv.quality import (
    CVQualityArtifactError,
    CVQualityArtifactReceipt,
    CVQualityQualificationRecord,
    CVQualityRecordReadResult,
    CVQualityRecordReadStatus,
    normalize_quality_record_ref,
    publish_quality_record,
    read_quality_record_path,
)
from screen_selector.cv.sequences.experiment_manifest import (
    SequenceExperimentLibrary,
)

from project_core.storage import ArtifactStore
from .project_cv_store import resolve_project_path


CV_QUALITY_PROJECT_ARTIFACT_PREFIX = "cv/quality/records"


class QualityRecordProjectBindingError(RuntimeError):
    """A linked record cannot be preserved by the project owner."""


def quality_record_project_artifact_ref(record_ref: str) -> str:
    """Map one content-addressed record to its project artifact key."""

    normalized = normalize_quality_record_ref(record_ref)
    digest = normalized.removeprefix("cvq:sha256:")
    token = base64.urlsafe_b64encode(
        bytes.fromhex(digest)
    ).decode("ascii").rstrip("=")
    return f"{CV_QUALITY_PROJECT_ARTIFACT_PREFIX}/{token}.json"


class SelectorProjectQualityRecordReader:
    """Resolve quality records through the active Selector artifact owner."""

    def __init__(self, data_manager: object) -> None:
        if data_manager is None:
            raise TypeError("data_manager is required.")
        self._data_manager = data_manager

    def read_quality_record(
        self,
        record_ref: str,
    ) -> CVQualityRecordReadResult:
        requested_ref = normalize_quality_record_ref(record_ref)
        project_dir = str(
            getattr(self._data_manager, "current_project_dir", "") or ""
        ).strip()
        artifact_root_ref = str(
            getattr(
                self._data_manager,
                "current_artifact_root_rel",
                "",
            )
            or ""
        ).strip()
        artifact_root = resolve_project_path(
            project_dir,
            artifact_root_ref,
        )
        if artifact_root is None:
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.UNAVAILABLE,
                requested_ref=requested_ref,
                issue_codes=(
                    "quality.project_artifact_root_unavailable",
                ),
            )
        try:
            path = ArtifactStore(artifact_root).resolve_ref(
                quality_record_project_artifact_ref(requested_ref)
            )
        except (OSError, TypeError, ValueError):
            return CVQualityRecordReadResult(
                status=CVQualityRecordReadStatus.FAILED,
                requested_ref=requested_ref,
                issue_codes=(
                    "quality.project_artifact_resolution_failed",
                ),
            )
        return read_quality_record_path(
            path,
            expected_ref=requested_ref,
        )


def publish_project_quality_record(
    data_manager: object,
    record: CVQualityQualificationRecord,
) -> CVQualityArtifactReceipt:
    """Publish one reviewed record through the active project owner."""

    if not isinstance(record, CVQualityQualificationRecord):
        raise TypeError("record must be a CVQualityQualificationRecord.")
    project_dir = str(
        getattr(data_manager, "current_project_dir", "") or ""
    ).strip()
    artifact_root_ref = str(
        getattr(data_manager, "current_artifact_root_rel", "") or ""
    ).strip()
    artifact_root = resolve_project_path(project_dir, artifact_root_ref)
    if artifact_root is None:
        raise QualityRecordProjectBindingError(
            "quality record publication requires an active project artifact root"
        )
    artifact_ref = quality_record_project_artifact_ref(record.record_ref)
    try:
        path = ArtifactStore(artifact_root).resolve_ref(artifact_ref)
        return publish_quality_record(record, path)
    except (CVQualityArtifactError, OSError, TypeError, ValueError) as exc:
        raise QualityRecordProjectBindingError(
            "quality record publication failed"
        ) from exc


def preserve_linked_quality_records(
    *,
    library_payload: Mapping[str, object],
    source_project_dir: str,
    source_artifact_root_ref: str,
    destination_store: ArtifactStore,
) -> tuple[str, ...]:
    """Copy exact linked records into a prepared project artifact root."""

    library = SequenceExperimentLibrary.from_mapping(library_payload)
    record_refs = tuple(
        dict.fromkeys(
            manifest.qualification_record_ref
            for manifest in library.experiments
            if manifest.qualification_record_ref
        )
    )
    if not record_refs:
        return ()
    source_root = resolve_project_path(
        source_project_dir,
        source_artifact_root_ref,
    )
    if source_root is None:
        raise QualityRecordProjectBindingError(
            "linked quality records require an active project artifact root"
        )
    source_store = ArtifactStore(source_root)
    preserved: list[str] = []
    for record_ref in record_refs:
        try:
            artifact_ref = quality_record_project_artifact_ref(record_ref)
            result = read_quality_record_path(
                source_store.resolve_ref(artifact_ref),
                expected_ref=record_ref,
            )
        except (OSError, TypeError, ValueError) as exc:
            raise QualityRecordProjectBindingError(
                "linked quality record ref cannot be resolved "
                f"({record_ref})"
            ) from exc
        if (
            result.status is not CVQualityRecordReadStatus.AVAILABLE
            or not isinstance(
                result.record,
                CVQualityQualificationRecord,
            )
        ):
            issues = ",".join(result.issue_codes) or "unknown"
            raise QualityRecordProjectBindingError(
                "linked quality record is unavailable or invalid "
                f"({record_ref}; {issues})"
            )
        publish_quality_record(
            result.record,
            destination_store.resolve_ref(artifact_ref),
        )
        preserved.append(record_ref)
    return tuple(preserved)


__all__ = [
    "CV_QUALITY_PROJECT_ARTIFACT_PREFIX",
    "QualityRecordProjectBindingError",
    "SelectorProjectQualityRecordReader",
    "publish_project_quality_record",
    "preserve_linked_quality_records",
    "quality_record_project_artifact_ref",
]
