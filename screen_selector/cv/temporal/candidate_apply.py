"""Explicit CV-run to Selector temporal-markup preview/apply boundary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
from typing import Protocol

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.result_store.temporal_store import (
    RunFreshnessStatus,
    StoredRunStatus,
)
from screen_selector.cv.temporal.contracts import TemporalProjectBinding
from screen_selector.cv.temporal.output_schema import (
    TemporalOutputAlignment,
    TemporalOutputSchema,
    TemporalValueKind,
)
from screen_selector.cv.temporal.processors.tracker_mil import (
    TRACK_OBSERVATION_CLOCK_DOMAIN,
    TRACK_OBSERVATION_COORDINATE_SPACE,
    TRACK_OBSERVATION_SCHEMA_VERSION,
    TRACK_OBSERVATION_UNITS,
)
from screen_selector.cv.tracking.review import (
    TemporalTrackCandidateRef,
    TemporalTrackCandidateSet,
    TemporalTrackReviewDecision,
)
from screen_selector.selector.application.temporal_markup_service import (
    TemporalMarkupService,
    TemporalMarkupSnapshot,
)
from screen_selector.selector.application.temporal_track_batch_apply import (
    TemporalTrackBatchApplyPlan,
    TemporalTrackBatchApplyService,
    TemporalTrackBatchProposal,
    TemporalTrackBatchProposalItem,
)
from screen_selector.selector.domain.temporal_markup import (
    TemporalTrack,
    TemporalTrackObservation,
)


@dataclass(frozen=True, slots=True)
class TemporalTrackApplyPlan:
    run_id: str
    track: TemporalTrack
    expected_revision: int
    preview: dict
    input_snapshot_hash: str = ""
    run_digest: str = ""
    project_ref: str = ""
    project_generation: int | None = None
    timeline_id: str = ""
    timeline_revision: int | None = None
    source_revisions: Mapping[str, str] | None = None


class TemporalTrackApplyEligibilityStatus(str, Enum):
    READY = "ready"
    PARTIAL = "partial"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class TemporalTrackApplyEligibility:
    """Typed, fail-closed result for the run-to-canonical boundary."""

    run_id: str
    status: TemporalTrackApplyEligibilityStatus
    eligible: bool
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    run_status: str = ""
    terminal_committed: bool = False
    coverage_complete: bool = False
    partial: bool = False
    requested_count: int = 0
    visited_count: int = 0
    succeeded_count: int = 0
    empty_count: int = 0
    gap_count: int = 0
    failed_count: int = 0


class TemporalTrackApplyPreflightError(ValueError):
    """A CV run is not eligible for Selector canonical temporal apply."""

    def __init__(
        self,
        message: str,
        *,
        issue_code: str = "temporal_track_apply_preflight_failed",
        eligibility_status: (
            TemporalTrackApplyEligibilityStatus | None
        ) = None,
        missing_candidate_ids: tuple[str, ...] = (),
        deferred_candidate_ids: tuple[str, ...] = (),
        blocking_candidate_ids: tuple[str, ...] = (),
    ) -> None:
        super().__init__(str(message or "").strip())
        self.issue_code = str(issue_code or "").strip()
        if not self.issue_code:
            raise ValueError("Temporal apply issue_code is required.")
        self.eligibility_status = (
            eligibility_status
            if eligibility_status is None
            or isinstance(
                eligibility_status,
                TemporalTrackApplyEligibilityStatus,
            )
            else TemporalTrackApplyEligibilityStatus(eligibility_status)
        )
        self.missing_candidate_ids = _normalized_candidate_ids(
            missing_candidate_ids
        )
        self.deferred_candidate_ids = _normalized_candidate_ids(
            deferred_candidate_ids
        )
        self.blocking_candidate_ids = _normalized_candidate_ids(
            (
                *blocking_candidate_ids,
                *self.missing_candidate_ids,
                *self.deferred_candidate_ids,
            )
        )


def _normalized_candidate_ids(values) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            str(item).strip()
            for item in tuple(values or ())
            if str(item).strip()
        )
    )


class TemporalTrackingReviewStoreLike(Protocol):
    def read_temporal_track_candidates(
        self,
        *,
        source_id: str,
    ) -> TemporalTrackCandidateSet: ...

    def latest_temporal_track_review_by_candidate(
        self,
        *,
        source_id: str,
    ) -> dict[str, TemporalTrackReviewDecision]: ...


@dataclass(frozen=True, slots=True)
class TemporalReviewedTrackBatchApplyPlan:
    run_id: str
    source_id: str
    candidate_set_digest: str
    review_decisions: tuple[
        tuple[str, str, str],
        ...,
    ]
    selector_plan: TemporalTrackBatchApplyPlan
    input_snapshot_hash: str
    run_digest: str
    project_ref: str = ""
    project_generation: int | None = None
    timeline_id: str = ""
    timeline_revision: int | None = None
    source_revisions: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        source_id = str(self.source_id or "").strip()
        if not run_id or not source_id:
            raise ValueError(
                "Reviewed temporal batch run/source identity is required."
            )
        if not isinstance(self.selector_plan, TemporalTrackBatchApplyPlan):
            raise TypeError(
                "Reviewed temporal batch requires a Selector apply plan."
            )
        rows = tuple(self.review_decisions or ())
        if not rows:
            raise ValueError(
                "Reviewed temporal batch requires review decisions."
            )
        if len({item[0] for item in rows}) != len(rows):
            raise ValueError(
                "Reviewed temporal batch candidate ids must be unique."
            )
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "review_decisions", rows)
        if not str(self.run_digest or "").startswith("sha256:"):
            raise ValueError("Reviewed temporal batch run_digest is required.")


def _run_status_value(record) -> str:
    return str(getattr(getattr(record, "status", None), "value", getattr(record, "status", "")) or "")


def _run_digest(record) -> str:
    coverage = getattr(record, "coverage", None)
    payload = {
        "run_id": str(getattr(record, "run_id", "") or ""),
        "status": _run_status_value(record),
        "processor_id": str(getattr(record, "processor_id", "") or ""),
        "input_snapshot_hash": str(
            getattr(record, "input_snapshot_hash", "") or ""
        ),
        "config_hash": str(getattr(record, "config_hash", "") or ""),
        "coverage": {
            name: int(getattr(coverage, name, 0) or 0)
            for name in (
                "requested_count",
                "visited_count",
                "succeeded_count",
                "empty_count",
                "gap_count",
                "failed_count",
            )
        },
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _source_digest(input_snapshot_hash: str) -> str:
    value = str(input_snapshot_hash or "").strip().lower()
    if len(value) == 64 and all(item in "0123456789abcdef" for item in value):
        return f"sha256:{value}"
    return f"sha256:{hashlib.sha256(value.encode('utf-8')).hexdigest()}"


def _eligibility(
    *,
    run_id: str,
    query_service,
    current_project_binding: TemporalProjectBinding | None,
    current_timeline_id: str | None,
    current_timeline_revision: int | None,
    current_revisions: Mapping[str, str] | None,
) -> tuple[
    TemporalTrackApplyEligibility,
    object | None,
    Mapping[str, object] | None,
]:
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        return (
            _eligibility_failure(
                "",
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_run_id_invalid",
                message="Temporal apply requires a run id.",
            ),
            None,
            None,
        )
    try:
        record = query_service.get_run(normalized_run_id)
    except Exception as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.UNAVAILABLE,
                issue_code="temporal_tracking_run_unavailable",
                message=(
                    f"Temporal run {normalized_run_id!r} is unavailable "
                    f"({type(exc).__name__}: {exc})."
                ),
            ),
            None,
            None,
        )
    status = _run_status_value(record)
    if status != StoredRunStatus.COMPLETED.value:
        report_status = (
            TemporalTrackApplyEligibilityStatus.FAILED
            if status == StoredRunStatus.FAILED.value
            else (
                TemporalTrackApplyEligibilityStatus.PARTIAL
                if status == StoredRunStatus.PARTIAL.value
                else TemporalTrackApplyEligibilityStatus.UNAVAILABLE
            )
        )
        return (
            _eligibility_failure(
                normalized_run_id,
                status=report_status,
                issue_code=(
                    "temporal_tracking_run_incomplete"
                    if status == StoredRunStatus.PARTIAL.value
                    else "temporal_tracking_run_not_completed"
                ),
                message=(
                    f"Temporal run {normalized_run_id!r} is not applyable: "
                    f"status={status or 'unknown'}."
                ),
                run_status=status,
                partial=status == StoredRunStatus.PARTIAL.value,
            ),
            record,
            None,
        )
    if bool(getattr(record, "stale", False)):
        reason = str(getattr(record, "stale_reason", "") or "stale")
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.STALE,
                issue_code="temporal_tracking_run_stale",
                message=(
                    f"Temporal run {normalized_run_id!r} is stale: {reason}."
                ),
                run_status=status,
            ),
            record,
            None,
        )
    try:
        snapshot = query_service.get_run_input_snapshot(normalized_run_id)
    except Exception as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_input_snapshot_invalid",
                message=(
                    f"Temporal run {normalized_run_id!r} input snapshot is "
                    f"unavailable ({type(exc).__name__}: {exc})."
                ),
                run_status=status,
            ),
            record,
            None,
        )
    if not isinstance(snapshot, Mapping):
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_input_snapshot_invalid",
                message=(
                    f"Temporal run {normalized_run_id!r} has no valid input "
                    "snapshot."
                ),
                run_status=status,
            ),
            record,
            None,
        )
    try:
        _input_snapshot_entry_refs(snapshot)
    except (TypeError, ValueError) as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_input_snapshot_invalid",
                message=(
                    f"Temporal run {normalized_run_id!r} has an invalid frozen "
                    f"input snapshot ({exc})."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    if not isinstance(current_project_binding, TemporalProjectBinding):
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.UNAVAILABLE,
                issue_code="temporal_tracking_project_context_unavailable",
                message="Current Selector project identity is unavailable.",
                run_status=status,
            ),
            record,
            snapshot,
        )
    normalized_timeline_id = str(current_timeline_id or "").strip()
    if (
        not normalized_timeline_id
        or isinstance(current_timeline_revision, bool)
        or not isinstance(current_timeline_revision, int)
        or current_timeline_revision < 0
    ):
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.UNAVAILABLE,
                issue_code="temporal_tracking_timeline_context_unavailable",
                message="Current Capture timeline identity is unavailable.",
                run_status=status,
            ),
            record,
            snapshot,
        )
    if not isinstance(current_revisions, Mapping) or not current_revisions:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.UNAVAILABLE,
                issue_code="temporal_tracking_source_context_unavailable",
                message="Current Capture source revisions are unavailable.",
                run_status=status,
            ),
            record,
            snapshot,
        )
    normalized_revisions = {
        str(asset_id or "").strip(): str(revision or "").strip()
        for asset_id, revision in current_revisions.items()
    }
    if any(
        not asset_id or not revision
        for asset_id, revision in normalized_revisions.items()
    ):
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_source_context_invalid",
                message="Current Capture source revisions are invalid.",
                run_status=status,
            ),
            record,
            snapshot,
        )
    stored_ref = str(snapshot.get("project_ref") or "").strip()
    if stored_ref != current_project_binding.project_ref:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.STALE,
                issue_code="temporal_tracking_project_mismatch",
                message=(
                    f"Temporal run {normalized_run_id!r} belongs to another "
                    "project."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    stored_generation = snapshot.get("project_generation")
    try:
        normalized_generation = (
            int(stored_generation)
            if stored_generation is not None
            and not isinstance(stored_generation, bool)
            else None
        )
    except (TypeError, ValueError, OverflowError):
        normalized_generation = None
    if normalized_generation != current_project_binding.project_generation:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.STALE,
                issue_code="temporal_tracking_project_revision_mismatch",
                message=(
                    f"Temporal run {normalized_run_id!r} belongs to another "
                    "project revision."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    stored_timeline_id = str(snapshot.get("timeline_id") or "").strip()
    try:
        stored_timeline_revision = (
            int(snapshot["timeline_revision"])
            if not isinstance(snapshot.get("timeline_revision"), bool)
            else -1
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        stored_timeline_revision = -1
    if stored_timeline_id != normalized_timeline_id:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.STALE,
                issue_code="temporal_tracking_timeline_mismatch",
                message=(
                    f"Temporal run {normalized_run_id!r} belongs to another "
                    "timeline."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    if stored_timeline_revision != current_timeline_revision:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.STALE,
                issue_code="temporal_tracking_timeline_revision_mismatch",
                message=(
                    f"Temporal run {normalized_run_id!r} belongs to another "
                    "timeline revision."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    try:
        freshness = query_service.evaluate_freshness(
            normalized_run_id,
            normalized_revisions,
        )
    except Exception as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_source_freshness_unavailable",
                message=(
                    f"Temporal run {normalized_run_id!r} source freshness "
                    f"could not be verified ({type(exc).__name__}: {exc})."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    freshness_value = str(getattr(freshness, "value", freshness) or "")
    if freshness_value != RunFreshnessStatus.CURRENT.value:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.STALE,
                issue_code="temporal_tracking_source_revision_mismatch",
                message=(
                    f"Temporal run {normalized_run_id!r} source freshness is "
                    f"{freshness_value or 'unknown'}."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    commit_validator = getattr(
        query_service,
        "validate_terminal_commit",
        None,
    )
    inventory_reader = getattr(query_service, "query_track_inventory", None)
    if not callable(commit_validator) or not callable(inventory_reader):
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.UNAVAILABLE,
                issue_code="temporal_tracking_commit_query_unavailable",
                message=(
                    f"Temporal run {normalized_run_id!r} has no terminal "
                    "commit validation query."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    try:
        commit_validator(
            normalized_run_id,
            required_indexes=("track_inventory",),
        )
        inventory_reader(normalized_run_id)
    except Exception as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.UNAVAILABLE,
                issue_code="temporal_tracking_terminal_commit_invalid",
                message=(
                    f"Temporal run {normalized_run_id!r} has no valid terminal "
                    f"commit ({type(exc).__name__}: {exc})."
                ),
                run_status=status,
            ),
            record,
            snapshot,
        )
    blocking_run_issue = next(
        (
            str(issue.get("code") or "")
            for issue in tuple(getattr(record, "issues", ()) or ())
            if (
                isinstance(issue, Mapping)
                and str(issue.get("code") or "")
                in {
                    "input_snapshot_mismatch",
                    "flush_contract_failed",
                }
            )
        ),
        "",
    )
    if blocking_run_issue:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_run_contract_failed",
                message=(
                    f"Temporal run {normalized_run_id!r} violated the frozen "
                    f"execution contract ({blocking_run_issue})."
                ),
                run_status=status,
                terminal_committed=True,
            ),
            record,
            snapshot,
        )
    try:
        _validated_track_output_schema(
            query_service,
            normalized_run_id,
        )
    except Exception as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_output_schema_invalid",
                message=(
                    f"Temporal run {normalized_run_id!r} has no compatible "
                    f"track output schema ({exc})."
                ),
                run_status=status,
                terminal_committed=True,
            ),
            record,
            snapshot,
        )
    try:
        coverage = _coverage_values(record)
    except (TypeError, ValueError) as exc:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.FAILED,
                issue_code="temporal_tracking_coverage_invalid",
                message=(
                    f"Temporal run {normalized_run_id!r} has invalid coverage "
                    f"({exc})."
                ),
                run_status=status,
                terminal_committed=True,
            ),
            record,
            snapshot,
        )
    (
        requested_count,
        visited_count,
        succeeded_count,
        empty_count,
        gap_count,
        failed_count,
    ) = coverage
    coverage_complete = (
        requested_count > 0
        and visited_count == requested_count
        and succeeded_count + empty_count == visited_count
        and gap_count == 0
        and failed_count == 0
    )
    partial = not coverage_complete
    if partial:
        return (
            _eligibility_failure(
                normalized_run_id,
                status=TemporalTrackApplyEligibilityStatus.PARTIAL,
                issue_code="temporal_tracking_run_incomplete",
                message=(
                    f"Temporal run {normalized_run_id!r} has partial coverage; "
                    "review/apply requires complete coverage."
                ),
                run_status=status,
                terminal_committed=True,
                coverage_complete=coverage_complete,
                partial=True,
                coverage=coverage,
            ),
            record,
            snapshot,
        )
    return (
        TemporalTrackApplyEligibility(
            run_id=normalized_run_id,
            status=TemporalTrackApplyEligibilityStatus.READY,
            eligible=True,
            issue_codes=(),
            message="Temporal run is eligible for canonical apply.",
            run_status=status,
            terminal_committed=True,
            coverage_complete=coverage_complete,
            partial=partial,
            requested_count=requested_count,
            visited_count=visited_count,
            succeeded_count=succeeded_count,
            empty_count=empty_count,
            gap_count=gap_count,
            failed_count=failed_count,
        ),
        record,
        snapshot,
    )


def evaluate_temporal_track_apply_eligibility(
    *,
    run_id: str,
    query_service,
    current_project_binding: TemporalProjectBinding | None,
    current_timeline_id: str | None,
    current_timeline_revision: int | None,
    current_revisions: Mapping[str, str] | None,
) -> TemporalTrackApplyEligibility:
    report, _record, _snapshot = _eligibility(
        run_id=run_id,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    return report


def _preflight_run(
    *,
    run_id: str,
    query_service,
    current_project_binding: TemporalProjectBinding | None,
    current_timeline_id: str | None,
    current_timeline_revision: int | None,
    current_revisions: Mapping[str, str] | None,
) -> tuple[
    object,
    Mapping[str, object],
    TemporalTrackApplyEligibility,
]:
    report, record, snapshot = _eligibility(
        run_id=run_id,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    if not report.eligible or record is None or snapshot is None:
        raise TemporalTrackApplyPreflightError(
            report.message,
            issue_code=(
                report.issue_codes[0]
                if report.issue_codes
                else "temporal_track_apply_preflight_failed"
            ),
            eligibility_status=report.status,
        )
    return record, snapshot, report


def _eligibility_failure(
    run_id: str,
    *,
    status: TemporalTrackApplyEligibilityStatus,
    issue_code: str,
    message: str,
    run_status: str = "",
    terminal_committed: bool = False,
    coverage_complete: bool = False,
    partial: bool = False,
    coverage: tuple[int, int, int, int, int, int] = (0, 0, 0, 0, 0, 0),
) -> TemporalTrackApplyEligibility:
    return TemporalTrackApplyEligibility(
        run_id=run_id,
        status=status,
        eligible=False,
        issue_codes=(issue_code,),
        message=message,
        run_status=run_status,
        terminal_committed=terminal_committed,
        coverage_complete=coverage_complete,
        partial=partial,
        requested_count=coverage[0],
        visited_count=coverage[1],
        succeeded_count=coverage[2],
        empty_count=coverage[3],
        gap_count=coverage[4],
        failed_count=coverage[5],
    )


def _coverage_values(
    record,
) -> tuple[int, int, int, int, int, int]:
    coverage = getattr(record, "coverage", None)
    names = (
        "requested_count",
        "visited_count",
        "succeeded_count",
        "empty_count",
        "gap_count",
        "failed_count",
    )
    values = []
    for name in names:
        raw = getattr(coverage, name, None)
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise TypeError(f"{name} is not an integer")
        if raw < 0:
            raise ValueError(f"{name} is negative")
        values.append(raw)
    (
        requested_count,
        visited_count,
        succeeded_count,
        empty_count,
        _gap_count,
        _failed_count,
    ) = values
    if (
        visited_count > requested_count
        or succeeded_count + empty_count > visited_count
    ):
        raise ValueError("coverage counts are inconsistent")
    return tuple(values)


def _input_snapshot_entry_refs(
    snapshot: Mapping[str, object],
) -> dict[int, SourceFrameRef]:
    entries = snapshot.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("entries are unavailable")
    refs: dict[int, SourceFrameRef] = {}
    for raw_entry in entries:
        if not isinstance(raw_entry, Mapping):
            raise ValueError("entry is not an object")
        raw_sequence = raw_entry.get("sequence_number")
        if (
            isinstance(raw_sequence, bool)
            or not isinstance(raw_sequence, int)
            or raw_sequence < 0
            or raw_sequence in refs
        ):
            raise ValueError("entry sequence identity is invalid")
        raw_ref = raw_entry.get("source_frame_ref")
        if not isinstance(raw_ref, Mapping):
            raise ValueError("entry source identity is unavailable")
        refs[raw_sequence] = SourceFrameRef.from_dict(raw_ref)
    return refs


def _validated_track_output_schema(
    query_service,
    run_id: str,
) -> TemporalOutputSchema:
    reader = getattr(query_service, "get_run_provenance", None)
    if not callable(reader):
        raise LookupError("run provenance query is unavailable")
    provenance = reader(run_id)
    if not isinstance(provenance, Mapping):
        raise ValueError("run provenance is invalid")
    raw_schemas = provenance.get("output_schemas")
    if not isinstance(raw_schemas, list):
        raise ValueError("output schemas are unavailable")
    matches = tuple(
        raw
        for raw in raw_schemas
        if (
            isinstance(raw, Mapping)
            and str(raw.get("output_kind") or "")
            == "track_observation"
        )
    )
    if len(matches) != 1:
        raise ValueError("track output schema is missing or ambiguous")
    schema = TemporalOutputSchema.from_mapping(matches[0])
    fields = {field.path: field for field in schema.fields}
    track_id = fields.get("track_id")
    state = fields.get("state")
    confidence = fields.get("confidence")
    if (
        schema.schema_version != TRACK_OBSERVATION_SCHEMA_VERSION
        or schema.alignment is not TemporalOutputAlignment.FRAME
        or schema.coordinate_space != TRACK_OBSERVATION_COORDINATE_SPACE
        or schema.clock_domain != TRACK_OBSERVATION_CLOCK_DOMAIN
        or track_id is None
        or track_id.value_kind is not TemporalValueKind.TEXT
        or track_id.role != "entity_id"
        or state is None
        or state.value_kind is not TemporalValueKind.TEXT
        or state.role != "state"
        or confidence is None
        or confidence.value_kind is not TemporalValueKind.FLOAT
        or confidence.unit != TRACK_OBSERVATION_UNITS["confidence"]
    ):
        raise ValueError("track output schema contract is incompatible")
    return schema


def _revalidate_plan(
    plan: TemporalTrackApplyPlan,
    *,
    query_service,
    current_project_binding: TemporalProjectBinding | None,
    current_timeline_id: str | None,
    current_timeline_revision: int | None,
    current_revisions: Mapping[str, str] | None,
) -> None:
    record, snapshot, _eligibility_report = _preflight_run(
        run_id=plan.run_id,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    current_hash = str(getattr(record, "input_snapshot_hash", "") or "")
    if plan.input_snapshot_hash and current_hash != plan.input_snapshot_hash:
        raise TemporalTrackApplyPreflightError(
            f"Temporal run {plan.run_id!r} input snapshot changed after preview.",
            issue_code="temporal_tracking_input_changed_after_preview",
        )
    if plan.run_digest and _run_digest(record) != plan.run_digest:
        raise TemporalTrackApplyPreflightError(
            f"Temporal run {plan.run_id!r} changed after preview.",
            issue_code="temporal_tracking_run_changed_after_preview",
        )
    del record


def prepare_temporal_track_apply(
    *,
    run_id: str,
    query_service,
    markup_service: TemporalMarkupService,
    track_id: str,
    label: str,
    current_project_binding: TemporalProjectBinding | None = None,
    current_timeline_id: str | None = None,
    current_timeline_revision: int | None = None,
    current_revisions: Mapping[str, str] | None = None,
) -> TemporalTrackApplyPlan:
    record, input_snapshot, _eligibility_report = _preflight_run(
        run_id=run_id,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    input_refs = _input_snapshot_entry_refs(input_snapshot)
    observations = []
    for item in query_service.query_run_observations(run_id):
        if item.output_kind != "track_observation":
            continue
        if str(item.payload.get("track_id") or "") != track_id:
            continue
        observations.append(
            _temporal_track_observation(
                item,
                expected_refs=input_refs,
            )
        )
    if not observations:
        raise ValueError(f"Run {run_id!r} has no observations for track {track_id!r}.")
    snapshot = markup_service.snapshot()
    existing_track = next(
        (item for item in snapshot.tracks if item.track_id == track_id), None
    )
    protected_count = 0
    if existing_track is not None:
        protected = {
            item.source_frame_ref: item
            for item in existing_track.observations
            if item.protected_from_cv
        }
        if protected:
            observations = [
                protected.get(item.source_frame_ref, item) for item in observations
            ]
            present_refs = {item.source_frame_ref for item in observations}
            observations.extend(
                item for ref, item in protected.items() if ref not in present_refs
            )
            protected_count = len(protected)
    track = TemporalTrack(
        track_id=track_id,
        label=label,
        observations=tuple(observations),
        source_run_id=run_id,
        metadata={
            "processor_id": record.processor_id,
            "input_snapshot_hash": record.input_snapshot_hash,
            "config_hash": record.config_hash,
            "output_schema_version": TRACK_OBSERVATION_SCHEMA_VERSION,
            "coordinate_space": TRACK_OBSERVATION_COORDINATE_SPACE,
            "clock_domain": TRACK_OBSERVATION_CLOCK_DOMAIN,
            "source_digest": _source_digest(record.input_snapshot_hash),
            "run_digest": _run_digest(record),
        },
    )
    return TemporalTrackApplyPlan(
        run_id,
        track,
        snapshot.revision,
        {
            "track_id": track_id,
            "label": label,
            "observation_count": len(observations),
            "keyframe_count": sum(item.keyframe for item in observations),
            "lost_count": sum(item.state == "lost" for item in observations),
            "expected_revision": snapshot.revision,
            "protected_manual_count": protected_count,
        },
        input_snapshot_hash=str(getattr(record, "input_snapshot_hash", "") or ""),
        run_digest=_run_digest(record),
        project_ref=str(input_snapshot.get("project_ref") or ""),
        project_generation=(
            int(input_snapshot["project_generation"])
            if input_snapshot.get("project_generation") is not None
            else None
        ),
        timeline_id=str(input_snapshot.get("timeline_id") or ""),
        timeline_revision=int(input_snapshot["timeline_revision"]),
        source_revisions=dict(current_revisions or {}),
    )


def apply_temporal_track_plan(
    plan: TemporalTrackApplyPlan,
    markup_service: TemporalMarkupService,
    *,
    query_service,
    current_project_binding: TemporalProjectBinding | None = None,
    current_timeline_id: str | None = None,
    current_timeline_revision: int | None = None,
    current_revisions: Mapping[str, str] | None = None,
) -> TemporalMarkupSnapshot:
    _revalidate_plan(
        plan,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    return markup_service.apply_track(
        plan.track,
        expected_revision=plan.expected_revision,
    )


def build_temporal_track_candidate_set(
    *,
    run_id: str,
    query_service,
    source_id: str = "",
    labels: Mapping[str, str] | None = None,
    current_project_binding: TemporalProjectBinding | None = None,
    current_timeline_id: str | None = None,
    current_timeline_revision: int | None = None,
    current_revisions: Mapping[str, str] | None = None,
) -> TemporalTrackCandidateSet:
    """Build immutable Plan 38E refs from the committed track index."""

    record, input_snapshot, _eligibility_report = _preflight_run(
        run_id=run_id,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    inventory = tuple(query_service.query_track_inventory(run_id))
    track_rows = tuple(
        item
        for item in inventory
        if str(getattr(item, "output_kind", "") or "")
        == "track_observation"
    )
    if not track_rows:
        raise TemporalTrackApplyPreflightError(
            f"Temporal run {run_id!r} has no track candidates.",
            issue_code="temporal_tracking_candidates_unavailable",
        )
    label_by_track = {
        str(key): str(value)
        for key, value in dict(labels or {}).items()
    }
    candidates = tuple(
        TemporalTrackCandidateRef(
            candidate_id=str(item.track_id),
            run_id=run_id,
            track_id=str(item.track_id),
            output_kind=str(item.output_kind),
            first_sequence=int(item.first_sequence),
            last_sequence=int(item.last_sequence),
            observation_count=int(item.observation_count),
            label=label_by_track.get(str(item.track_id), str(item.track_id)),
        )
        for item in track_rows
    )
    return TemporalTrackCandidateSet(
        source_id=str(source_id or run_id),
        run_id=run_id,
        input_snapshot_hash=str(
            getattr(record, "input_snapshot_hash", "") or ""
        ),
        project_ref=str(input_snapshot.get("project_ref") or ""),
        project_generation=(
            int(input_snapshot["project_generation"])
            if input_snapshot.get("project_generation") is not None
            else None
        ),
        candidates=candidates,
    )


def prepare_reviewed_temporal_track_batch_apply(
    *,
    run_id: str,
    source_id: str,
    query_service,
    review_store: TemporalTrackingReviewStoreLike,
    markup_service: TemporalMarkupService,
    current_project_binding: TemporalProjectBinding | None = None,
    current_timeline_id: str | None = None,
    current_timeline_revision: int | None = None,
    current_revisions: Mapping[str, str] | None = None,
) -> TemporalReviewedTrackBatchApplyPlan:
    """Resolve accepted review refs into one Selector-owned batch preview."""

    record, input_snapshot, _eligibility_report = _preflight_run(
        run_id=run_id,
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    package = review_store.read_temporal_track_candidates(
        source_id=source_id,
    )
    if package.run_id != run_id:
        raise TemporalTrackApplyPreflightError(
            "Temporal review package references another run.",
            issue_code="temporal_tracking_review_run_mismatch",
        )
    if package.input_snapshot_hash != str(
        getattr(record, "input_snapshot_hash", "") or ""
    ):
        raise TemporalTrackApplyPreflightError(
            "Temporal review package input snapshot changed.",
            issue_code="temporal_tracking_review_input_mismatch",
        )
    if package.project_ref != str(input_snapshot.get("project_ref") or ""):
        raise TemporalTrackApplyPreflightError(
            "Temporal review package belongs to another project.",
            issue_code="temporal_tracking_review_project_mismatch",
        )
    stored_generation = input_snapshot.get("project_generation")
    resolved_generation = (
        int(stored_generation) if stored_generation is not None else None
    )
    if package.project_generation != resolved_generation:
        raise TemporalTrackApplyPreflightError(
            "Temporal review package belongs to another project revision.",
            issue_code="temporal_tracking_review_project_revision_mismatch",
        )
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id=source_id,
    )
    missing = tuple(
        item.candidate_id
        for item in package.candidates
        if item.candidate_id not in latest
    )
    deferred = tuple(
        item.candidate_id
        for item in package.candidates
        if (
            item.candidate_id in latest
            and latest[item.candidate_id].decision == "deferred"
        )
    )
    if missing or deferred:
        raise TemporalTrackApplyPreflightError(
            "Temporal batch apply requires an explicit accepted/rejected "
            "decision for every candidate.",
            issue_code="temporal_tracking_review_incomplete",
            missing_candidate_ids=missing,
            deferred_candidate_ids=deferred,
        )
    accepted_refs = tuple(
        item
        for item in package.candidates
        if latest[item.candidate_id].decision == "accepted"
    )
    if not accepted_refs:
        raise TemporalTrackApplyPreflightError(
            "Temporal batch apply has no accepted candidates.",
            issue_code="temporal_tracking_no_accepted_candidates",
            blocking_candidate_ids=tuple(
                item.candidate_id for item in package.candidates
            ),
        )
    observations_by_track: dict[str, list[object]] = {
        item.track_id: [] for item in accepted_refs
    }
    input_refs = _input_snapshot_entry_refs(input_snapshot)
    for observation in query_service.query_run_observations(run_id):
        if observation.output_kind != "track_observation":
            continue
        track_id = str(observation.payload.get("track_id") or "")
        if track_id in observations_by_track:
            observations_by_track[track_id].append(observation)
    proposal_items: list[TemporalTrackBatchProposalItem] = []
    for candidate in accepted_refs:
        observations = tuple(observations_by_track[candidate.track_id])
        sequences = tuple(int(item.sequence_number) for item in observations)
        if (
            len(observations) != candidate.observation_count
            or not sequences
            or min(sequences) != candidate.first_sequence
            or max(sequences) != candidate.last_sequence
        ):
            raise TemporalTrackApplyPreflightError(
                f"Committed observations changed for candidate "
                f"{candidate.candidate_id!r}.",
                issue_code="temporal_tracking_candidate_observations_changed",
                blocking_candidate_ids=(candidate.candidate_id,),
            )
        track_observations = tuple(
            _temporal_track_observation(
                item,
                expected_refs=input_refs,
            )
            for item in observations
        )
        decision = latest[candidate.candidate_id]
        proposal_items.append(
            TemporalTrackBatchProposalItem(
                candidate_id=candidate.candidate_id,
                review_decision_id=decision.decision_id,
                track=TemporalTrack(
                    track_id=candidate.track_id,
                    label=candidate.label,
                    observations=track_observations,
                    source_run_id=run_id,
                    metadata={
                        "processor_id": record.processor_id,
                        "input_snapshot_hash": record.input_snapshot_hash,
                        "config_hash": record.config_hash,
                        "output_schema_version": (
                            TRACK_OBSERVATION_SCHEMA_VERSION
                        ),
                        "coordinate_space": (
                            TRACK_OBSERVATION_COORDINATE_SPACE
                        ),
                        "clock_domain": TRACK_OBSERVATION_CLOCK_DOMAIN,
                        "source_digest": _source_digest(
                            record.input_snapshot_hash
                        ),
                        "run_digest": _run_digest(record),
                    },
                ),
            )
        )
    proposal = TemporalTrackBatchProposal(
        run_id=run_id,
        candidate_set_digest=package.candidate_set_digest,
        accepted=tuple(proposal_items),
        rejected_candidate_ids=tuple(
            item.candidate_id
            for item in package.candidates
            if latest[item.candidate_id].decision == "rejected"
        ),
    )
    selector_plan = TemporalTrackBatchApplyService(
        markup_service
    ).preview(proposal)
    review_rows = tuple(
        (
            candidate.candidate_id,
            latest[candidate.candidate_id].decision_id,
            latest[candidate.candidate_id].decision_digest,
        )
        for candidate in package.candidates
    )
    return TemporalReviewedTrackBatchApplyPlan(
        run_id=run_id,
        source_id=source_id,
        candidate_set_digest=package.candidate_set_digest,
        review_decisions=review_rows,
        selector_plan=selector_plan,
        input_snapshot_hash=str(
            getattr(record, "input_snapshot_hash", "") or ""
        ),
        run_digest=_run_digest(record),
        project_ref=package.project_ref,
        project_generation=package.project_generation,
        timeline_id=str(input_snapshot.get("timeline_id") or ""),
        timeline_revision=int(input_snapshot["timeline_revision"]),
        source_revisions=dict(current_revisions or {}),
    )


def apply_reviewed_temporal_track_batch_plan(
    plan: TemporalReviewedTrackBatchApplyPlan,
    *,
    query_service,
    review_store: TemporalTrackingReviewStoreLike,
    markup_service: TemporalMarkupService,
    current_project_binding: TemporalProjectBinding | None = None,
    current_timeline_id: str | None = None,
    current_timeline_revision: int | None = None,
    current_revisions: Mapping[str, str] | None = None,
) -> TemporalMarkupSnapshot:
    """Revalidate run and review heads before the atomic Selector mutation."""

    if not isinstance(plan, TemporalReviewedTrackBatchApplyPlan):
        raise TypeError(
            "apply requires a TemporalReviewedTrackBatchApplyPlan."
        )
    _revalidate_plan(
        TemporalTrackApplyPlan(
            run_id=plan.run_id,
            track=plan.selector_plan.tracks[0],
            expected_revision=plan.selector_plan.expected_revision,
            preview=plan.selector_plan.preview.to_dict(),
            input_snapshot_hash=plan.input_snapshot_hash,
            run_digest=plan.run_digest,
            project_ref=plan.project_ref,
            project_generation=plan.project_generation,
            timeline_id=plan.timeline_id,
            timeline_revision=plan.timeline_revision,
            source_revisions=plan.source_revisions,
        ),
        query_service=query_service,
        current_project_binding=current_project_binding,
        current_timeline_id=current_timeline_id,
        current_timeline_revision=current_timeline_revision,
        current_revisions=current_revisions,
    )
    package = review_store.read_temporal_track_candidates(
        source_id=plan.source_id,
    )
    if package.candidate_set_digest != plan.candidate_set_digest:
        raise TemporalTrackApplyPreflightError(
            "Temporal candidate set changed after preview.",
            issue_code="temporal_tracking_candidate_set_changed_after_preview",
        )
    latest = review_store.latest_temporal_track_review_by_candidate(
        source_id=plan.source_id,
    )
    current_rows = tuple(
        (
            candidate.candidate_id,
            latest[candidate.candidate_id].decision_id,
            latest[candidate.candidate_id].decision_digest,
        )
        for candidate in package.candidates
        if candidate.candidate_id in latest
    )
    if current_rows != plan.review_decisions:
        raise TemporalTrackApplyPreflightError(
            "Temporal review decisions changed after preview.",
            issue_code="temporal_tracking_review_changed_after_preview",
            blocking_candidate_ids=tuple(
                item[0] for item in plan.review_decisions
            ),
        )
    return TemporalTrackBatchApplyService(markup_service).commit(
        plan.selector_plan
    )


def _temporal_track_observation(
    item,
    *,
    expected_refs: Mapping[int, SourceFrameRef],
) -> TemporalTrackObservation:
    sequence = getattr(item, "sequence_number", None)
    source_ref = getattr(item, "source_frame_ref", None)
    if (
        isinstance(sequence, bool)
        or not isinstance(sequence, int)
        or sequence not in expected_refs
        or not isinstance(source_ref, SourceFrameRef)
        or source_ref != expected_refs.get(sequence)
    ):
        raise TemporalTrackApplyPreflightError(
            "Track observation does not belong to the frozen input snapshot.",
            issue_code="temporal_tracking_observation_source_mismatch",
        )
    payload = getattr(item, "payload", None)
    if not isinstance(payload, Mapping):
        raise TemporalTrackApplyPreflightError(
            "Track observation payload is invalid.",
            issue_code="temporal_tracking_observation_schema_invalid",
        )
    units = payload.get("units")
    if (
        str(payload.get("schema_version") or "")
        != TRACK_OBSERVATION_SCHEMA_VERSION
        or str(payload.get("coordinate_space") or "")
        != TRACK_OBSERVATION_COORDINATE_SPACE
        or str(payload.get("clock_domain") or "")
        != TRACK_OBSERVATION_CLOCK_DOMAIN
        or not isinstance(units, Mapping)
        or str(units.get("confidence") or "")
        != TRACK_OBSERVATION_UNITS["confidence"]
    ):
        raise TemporalTrackApplyPreflightError(
            "Track observation output schema is incompatible.",
            issue_code="temporal_tracking_observation_schema_invalid",
        )
    state = str(payload.get("state") or "").strip()
    if state not in {"tracked", "occluded", "lost", "outside"}:
        raise TemporalTrackApplyPreflightError(
            "Track observation state is invalid.",
            issue_code="temporal_tracking_observation_state_invalid",
        )
    raw_bbox = payload.get("bbox")
    if state in {"lost", "outside"} and raw_bbox == []:
        raw_bbox = None
    bbox: tuple[float, float, float, float] | None = None
    if raw_bbox is not None:
        if (
            not isinstance(raw_bbox, (list, tuple))
            or len(raw_bbox) != 4
            or any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                for value in raw_bbox
            )
        ):
            raise TemporalTrackApplyPreflightError(
                "Track observation bbox is not a finite xywh rectangle.",
                issue_code="temporal_tracking_bbox_invalid",
            )
        bbox = tuple(float(value) for value in raw_bbox)
        _validate_bbox_coordinate_contract(payload, bbox)
    elif state in {"tracked", "occluded"}:
        raise TemporalTrackApplyPreflightError(
            "Tracked/occluded observation has no bbox.",
            issue_code="temporal_tracking_bbox_missing",
        )
    confidence = payload.get("confidence")
    if confidence is not None and (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(float(confidence))
        or not 0.0 <= float(confidence) <= 1.0
    ):
        raise TemporalTrackApplyPreflightError(
            "Track observation confidence is invalid.",
            issue_code="temporal_tracking_confidence_invalid",
        )
    keyframe = payload.get("keyframe", False)
    if not isinstance(keyframe, bool):
        raise TemporalTrackApplyPreflightError(
            "Track observation keyframe flag is invalid.",
            issue_code="temporal_tracking_observation_schema_invalid",
        )
    try:
        return TemporalTrackObservation(
            source_frame_ref=source_ref,
            bbox=bbox,
            state=state,
            confidence=confidence,
            keyframe=keyframe,
            source="cv_candidate",
            protected=False,
        )
    except (TypeError, ValueError) as exc:
        raise TemporalTrackApplyPreflightError(
            f"Track observation cannot be promoted ({exc}).",
            issue_code="temporal_tracking_observation_schema_invalid",
        ) from exc


def _validate_bbox_coordinate_contract(
    payload: Mapping[str, object],
    bbox: tuple[float, float, float, float],
) -> None:
    contract = payload.get("bbox_coordinate_contract")
    if not isinstance(contract, Mapping):
        raise TemporalTrackApplyPreflightError(
            "Track bbox coordinate contract is unavailable.",
            issue_code="temporal_tracking_coordinate_contract_invalid",
        )
    if (
        str(contract.get("space") or "") != "source_image_px"
        or str(contract.get("units") or "") != "px"
        or str(contract.get("origin") or "") != "top_left"
    ):
        raise TemporalTrackApplyPreflightError(
            "Track bbox coordinate contract is incompatible.",
            issue_code="temporal_tracking_coordinate_contract_invalid",
        )
    raw_size = contract.get("image_size_px")
    if not isinstance(raw_size, Mapping):
        raise TemporalTrackApplyPreflightError(
            "Track bbox image bounds are unavailable.",
            issue_code="temporal_tracking_coordinate_contract_invalid",
        )
    width = raw_size.get("width")
    height = raw_size.get("height")
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
    ):
        raise TemporalTrackApplyPreflightError(
            "Track bbox image bounds are invalid.",
            issue_code="temporal_tracking_coordinate_contract_invalid",
        )
    x, y, bbox_width, bbox_height = bbox
    if (
        x < 0.0
        or y < 0.0
        or bbox_width <= 0.0
        or bbox_height <= 0.0
        or x + bbox_width > float(width)
        or y + bbox_height > float(height)
    ):
        raise TemporalTrackApplyPreflightError(
            "Track bbox is outside the declared source-image bounds.",
            issue_code="temporal_tracking_bbox_out_of_bounds",
        )


__all__ = [
    "TemporalReviewedTrackBatchApplyPlan",
    "TemporalTrackApplyEligibility",
    "TemporalTrackApplyEligibilityStatus",
    "TemporalTrackApplyPlan",
    "TemporalTrackApplyPreflightError",
    "TemporalTrackingReviewStoreLike",
    "apply_reviewed_temporal_track_batch_plan",
    "apply_temporal_track_plan",
    "build_temporal_track_candidate_set",
    "evaluate_temporal_track_apply_eligibility",
    "prepare_reviewed_temporal_track_batch_apply",
    "prepare_temporal_track_apply",
]
