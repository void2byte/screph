import pytest

from screen_selector.cv.quality import (
    CVQualityAssessment,
    CVQualityDecision,
    CVQualityEvaluationAvailability,
    CVQualityEvaluationSpec,
    CVQualityEvaluationValidationError,
    CVQualityMetricDefinition,
    CVQualityMetricDirection,
    CVQualityMetricObservation,
    CVQualityMetricRegistry,
    CVQualityReviewError,
    CVQualityThresholdProfile,
    issue_reviewed_quality_record,
    resolve_evaluation_spec,
)
from tests.test_cv_sequence_qualification import (
    _canonical_manifest,
    _record,
)


def _registry_and_spec(record):
    metric_ref = "metric.motion.endpoint_error.v1"
    threshold_ref = "threshold.motion.preview.v1"
    registry = CVQualityMetricRegistry(
        metric_definitions=(
            CVQualityMetricDefinition(
                metric_ref=metric_ref,
                unit="px",
                threshold_profile_ref=threshold_ref,
                direction=CVQualityMetricDirection.LOWER_IS_BETTER,
                definition_revision="metric-rev-1",
            ),
        ),
        threshold_profiles=(
            CVQualityThresholdProfile(
                threshold_ref=threshold_ref,
                metric_ref=metric_ref,
                unit="px",
                direction=CVQualityMetricDirection.LOWER_IS_BETTER,
                pass_limit=0.5,
                warn_limit=1.0,
                profile_revision="threshold-rev-1",
            ),
        ),
    )
    spec = CVQualityEvaluationSpec(
        capability_key=record.capability_key,
        evaluation_protocol_ref="protocol.motion_pair.v1",
        dataset_revision_refs=("dataset.synthetic.v1",),
        metric_refs=(metric_ref,),
        threshold_profile_ref=threshold_ref,
    )
    return registry, spec


def _complete_assessment(record, *, value=0.2, decision=CVQualityDecision.PASS):
    return CVQualityAssessment(
        evaluation_state="complete",
        decision=decision,
        evidence_refs=record.assessment.evidence_refs,
        metric_observations=(
            CVQualityMetricObservation(
                metric_ref="metric.motion.endpoint_error.v1",
                dataset_slice_ref="dataset.synthetic.v1/pair",
                threshold_ref="threshold.motion.preview.v1",
                value=value,
                unit="px",
                sample_count=20,
                decision=decision,
            ),
        ),
        evaluation_protocol_ref="protocol.motion_pair.v1",
        dataset_revision_refs=("dataset.synthetic.v1",),
        metric_definition_refs=("metric.motion.endpoint_error.v1",),
        threshold_profile_ref="threshold.motion.preview.v1",
    )


def test_unregistered_metric_spec_is_explicitly_unavailable():
    record = _record(_canonical_manifest(), state="not_evaluated")
    _registry, spec = _registry_and_spec(record)
    empty = CVQualityMetricRegistry()

    resolution = resolve_evaluation_spec(spec, empty)

    assert resolution.status is CVQualityEvaluationAvailability.UNAVAILABLE
    assert resolution.issue_codes == (
        "quality.metric_definition_unavailable",
    )


def test_registered_threshold_resolves_and_owns_decision_boundaries():
    record = _record(_canonical_manifest(), state="not_evaluated")
    registry, spec = _registry_and_spec(record)

    resolution = resolve_evaluation_spec(spec, registry)
    profile = resolution.threshold_profile
    assert resolution.status is CVQualityEvaluationAvailability.AVAILABLE
    assert profile is not None
    assert profile.decision_for(0.2) is CVQualityDecision.PASS
    assert profile.decision_for(0.8) is CVQualityDecision.WARN
    assert profile.decision_for(1.2) is CVQualityDecision.FAIL


def test_reviewed_issuance_rejects_threshold_decision_mismatch():
    record = _record(_canonical_manifest(), state="not_evaluated")
    registry, spec = _registry_and_spec(record)
    assessment = _complete_assessment(
        record,
        value=1.2,
        decision=CVQualityDecision.PASS,
    )

    with pytest.raises(CVQualityReviewError, match="threshold"):
        issue_reviewed_quality_record(
            record,
            assessment,
            created_at_utc="2026-07-29T11:00:00Z",
            valid_from_utc="2026-07-29T11:00:00Z",
            code_identity_ref="commit:reviewed",
            build_manifest_ref="build:full",
            environment_profile_ref="environment:reference",
            settings_snapshot_ref="settings:exact",
            executor_ref="quality.runner.v1",
            reviewer_refs=("reviewer:cv-owner",),
            evaluation_spec=spec,
            metric_registry=registry,
        )


def test_complete_assessment_with_registry_issues_reviewed_record():
    record = _record(_canonical_manifest(), state="not_evaluated")
    registry, spec = _registry_and_spec(record)
    assessment = _complete_assessment(record)

    reviewed = issue_reviewed_quality_record(
        record,
        assessment,
        created_at_utc="2026-07-29T11:00:00Z",
        valid_from_utc="2026-07-29T11:00:00Z",
        code_identity_ref="commit:reviewed",
        build_manifest_ref="build:full",
        environment_profile_ref="environment:reference",
        settings_snapshot_ref="settings:exact",
        executor_ref="quality.runner.v1",
        reviewer_refs=("reviewer:cv-owner",),
        evaluation_spec=spec,
        metric_registry=registry,
    )

    assert reviewed.assessment.decision is CVQualityDecision.PASS
    assert reviewed.supersedes_record_ref == record.record_ref
