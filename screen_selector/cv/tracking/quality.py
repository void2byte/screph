"""Exact lifecycle and bounded spatial tracking-quality projections."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Mapping, Protocol

from screen_selector.cv.sequences.contracts import (
    SequenceContext,
    SequenceObservationProjection,
    SequencePresentationStatus,
    SequenceSampleProjection,
)

from .candidates import TrackingCandidateProjection
from .workspace_contribution import TRACKING_WORKSPACE_CONTRIBUTION


_LIFECYCLE_EVIDENCE_KIND = "track_inventory.lifecycle_span.v2"
_SPATIAL_OVERLAP_EVIDENCE_KIND = (
    "temporal_index.bounded_bbox_overlap.v1"
)
_LIFECYCLE_ISSUE_CODES = {
    "empty": "track.gap",
    "lost": "track.lost_range",
}
_MAX_ISSUES = 4096
_MAX_PROJECTION_ISSUES = 32
_MAX_EVIDENCE_FRAMES = 200
_MAX_EVIDENCE_OBSERVATIONS = 4096
_SPATIAL_CONTRACT_ISSUE_CODES = frozenset(
    {
        "sequence_output_alignment_mismatch",
        "sequence_output_clock_domain_mismatch",
        "sequence_output_coordinate_space_mismatch",
        "sequence_output_payload_not_mapping",
        "sequence_output_schema_mismatch",
        "sequence_output_schema_unavailable",
        "sequence_output_units_mismatch",
    }
)


class TrackingObservationWindowQueryLike(Protocol):
    def query_context_observation_window(
        self,
        context: SequenceContext,
        run_id: str,
        *,
        start_frame: int,
        end_frame: int,
        output_kind: str = "",
    ) -> tuple[SequenceSampleProjection, ...]: ...


def _issue_id(
    *,
    run_id: str,
    track_id: str,
    output_kind: str,
    code: str,
    first_sequence: int,
    last_sequence: int,
) -> str:
    payload = json.dumps(
        {
            "code": code,
            "first_sequence": first_sequence,
            "last_sequence": last_sequence,
            "output_kind": output_kind,
            "run_id": run_id,
            "track_id": track_id,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"tracking.issue:sha256:{hashlib.sha256(payload).hexdigest()}"


def _overlap_issue_id(
    *,
    run_id: str,
    track_ids: tuple[str, str],
    output_kind: str,
    first_sequence: int,
    last_sequence: int,
    start_frame: int,
    end_frame: int,
    coordinate_contract: str,
) -> str:
    payload = json.dumps(
        {
            "code": "track.identity_overlap",
            "coordinate_contract": coordinate_contract,
            "end_frame": end_frame,
            "first_sequence": first_sequence,
            "last_sequence": last_sequence,
            "output_kind": output_kind,
            "run_id": run_id,
            "start_frame": start_frame,
            "track_ids": tuple(sorted(track_ids)),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"tracking.issue:sha256:{hashlib.sha256(payload).hexdigest()}"


@dataclass(frozen=True, slots=True)
class TrackingQualityIssue:
    """One exact issue identity without inferred severity or review state."""

    issue_id: str
    code: str
    severity: str
    track_ids: tuple[str, ...]
    output_kind: str
    first_sequence: int
    last_sequence: int
    start_frame: int
    end_frame: int
    observation_count: int
    evidence_kind: str
    evidence_value: float | None = None
    evidence_unit: str = ""
    coordinate_space: str = ""
    resolution_status: str = "unavailable"

    def __post_init__(self) -> None:
        issue_id = str(self.issue_id or "").strip()
        if (
            not issue_id.startswith("tracking.issue:sha256:")
            or len(issue_id) != len("tracking.issue:sha256:") + 64
        ):
            raise ValueError("issue_id must be content-addressed.")
        try:
            int(issue_id.rsplit(":", 1)[1], 16)
        except ValueError as exc:
            raise ValueError("issue_id must be content-addressed.") from exc
        code = str(self.code or "").strip()
        if code not in TRACKING_WORKSPACE_CONTRIBUTION.quality_issue_codes:
            raise ValueError("quality issue code is not owner-declared.")
        severity = str(self.severity or "").strip().lower()
        if severity not in {"unknown", "info", "warning", "error"}:
            raise ValueError("quality issue severity is unsupported.")
        track_ids = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.track_ids or ())
                if str(item).strip()
            )
        )
        if not track_ids or len(track_ids) > 16:
            raise ValueError("quality issue requires bounded track_ids.")
        output_kind = str(self.output_kind or "").strip()
        if not output_kind:
            raise ValueError("output_kind must not be empty.")
        if self.first_sequence < 0:
            raise ValueError("first_sequence must be non-negative.")
        if self.last_sequence < self.first_sequence:
            raise ValueError("last_sequence must not precede first_sequence.")
        if self.start_frame < 0 or self.end_frame < self.start_frame:
            raise ValueError("quality issue Timeline bounds are invalid.")
        if self.observation_count <= 0:
            raise ValueError("observation_count must be positive.")
        evidence_kind = str(self.evidence_kind or "").strip()
        evidence_value = self.evidence_value
        evidence_unit = str(self.evidence_unit or "").strip()
        coordinate_space = str(self.coordinate_space or "").strip()
        if evidence_kind == _LIFECYCLE_EVIDENCE_KIND:
            if (
                evidence_value is not None
                or evidence_unit
                or coordinate_space
            ):
                raise ValueError(
                    "Lifecycle evidence cannot expose spatial values."
                )
        elif evidence_kind == _SPATIAL_OVERLAP_EVIDENCE_KIND:
            if code != "track.identity_overlap" or len(track_ids) != 2:
                raise ValueError(
                    "Spatial overlap evidence requires exactly two tracks."
                )
            if isinstance(evidence_value, bool) or not isinstance(
                evidence_value,
                (int, float),
            ):
                raise ValueError(
                    "Spatial overlap evidence requires a numeric value."
                )
            evidence_value = float(evidence_value)
            if (
                not math.isfinite(evidence_value)
                or evidence_value <= 0.0
                or evidence_value > 1.0
            ):
                raise ValueError(
                    "Spatial overlap evidence must be within (0, 1]."
                )
            if evidence_unit != "ratio":
                raise ValueError(
                    "Spatial overlap evidence unit must be ratio."
                )
            if not coordinate_space or len(coordinate_space) > 128:
                raise ValueError(
                    "Spatial overlap evidence requires a bounded coordinate "
                    "space."
                )
        else:
            raise ValueError("quality issue evidence_kind is unsupported.")
        resolution_status = str(
            self.resolution_status or ""
        ).strip().lower()
        if resolution_status != "unavailable":
            raise ValueError(
                "Resolution status is unavailable without a review owner."
            )
        object.__setattr__(self, "issue_id", issue_id)
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "severity", severity)
        object.__setattr__(self, "track_ids", track_ids)
        object.__setattr__(self, "output_kind", output_kind)
        object.__setattr__(self, "evidence_kind", evidence_kind)
        object.__setattr__(self, "evidence_value", evidence_value)
        object.__setattr__(self, "evidence_unit", evidence_unit)
        object.__setattr__(self, "coordinate_space", coordinate_space)
        object.__setattr__(self, "resolution_status", resolution_status)


@dataclass(frozen=True, slots=True)
class TrackingQualityProjection:
    """Bounded quality read model; never a review or qualification verdict."""

    run_id: str
    status: SequencePresentationStatus
    issues: tuple[TrackingQualityIssue, ...] = ()
    issue_codes: tuple[str, ...] = ()
    message: str = ""
    review_available: bool = False

    def __post_init__(self) -> None:
        run_id = str(self.run_id or "").strip()
        if not run_id:
            raise ValueError("run_id must not be empty.")
        status = (
            self.status
            if isinstance(self.status, SequencePresentationStatus)
            else SequencePresentationStatus(str(self.status))
        )
        issues = tuple(self.issues or ())
        if len(issues) > _MAX_ISSUES:
            raise ValueError("tracking quality issues exceed their bound.")
        if any(not isinstance(item, TrackingQualityIssue) for item in issues):
            raise TypeError("issues must contain TrackingQualityIssue values.")
        if len({item.issue_id for item in issues}) != len(issues):
            raise ValueError("tracking quality issues contain duplicates.")
        issue_codes = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in tuple(self.issue_codes or ())
                if str(item).strip()
            )
        )
        if len(issue_codes) > _MAX_PROJECTION_ISSUES:
            raise ValueError("projection issue codes exceed their bound.")
        message = str(self.message or "").strip()
        if len(message) > 512:
            raise ValueError("message exceeds its bounded contract.")
        if self.review_available:
            raise ValueError(
                "Quality projection cannot expose review authority."
            )
        if status in {
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
            SequencePresentationStatus.STALE,
        } and issues:
            raise ValueError(
                "Unavailable/failed/stale quality projection cannot expose "
                "issues."
            )
        if status is SequencePresentationStatus.FAILED and not issue_codes:
            raise ValueError("Failed quality projection needs issue_codes.")
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "issues", issues)
        object.__setattr__(self, "issue_codes", issue_codes)
        object.__setattr__(self, "message", message)
        object.__setattr__(self, "review_available", False)


@dataclass(frozen=True, slots=True)
class _BBoxEvidence:
    track_id: str
    output_kind: str
    bbox: tuple[float, float, float, float]
    coordinate_space: str
    unit: str
    contract_identity: str


@dataclass(frozen=True, slots=True)
class _OverlapHit:
    track_ids: tuple[str, str]
    output_kind: str
    sequence_number: int
    timeline_frame_index: int
    coordinate_space: str
    contract_identity: str
    iou: float


def _bounded_evidence_window(
    context: SequenceContext,
) -> tuple[int, int, bool]:
    scope = context.scope
    if scope is None:
        raise LookupError("Sequence context has no active scope.")
    if scope.frame_count <= _MAX_EVIDENCE_FRAMES:
        return scope.start_frame, scope.end_frame, False
    half = _MAX_EVIDENCE_FRAMES // 2
    start = max(scope.start_frame, scope.anchor_frame - half)
    end = min(scope.end_frame, start + _MAX_EVIDENCE_FRAMES - 1)
    start = max(scope.start_frame, end - _MAX_EVIDENCE_FRAMES + 1)
    return start, end, True


def _plain_contract_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): _plain_contract_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [_plain_contract_value(item) for item in value]
    return value


def _bbox_evidence(
    observation: SequenceObservationProjection,
) -> tuple[_BBoxEvidence | None, str]:
    if observation.empty or observation.state.strip().lower() in {
        "empty",
        "lost",
    }:
        return None, ""
    geometry = observation.spatial_geometry
    if not geometry:
        return None, "tracking_quality_spatial_geometry_unavailable"
    if str(geometry.get("kind") or "") != "bbox_xywh":
        return None, "tracking_quality_spatial_schema_unsupported"
    coordinate_space = str(
        geometry.get("coordinate_space") or ""
    ).strip()
    if not coordinate_space:
        return None, "tracking_quality_spatial_coordinate_space_unavailable"
    raw_bbox = geometry.get("bbox")
    if not isinstance(raw_bbox, (tuple, list)) or len(raw_bbox) != 4:
        return None, "tracking_quality_spatial_bbox_invalid"
    try:
        bbox = tuple(float(item) for item in raw_bbox)
    except (TypeError, ValueError, OverflowError):
        return None, "tracking_quality_spatial_bbox_invalid"
    if (
        not all(math.isfinite(item) for item in bbox)
        or bbox[2] <= 0.0
        or bbox[3] <= 0.0
    ):
        return None, "tracking_quality_spatial_bbox_invalid"
    contract = geometry.get("contract")
    if not isinstance(contract, Mapping):
        return None, "tracking_quality_spatial_contract_unavailable"
    contract_space = str(contract.get("space") or "").strip()
    if contract_space != coordinate_space:
        return None, "tracking_quality_spatial_coordinate_space_mismatch"
    unit = str(contract.get("units") or "").strip()
    if not unit:
        return None, "tracking_quality_spatial_units_unavailable"
    if not str(contract.get("origin") or "").strip():
        return None, "tracking_quality_spatial_contract_incomplete"
    try:
        contract_identity = json.dumps(
            _plain_contract_value(contract),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        return None, "tracking_quality_spatial_contract_invalid"
    return (
        _BBoxEvidence(
            track_id=observation.entity_ref,
            output_kind=observation.output_kind,
            bbox=bbox,
            coordinate_space=coordinate_space,
            unit=unit,
            contract_identity=contract_identity,
        ),
        "",
    )


def _bbox_iou(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> float:
    first_right = first[0] + first[2]
    first_bottom = first[1] + first[3]
    second_right = second[0] + second[2]
    second_bottom = second[1] + second[3]
    intersection_width = max(
        0.0,
        min(first_right, second_right) - max(first[0], second[0]),
    )
    intersection_height = max(
        0.0,
        min(first_bottom, second_bottom) - max(first[1], second[1]),
    )
    intersection = intersection_width * intersection_height
    if intersection <= 0.0:
        return 0.0
    union = first[2] * first[3] + second[2] * second[3] - intersection
    if union <= 0.0:
        return 0.0
    return intersection / union


def _overlap_issues_from_samples(
    *,
    run_id: str,
    candidates: TrackingCandidateProjection,
    samples: tuple[SequenceSampleProjection, ...],
) -> tuple[tuple[TrackingQualityIssue, ...], tuple[str, ...]]:
    eligible_keys = {
        (item.candidate_id, item.track.output_kind)
        for item in candidates.rows
        if item.track.output_kind == "track_observation"
    }
    if len(eligible_keys) < 2:
        return (), (
            (
                "tracking_quality_spatial_output_kind_unavailable",
            )
            if len(candidates.rows) >= 2
            else ()
        )
    if any(not isinstance(item, SequenceSampleProjection) for item in samples):
        raise TypeError(
            "Observation query returned an invalid typed sample."
        )
    observation_count = sum(len(item.observations) for item in samples)
    if observation_count > _MAX_EVIDENCE_OBSERVATIONS:
        return (), ("tracking_quality_spatial_observation_limit_reached",)

    hits: list[_OverlapHit] = []
    projection_issues: list[str] = []
    for sample in samples:
        if sample.issue_codes:
            projection_issues.append(
                "tracking_quality_spatial_sample_partial"
            )
            projection_issues.extend(
                code
                for code in sample.issue_codes
                if code in _SPATIAL_CONTRACT_ISSUE_CODES
            )
            continue
        observations_by_key: dict[
            tuple[str, str],
            list[SequenceObservationProjection],
        ] = {}
        for observation in sample.observations:
            if not isinstance(observation, SequenceObservationProjection):
                raise TypeError(
                    "Observation query returned an invalid typed observation."
                )
            if observation.output_kind != "track_observation":
                continue
            if not observation.entity_ref:
                if not observation.empty:
                    projection_issues.append(
                        "tracking_quality_spatial_identity_unavailable"
                    )
                continue
            key = (observation.entity_ref, observation.output_kind)
            if key in eligible_keys:
                observations_by_key.setdefault(key, []).append(observation)
            else:
                projection_issues.append(
                    "tracking_quality_spatial_candidate_identity_mismatch"
                )

        evidence: list[_BBoxEvidence] = []
        for key in sorted(observations_by_key):
            observations = observations_by_key[key]
            if len(observations) != 1:
                projection_issues.append(
                    "tracking_quality_spatial_observation_ambiguous"
                )
                continue
            item, issue_code = _bbox_evidence(observations[0])
            if issue_code:
                projection_issues.append(issue_code)
            if item is not None:
                evidence.append(item)

        for index, first in enumerate(evidence):
            for second in evidence[index + 1 :]:
                if first.coordinate_space != second.coordinate_space:
                    projection_issues.append(
                        "tracking_quality_spatial_coordinate_space_mismatch"
                    )
                    continue
                if first.unit != second.unit:
                    projection_issues.append(
                        "tracking_quality_spatial_units_mismatch"
                    )
                    continue
                if first.contract_identity != second.contract_identity:
                    projection_issues.append(
                        "tracking_quality_spatial_contract_mismatch"
                    )
                    continue
                iou = _bbox_iou(first.bbox, second.bbox)
                if iou <= 0.0:
                    continue
                hits.append(
                    _OverlapHit(
                        track_ids=tuple(
                            sorted((first.track_id, second.track_id))
                        ),
                        output_kind=first.output_kind,
                        sequence_number=sample.sequence_number,
                        timeline_frame_index=(
                            sample.timeline_frame_index
                        ),
                        coordinate_space=first.coordinate_space,
                        contract_identity=first.contract_identity,
                        iou=iou,
                    )
                )

    ordered_hits = sorted(
        hits,
        key=lambda item: (
            item.track_ids,
            item.output_kind,
            item.coordinate_space,
            item.contract_identity,
            item.timeline_frame_index,
            item.sequence_number,
        ),
    )
    issues: list[TrackingQualityIssue] = []
    span: list[_OverlapHit] = []

    def flush_span() -> None:
        if not span:
            return
        first = span[0]
        last = span[-1]
        maximum_iou = max(item.iou for item in span)
        issues.append(
            TrackingQualityIssue(
                issue_id=_overlap_issue_id(
                    run_id=run_id,
                    track_ids=first.track_ids,
                    output_kind=first.output_kind,
                    first_sequence=first.sequence_number,
                    last_sequence=last.sequence_number,
                    start_frame=first.timeline_frame_index,
                    end_frame=last.timeline_frame_index,
                    coordinate_contract=first.contract_identity,
                ),
                code="track.identity_overlap",
                severity="unknown",
                track_ids=first.track_ids,
                output_kind=first.output_kind,
                first_sequence=first.sequence_number,
                last_sequence=last.sequence_number,
                start_frame=first.timeline_frame_index,
                end_frame=last.timeline_frame_index,
                observation_count=len(span),
                evidence_kind=_SPATIAL_OVERLAP_EVIDENCE_KIND,
                evidence_value=maximum_iou,
                evidence_unit="ratio",
                coordinate_space=first.coordinate_space,
            )
        )
        span.clear()

    for hit in ordered_hits:
        if span:
            previous = span[-1]
            same_identity = (
                hit.track_ids == previous.track_ids
                and hit.output_kind == previous.output_kind
                and hit.coordinate_space == previous.coordinate_space
                and hit.contract_identity == previous.contract_identity
            )
            contiguous = (
                hit.timeline_frame_index
                == previous.timeline_frame_index + 1
                and hit.sequence_number == previous.sequence_number + 1
            )
            if not same_identity or not contiguous:
                flush_span()
        span.append(hit)
    flush_span()
    return tuple(issues), tuple(dict.fromkeys(projection_issues))


class TrackQualityProjectionService:
    """Project exact lifecycle and optional bounded bbox-overlap evidence."""

    def __init__(
        self,
        evidence_query: TrackingObservationWindowQueryLike | None = None,
    ) -> None:
        if evidence_query is not None and not callable(
            getattr(
                evidence_query,
                "query_context_observation_window",
                None,
            )
        ):
            raise TypeError(
                "evidence_query must provide "
                "query_context_observation_window()."
            )
        self._evidence_query = evidence_query

    def project(
        self,
        candidates: TrackingCandidateProjection,
        *,
        context: SequenceContext | None = None,
    ) -> TrackingQualityProjection:
        if not isinstance(candidates, TrackingCandidateProjection):
            raise TypeError(
                "candidates must be a TrackingCandidateProjection."
            )
        if candidates.status in {
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
            SequencePresentationStatus.STALE,
        }:
            return TrackingQualityProjection(
                run_id=candidates.run_id,
                status=candidates.status,
                issue_codes=tuple(candidates.issue_codes),
                message=candidates.message,
            )

        issues: list[TrackingQualityIssue] = []
        projection_issues: list[str] = []
        if candidates.status is SequencePresentationStatus.PARTIAL:
            projection_issues.append(
                "tracking_quality_candidate_projection_partial"
            )
        for candidate in candidates.rows:
            track = candidate.track
            spans = tuple(track.state_spans or ())
            if track.lifecycle_truncated:
                projection_issues.append(
                    "tracking_quality_lifecycle_truncated"
                )
            if track.observation_count > 0 and not spans:
                projection_issues.append(
                    "tracking_quality_lifecycle_unavailable"
                )
                continue
            for span in spans:
                code = _LIFECYCLE_ISSUE_CODES.get(span.state)
                if code is None:
                    continue
                issues.append(
                    TrackingQualityIssue(
                        issue_id=_issue_id(
                            run_id=candidates.run_id,
                            track_id=track.track_id,
                            output_kind=track.output_kind,
                            code=code,
                            first_sequence=span.first_sequence,
                            last_sequence=span.last_sequence,
                        ),
                        code=code,
                        severity="unknown",
                        track_ids=(track.track_id,),
                        output_kind=track.output_kind,
                        first_sequence=span.first_sequence,
                        last_sequence=span.last_sequence,
                        start_frame=span.start_frame,
                        end_frame=span.end_frame,
                        observation_count=span.observation_count,
                        evidence_kind=_LIFECYCLE_EVIDENCE_KIND,
                    )
                )
        if issues:
            projection_issues.append(
                "tracking_quality_severity_policy_unavailable"
            )
        if self._evidence_query is not None:
            if not isinstance(context, SequenceContext):
                projection_issues.append(
                    "tracking_quality_spatial_context_unavailable"
                )
            elif len(candidates.rows) >= 2:
                eligible_count = sum(
                    item.track.output_kind == "track_observation"
                    for item in candidates.rows
                )
                if eligible_count < 2:
                    projection_issues.append(
                        "tracking_quality_spatial_output_kind_unavailable"
                    )
                else:
                    try:
                        start_frame, end_frame, clipped = (
                            _bounded_evidence_window(context)
                        )
                        if clipped:
                            projection_issues.append(
                                "tracking_quality_spatial_window_clipped"
                            )
                        samples = (
                            self._evidence_query
                            .query_context_observation_window(
                                context,
                                candidates.run_id,
                                start_frame=start_frame,
                                end_frame=end_frame,
                                output_kind="track_observation",
                            )
                        )
                        overlap_issues, overlap_projection_issues = (
                            _overlap_issues_from_samples(
                                run_id=candidates.run_id,
                                candidates=candidates,
                                samples=tuple(samples),
                            )
                        )
                        issues.extend(overlap_issues)
                        projection_issues.extend(
                            overlap_projection_issues
                        )
                    except LookupError:
                        projection_issues.append(
                            "tracking_quality_spatial_evidence_unavailable"
                        )
                    except Exception:
                        projection_issues.append(
                            "tracking_quality_spatial_evidence_failed"
                        )
        if issues and (
            "tracking_quality_severity_policy_unavailable"
            not in projection_issues
        ):
            projection_issues.append(
                "tracking_quality_severity_policy_unavailable"
            )
        ordered_issues = tuple(
            sorted(
                issues,
                key=lambda item: (
                    item.start_frame,
                    item.end_frame,
                    item.track_ids,
                    item.issue_id,
                ),
            )
        )
        if len(ordered_issues) > _MAX_ISSUES:
            ordered_issues = ordered_issues[:_MAX_ISSUES]
            projection_issues.append(
                "tracking_quality_issue_limit_reached"
            )
        normalized_projection_issues = tuple(
            dict.fromkeys(projection_issues)
        )
        status = (
            SequencePresentationStatus.PARTIAL
            if normalized_projection_issues
            else SequencePresentationStatus.READY
        )
        return TrackingQualityProjection(
            run_id=candidates.run_id,
            status=status,
            issues=ordered_issues,
            issue_codes=normalized_projection_issues,
            message=(
                "Typed lifecycle/overlap evidence is exact within its "
                "reported bounds; severity policy and review state are "
                "unavailable."
                if issues
                else (
                    "Tracking quality evidence is partial; inspect typed "
                    "issue codes."
                    if normalized_projection_issues
                    else ""
                )
            ),
        )


__all__ = [
    "TrackQualityProjectionService",
    "TrackingQualityIssue",
    "TrackingQualityProjection",
]
