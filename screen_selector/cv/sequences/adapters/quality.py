"""Read-only projection of owner-owned Plan 40 quality records."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Protocol

from ...quality import (
    CVQualityEvaluationState,
    CVQualityRecordReadResult,
    CVQualityRecordReadStatus,
    CVQualityValidityState,
    CVQualityQualificationRecord,
)
from ..contracts import (
    SequencePresentationStatus,
    SequenceQualificationMetricObservation,
    SequenceQualificationRecordProjection,
)
from ..experiment_manifest import SequenceExperimentManifest


class SequenceQualificationReaderLike(Protocol):
    def read_quality_record(self, record_ref: str) -> CVQualityRecordReadResult:
        """Read one exact owner-owned quality record."""


def _digest(value: object) -> str:
    normalized = str(value or "").strip().lower()
    return normalized[7:] if normalized.startswith("sha256:") else normalized


class SequenceQualificationAdapter:
    """Bind an injected Plan 40 reader to an exploratory manifest.

    This adapter never discovers files, calculates a verdict, or persists
    qualification state.  It only validates the manifest/evidence identity
    and exposes the owner's explicit availability state to Sequence.
    """

    def __init__(
        self,
        reader: SequenceQualificationReaderLike,
        *,
        clock: Callable[[], str] | None = None,
    ) -> None:
        if reader is None or not callable(
            getattr(reader, "read_quality_record", None)
        ):
            raise TypeError("reader must provide read_quality_record.")
        self._reader = reader
        self._clock = clock or self._default_clock

    @staticmethod
    def _default_clock() -> str:
        return datetime.now(timezone.utc).isoformat().replace(
            "+00:00",
            "Z",
        )

    def project(
        self,
        manifest: SequenceExperimentManifest,
    ) -> SequenceQualificationRecordProjection:
        if not isinstance(manifest, SequenceExperimentManifest):
            raise TypeError("manifest must be a SequenceExperimentManifest.")
        record_ref = str(manifest.qualification_record_ref or "").strip()
        if not record_ref:
            return self._unavailable(
                manifest,
                record_ref="unavailable",
                issue_codes=("sequence_qualification_record_unlinked",),
                message="No owner-owned qualification record is linked.",
            )
        try:
            result = self._reader.read_quality_record(record_ref)
        except Exception as exc:
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=("sequence_qualification_reader_failed",),
                message=f"Qualification record read failed ({exc}).",
            )
        if not isinstance(result, CVQualityRecordReadResult):
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=("sequence_qualification_reader_invalid_result",),
                message="Qualification owner returned an invalid read result.",
            )
        if result.status is CVQualityRecordReadStatus.UNAVAILABLE:
            return self._unavailable(
                manifest,
                record_ref=record_ref,
                issue_codes=result.issue_codes,
                message="Qualification record is unavailable.",
            )
        if result.status is CVQualityRecordReadStatus.FAILED:
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=result.issue_codes,
                message="Qualification record could not be read.",
            )
        record = result.record
        if not isinstance(record, CVQualityQualificationRecord):
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=("sequence_qualification_reader_missing_record",),
                message="Qualification owner returned no record.",
            )
        if not self._evidence_matches(manifest, record):
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=("sequence_qualification_evidence_mismatch",),
                message=(
                    "Qualification evidence does not match the exact "
                    "Sequence pair/window and output contract."
                ),
            )
        try:
            validity = record.validity_at(self._clock())
        except Exception as exc:
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=("sequence_qualification_clock_invalid",),
                message=f"Qualification validity could not be resolved ({exc}).",
            )
        assessment = record.assessment
        state = assessment.evaluation_state
        decision = assessment.decision
        try:
            metric_observations = tuple(
                SequenceQualificationMetricObservation(
                    metric_ref=item.metric_ref,
                    dataset_slice_ref=item.dataset_slice_ref,
                    threshold_ref=item.threshold_ref,
                    value=item.value,
                    unit=item.unit,
                    sample_count=item.sample_count,
                    decision=item.decision.value,
                    confidence_lower=item.confidence_lower,
                    confidence_upper=item.confidence_upper,
                )
                for item in assessment.metric_observations
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return self._failed(
                manifest,
                record_ref=record_ref,
                issue_codes=("sequence_qualification_metric_invalid",),
                message=f"Qualification metric evidence is invalid ({exc}).",
            )
        base = dict(
            experiment_id=manifest.experiment_id,
            record_ref=record.record_ref,
            capability_key=record.capability_key,
            environment_profile_ref=record.environment_profile_ref,
            environment_qualification_ref=(
                record.environment_qualification_ref
            ),
            threshold_profile_ref=assessment.threshold_profile_ref,
            evaluation_state=state.value,
            decision=decision.value,
            validity_state=validity.value,
            metric_observations=metric_observations,
            issue_codes=assessment.issue_codes,
        )
        if state is CVQualityEvaluationState.FAILED:
            return SequenceQualificationRecordProjection(
                status=SequencePresentationStatus.FAILED,
                message="Qualification evaluation failed.",
                **base,
            )
        if state is CVQualityEvaluationState.NOT_EVALUATED:
            projected = {
                **base,
                "issue_codes": (
                    *assessment.issue_codes,
                    "sequence_qualification_not_evaluated",
                ),
            }
            return SequenceQualificationRecordProjection(
                status=SequencePresentationStatus.UNAVAILABLE,
                message="Qualification has not been evaluated.",
                **projected,
            )
        if validity is not CVQualityValidityState.CURRENT:
            projected = {
                **base,
                "issue_codes": (
                    *assessment.issue_codes,
                    f"sequence_qualification_record_{validity.value}",
                ),
            }
            return SequenceQualificationRecordProjection(
                status=SequencePresentationStatus.UNAVAILABLE,
                message=f"Qualification record is {validity.value}.",
                **projected,
            )
        if state is CVQualityEvaluationState.PARTIAL:
            return SequenceQualificationRecordProjection(
                status=SequencePresentationStatus.PARTIAL,
                message="Qualification is partial.",
                **base,
            )
        return SequenceQualificationRecordProjection(
            status=SequencePresentationStatus.READY,
            message="Qualification is current.",
            **base,
        )

    @staticmethod
    def _evidence_matches(
        manifest: SequenceExperimentManifest,
        record: CVQualityQualificationRecord,
    ) -> bool:
        candidate = manifest.candidate
        selected = manifest.selected_input
        output = next(
            (
                item
                for item in manifest.output_contracts
                if item.output_kind == selected.output_kind
            ),
            None,
        )
        if output is None:
            return False
        if (
            manifest.evaluation_protocol_ref
            and record.assessment.evaluation_protocol_ref
            != manifest.evaluation_protocol_ref
        ):
            return False
        expected = {
            "project_ref": manifest.project_ref,
            "project_revision": manifest.project_revision,
            "timeline_id": manifest.timeline_id,
            "timeline_revision": manifest.timeline_revision,
            "run_id": candidate.run_id,
            "processor_id": candidate.processor_id,
            "implementation_id": candidate.implementation_id,
            "runtime_id": candidate.runtime_id,
            "selection_kind": selected.input_kind,
            "start_frame": selected.start_frame,
            "end_frame": selected.end_frame,
            "anchor_frame": selected.anchor_frame,
            "output_kind": selected.output_kind,
            "output_schema_version": output.schema_version,
            "alignment": output.alignment,
            "coordinate_space": output.coordinate_space,
            "clock_domain": output.clock_domain,
            "view_kind": selected.view_kind,
        }
        matching = []
        for evidence in record.assessment.evidence_refs:
            values = {
                "project_ref": evidence.project_ref,
                "project_revision": evidence.project_revision,
                "timeline_id": evidence.timeline_id,
                "timeline_revision": evidence.timeline_revision,
                "run_id": evidence.run_id,
                "processor_id": evidence.processor_id,
                "implementation_id": evidence.implementation_id,
                "runtime_id": evidence.runtime_id,
                "selection_kind": evidence.selection_kind,
                "start_frame": evidence.start_frame,
                "end_frame": evidence.end_frame,
                "anchor_frame": evidence.anchor_frame,
                "output_kind": evidence.output_kind,
                "output_schema_version": evidence.output_schema_version,
                "alignment": evidence.alignment,
                "coordinate_space": evidence.coordinate_space,
                "clock_domain": evidence.clock_domain,
                "view_kind": evidence.view_kind,
            }
            if values != expected:
                continue
            if _digest(evidence.input_snapshot_hash) != _digest(
                candidate.input_snapshot_hash
            ):
                continue
            if _digest(evidence.config_hash) != _digest(candidate.config_hash):
                continue
            if _digest(evidence.recipe_hash) != _digest(candidate.recipe_hash):
                continue
            if _digest(evidence.output_schema_digest) != _digest(
                output.schema_digest
            ):
                continue
            matching.append(evidence)
        return len(matching) == 1

    @staticmethod
    def _unavailable(
        manifest: SequenceExperimentManifest,
        *,
        record_ref: str,
        issue_codes: tuple[str, ...],
        message: str,
    ) -> SequenceQualificationRecordProjection:
        return SequenceQualificationRecordProjection(
            experiment_id=manifest.experiment_id,
            record_ref=record_ref,
            status=SequencePresentationStatus.UNAVAILABLE,
            issue_codes=issue_codes or ("sequence_qualification_unavailable",),
            message=message,
        )

    @staticmethod
    def _failed(
        manifest: SequenceExperimentManifest,
        *,
        record_ref: str,
        issue_codes: tuple[str, ...],
        message: str,
    ) -> SequenceQualificationRecordProjection:
        return SequenceQualificationRecordProjection(
            experiment_id=manifest.experiment_id,
            record_ref=record_ref,
            status=SequencePresentationStatus.FAILED,
            issue_codes=issue_codes or ("sequence_qualification_failed",),
            message=message,
        )
