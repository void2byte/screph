"""Reviewed Plan 40 record issuance without local metric evaluation."""

from __future__ import annotations

from collections.abc import Iterable

from .contracts import (
    CVQualityAssessment,
    CVQualityEvaluationState,
    CVQualityQualificationRecord,
)
from .registry import (
    CVQualityEvaluationSpec,
    CVQualityMetricRegistry,
    CVQualityEvaluationValidationError,
    validate_quality_assessment,
)


class CVQualityReviewError(ValueError):
    """A reviewed assessment cannot be issued as a qualification record."""


def issue_reviewed_quality_record(
    source_record: CVQualityQualificationRecord,
    assessment: CVQualityAssessment,
    *,
    created_at_utc: str,
    valid_from_utc: str,
    valid_until_utc: str = "",
    code_identity_ref: str,
    build_manifest_ref: str,
    environment_profile_ref: str,
    model_manifest_refs: Iterable[str] = (),
    settings_snapshot_ref: str,
    executor_ref: str,
    reviewer_refs: Iterable[str],
    evaluation_spec: CVQualityEvaluationSpec | None = None,
    metric_registry: CVQualityMetricRegistry | None = None,
) -> CVQualityQualificationRecord:
    """Issue one immutable reviewed record from an exact evidence record.

    The caller owns metric computation and threshold semantics. This boundary
    only verifies that the reviewed assessment preserves the source evidence
    identity and that the resulting record has complete provenance.
    """

    if not isinstance(source_record, CVQualityQualificationRecord):
        raise TypeError("source_record must be a CVQualityQualificationRecord.")
    if not isinstance(assessment, CVQualityAssessment):
        raise TypeError("assessment must be a CVQualityAssessment.")
    if (
        source_record.assessment.evaluation_state
        is not CVQualityEvaluationState.NOT_EVALUATED
    ):
        raise CVQualityReviewError(
            "only a not_evaluated record can be reviewed in this issuance "
            "vertical"
        )
    if assessment.evaluation_state is CVQualityEvaluationState.NOT_EVALUATED:
        raise CVQualityReviewError(
            "reviewed issuance requires partial, complete, or failed state"
        )
    if assessment.evidence_refs != source_record.assessment.evidence_refs:
        raise CVQualityReviewError(
            "reviewed assessment must preserve exact source evidence refs"
        )
    if (evaluation_spec is None) != (metric_registry is None):
        raise CVQualityReviewError(
            "evaluation_spec and metric_registry must be supplied together"
        )
    if evaluation_spec is not None and metric_registry is not None:
        try:
            validate_quality_assessment(
                assessment,
                capability_key=source_record.capability_key,
                spec=evaluation_spec,
                registry=metric_registry,
            )
        except (TypeError, ValueError) as exc:
            raise CVQualityReviewError(
                f"reviewed assessment does not satisfy its evaluation spec ({exc})"
            ) from exc
    provenance = {
        "code_identity_ref": code_identity_ref,
        "build_manifest_ref": build_manifest_ref,
        "environment_profile_ref": environment_profile_ref,
        "settings_snapshot_ref": settings_snapshot_ref,
        "executor_ref": executor_ref,
    }
    if any(not str(value or "").strip() for value in provenance.values()):
        raise CVQualityReviewError(
            "reviewed issuance requires complete provenance refs"
        )
    reviewers = tuple(
        dict.fromkeys(
            str(item).strip()
            for item in tuple(reviewer_refs or ())
            if str(item).strip()
        )
    )
    if not reviewers:
        raise CVQualityReviewError(
            "reviewed issuance requires at least one reviewer ref"
        )
    try:
        return CVQualityQualificationRecord(
            capability_key=source_record.capability_key,
            assessment=assessment,
            created_at_utc=created_at_utc,
            valid_from_utc=valid_from_utc,
            valid_until_utc=valid_until_utc,
            code_identity_ref=code_identity_ref,
            build_manifest_ref=build_manifest_ref,
            environment_profile_ref=environment_profile_ref,
            model_manifest_refs=tuple(model_manifest_refs or ()),
            settings_snapshot_ref=settings_snapshot_ref,
            executor_ref=executor_ref,
            reviewer_refs=reviewers,
            supersedes_record_ref=source_record.record_ref,
        )
    except (TypeError, ValueError) as exc:
        raise CVQualityReviewError(
            f"reviewed quality record is invalid ({exc})"
        ) from exc


__all__ = [
    "CVQualityReviewError",
    "issue_reviewed_quality_record",
]
