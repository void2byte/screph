"""Owner-neutral temporal tracking candidate and review contracts.

The contracts extend the existing Plan 38E candidate/review authority.  They
reference immutable temporal runs and never copy observation payloads or own
canonical Selector markup.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import json
from typing import Any, Mapping


TEMPORAL_TRACKING_CATALOG_ID = "temporal_tracking"
TEMPORAL_TRACK_CANDIDATE_SCHEMA = "cv-temporal-track-candidate.v1"
TEMPORAL_TRACK_CANDIDATE_SET_SCHEMA = "cv-temporal-track-candidate-set.v2"
TEMPORAL_TRACK_REVIEW_DECISION_SCHEMA = (
    "cv-temporal-track-review-decision.v1"
)
TEMPORAL_TRACK_REVIEW_DECISIONS = {
    "accepted",
    "rejected",
    "deferred",
}
_MAX_CANDIDATES = 4096


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _digest_payload(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _require_digest(value: str, *, label: str) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        raise ValueError(f"{label} must be a SHA-256 digest.")
    try:
        int(normalized[7:], 16)
    except ValueError as exc:
        raise ValueError(f"{label} must be a SHA-256 digest.") from exc
    return normalized


@dataclass(frozen=True, slots=True)
class TemporalTrackCandidateRef:
    candidate_id: str
    run_id: str
    track_id: str
    output_kind: str
    first_sequence: int
    last_sequence: int
    observation_count: int
    label: str = ""
    candidate_digest: str = ""
    schema_version: str = TEMPORAL_TRACK_CANDIDATE_SCHEMA

    def __post_init__(self) -> None:
        candidate_id = str(self.candidate_id or "").strip()
        run_id = str(self.run_id or "").strip()
        track_id = str(self.track_id or "").strip()
        output_kind = str(self.output_kind or "").strip()
        if not candidate_id or not run_id or not track_id:
            raise ValueError(
                "Temporal track candidate identity must be complete."
            )
        if any(
            len(value) > 512
            for value in (candidate_id, run_id, track_id, output_kind)
        ):
            raise ValueError(
                "Temporal track candidate identity exceeds its bound."
            )
        if output_kind != "track_observation":
            raise ValueError(
                "Temporal track candidate requires track_observation output."
            )
        if self.first_sequence < 0:
            raise ValueError("Candidate first_sequence must be non-negative.")
        if self.last_sequence < self.first_sequence:
            raise ValueError(
                "Candidate last_sequence must not precede first_sequence."
            )
        if self.observation_count <= 0:
            raise ValueError("Candidate observation_count must be positive.")
        if self.schema_version != TEMPORAL_TRACK_CANDIDATE_SCHEMA:
            raise ValueError(
                "Temporal track candidate has an unsupported schema_version."
            )
        object.__setattr__(self, "candidate_id", candidate_id)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "track_id", track_id)
        object.__setattr__(self, "output_kind", output_kind)
        label = str(self.label or "").strip() or track_id
        if len(label) > 256:
            raise ValueError("Temporal track candidate label exceeds its bound.")
        object.__setattr__(self, "label", label)
        computed = _digest_payload(self._digest_payload())
        supplied = str(self.candidate_digest or "").strip()
        if supplied and _require_digest(
            supplied,
            label="candidate_digest",
        ) != computed:
            raise ValueError("Temporal track candidate digest mismatch.")
        object.__setattr__(self, "candidate_digest", computed)

    def _digest_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "candidate_id": self.candidate_id,
            "run_id": self.run_id,
            "track_id": self.track_id,
            "output_kind": self.output_kind,
            "first_sequence": self.first_sequence,
            "last_sequence": self.last_sequence,
            "observation_count": self.observation_count,
            "label": self.label,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._digest_payload(),
            "candidate_digest": self.candidate_digest,
        }

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
    ) -> "TemporalTrackCandidateRef":
        if not isinstance(payload, Mapping):
            raise ValueError("Temporal track candidate must be an object.")
        return cls(
            candidate_id=str(payload.get("candidate_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            track_id=str(payload.get("track_id") or ""),
            output_kind=str(payload.get("output_kind") or ""),
            first_sequence=int(payload.get("first_sequence", -1)),
            last_sequence=int(payload.get("last_sequence", -1)),
            observation_count=int(payload.get("observation_count", 0)),
            label=str(payload.get("label") or ""),
            candidate_digest=str(payload.get("candidate_digest") or ""),
            schema_version=str(payload.get("schema_version") or ""),
        )


@dataclass(frozen=True, slots=True)
class TemporalTrackCandidateSet:
    source_id: str
    run_id: str
    input_snapshot_hash: str
    candidates: tuple[TemporalTrackCandidateRef, ...]
    project_ref: str = ""
    project_generation: int | None = None
    candidate_set_digest: str = ""
    schema_version: str = TEMPORAL_TRACK_CANDIDATE_SET_SCHEMA

    def __post_init__(self) -> None:
        source_id = str(self.source_id or "").strip()
        run_id = str(self.run_id or "").strip()
        input_hash = str(self.input_snapshot_hash or "").strip()
        if not source_id or not run_id or not input_hash:
            raise ValueError(
                "Temporal candidate set source/run/input identity is required."
            )
        if any(
            len(value) > 1024 for value in (source_id, run_id, input_hash)
        ):
            raise ValueError(
                "Temporal candidate set identity exceeds its bound."
            )
        candidates = tuple(self.candidates or ())
        if not candidates or len(candidates) > _MAX_CANDIDATES:
            raise ValueError(
                "Temporal candidate set must contain a bounded candidate list."
            )
        if any(
            not isinstance(item, TemporalTrackCandidateRef)
            for item in candidates
        ):
            raise TypeError(
                "Temporal candidate set contains an invalid candidate."
            )
        if any(item.run_id != run_id for item in candidates):
            raise ValueError("Temporal candidate run_id must match its set.")
        if len({item.candidate_id for item in candidates}) != len(candidates):
            raise ValueError(
                "Temporal candidate ids must be unique within a set."
            )
        if len({item.track_id for item in candidates}) != len(candidates):
            raise ValueError(
                "Temporal candidate track ids must be unique within a set."
            )
        if self.project_generation is not None and self.project_generation < 0:
            raise ValueError("project_generation must be non-negative.")
        if self.schema_version != TEMPORAL_TRACK_CANDIDATE_SET_SCHEMA:
            raise ValueError(
                "Temporal candidate set has an unsupported schema_version."
            )
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "input_snapshot_hash", input_hash)
        object.__setattr__(self, "candidates", candidates)
        object.__setattr__(self, "project_ref", str(self.project_ref or "").strip())
        computed = _digest_payload(self._digest_payload())
        supplied = str(self.candidate_set_digest or "").strip()
        if supplied and _require_digest(
            supplied,
            label="candidate_set_digest",
        ) != computed:
            raise ValueError("Temporal candidate set digest mismatch.")
        object.__setattr__(self, "candidate_set_digest", computed)

    @property
    def candidate_set_id(self) -> str:
        return f"tracking-candidates:{self.candidate_set_digest}"

    def candidate(self, candidate_id: str) -> TemporalTrackCandidateRef:
        normalized = str(candidate_id or "").strip()
        match = next(
            (
                item
                for item in self.candidates
                if item.candidate_id == normalized
            ),
            None,
        )
        if match is None:
            raise LookupError(
                f"Temporal tracking candidate not found: {normalized!r}."
            )
        return match

    def _digest_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "source_id": self.source_id,
            "run_id": self.run_id,
            "input_snapshot_hash": self.input_snapshot_hash,
            "project_ref": self.project_ref,
            "project_generation": self.project_generation,
            "candidates": [item.to_dict() for item in self.candidates],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._digest_payload(),
            "candidate_set_id": self.candidate_set_id,
            "candidate_set_digest": self.candidate_set_digest,
        }

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
    ) -> "TemporalTrackCandidateSet":
        if not isinstance(payload, Mapping):
            raise ValueError("Temporal candidate set must be an object.")
        result = cls(
            source_id=str(payload.get("source_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            input_snapshot_hash=str(
                payload.get("input_snapshot_hash") or ""
            ),
            project_ref=str(payload.get("project_ref") or ""),
            project_generation=(
                int(payload["project_generation"])
                if payload.get("project_generation") is not None
                else None
            ),
            candidates=tuple(
                TemporalTrackCandidateRef.from_dict(item)
                for item in tuple(payload.get("candidates") or ())
            ),
            candidate_set_digest=str(
                payload.get("candidate_set_digest") or ""
            ),
            schema_version=str(payload.get("schema_version") or ""),
        )
        supplied_id = str(payload.get("candidate_set_id") or "").strip()
        if supplied_id and supplied_id != result.candidate_set_id:
            raise ValueError("Temporal candidate set id mismatch.")
        return result


@dataclass(frozen=True, slots=True)
class TemporalTrackReviewDecision:
    decision_id: str
    source_id: str
    candidate_set_digest: str
    candidate_id: str
    candidate_digest: str
    decision: str
    reviewer: str
    reason_code: str = ""
    notes: str = ""
    created_at: str = field(default_factory=_utc_now)
    decision_digest: str = ""
    schema_version: str = TEMPORAL_TRACK_REVIEW_DECISION_SCHEMA

    def __post_init__(self) -> None:
        decision_id = str(self.decision_id or "").strip()
        source_id = str(self.source_id or "").strip()
        candidate_id = str(self.candidate_id or "").strip()
        reviewer = str(self.reviewer or "").strip()
        decision = str(self.decision or "").strip().lower()
        if not decision_id or not source_id or not candidate_id or not reviewer:
            raise ValueError(
                "Temporal review identity and reviewer are required."
            )
        if any(
            len(value) > 512
            for value in (decision_id, source_id, candidate_id)
        ) or len(reviewer) > 256:
            raise ValueError("Temporal review identity exceeds its bound.")
        if decision not in TEMPORAL_TRACK_REVIEW_DECISIONS:
            raise ValueError("Temporal review decision is unsupported.")
        reason_code = str(self.reason_code or "").strip()
        notes = str(self.notes or "")
        created_at = str(self.created_at or "").strip()
        if len(reason_code) > 128 or len(notes) > 4096:
            raise ValueError("Temporal review text exceeds its bound.")
        if not created_at or len(created_at) > 128:
            raise ValueError("Temporal review created_at is invalid.")
        if decision in {"rejected", "deferred"} and not reason_code:
            raise ValueError(
                "Rejected/deferred temporal review requires reason_code."
            )
        if self.schema_version != TEMPORAL_TRACK_REVIEW_DECISION_SCHEMA:
            raise ValueError(
                "Temporal review has an unsupported schema_version."
            )
        object.__setattr__(self, "decision_id", decision_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "candidate_id", candidate_id)
        object.__setattr__(self, "reviewer", reviewer)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "reason_code", reason_code)
        object.__setattr__(self, "notes", notes)
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(
            self,
            "candidate_set_digest",
            _require_digest(
                self.candidate_set_digest,
                label="candidate_set_digest",
            ),
        )
        object.__setattr__(
            self,
            "candidate_digest",
            _require_digest(
                self.candidate_digest,
                label="candidate_digest",
            ),
        )
        computed = _digest_payload(self._digest_payload())
        supplied = str(self.decision_digest or "").strip()
        if supplied and _require_digest(
            supplied,
            label="decision_digest",
        ) != computed:
            raise ValueError("Temporal review decision digest mismatch.")
        object.__setattr__(self, "decision_digest", computed)

    def _digest_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "decision_id": self.decision_id,
            "source_id": self.source_id,
            "candidate_set_digest": self.candidate_set_digest,
            "candidate_id": self.candidate_id,
            "candidate_digest": self.candidate_digest,
            "decision": self.decision,
            "reviewer": self.reviewer,
            "reason_code": self.reason_code,
            "notes": self.notes,
            "created_at": self.created_at,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._digest_payload(),
            "decision_digest": self.decision_digest,
        }

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
    ) -> "TemporalTrackReviewDecision":
        if not isinstance(payload, Mapping):
            raise ValueError("Temporal review decision must be an object.")
        return cls(
            decision_id=str(payload.get("decision_id") or ""),
            source_id=str(payload.get("source_id") or ""),
            candidate_set_digest=str(
                payload.get("candidate_set_digest") or ""
            ),
            candidate_id=str(payload.get("candidate_id") or ""),
            candidate_digest=str(payload.get("candidate_digest") or ""),
            decision=str(payload.get("decision") or ""),
            reviewer=str(payload.get("reviewer") or ""),
            reason_code=str(payload.get("reason_code") or ""),
            notes=str(payload.get("notes") or ""),
            created_at=str(payload.get("created_at") or ""),
            decision_digest=str(payload.get("decision_digest") or ""),
            schema_version=str(payload.get("schema_version") or ""),
        )


__all__ = [
    "TEMPORAL_TRACKING_CATALOG_ID",
    "TEMPORAL_TRACK_CANDIDATE_SCHEMA",
    "TEMPORAL_TRACK_CANDIDATE_SET_SCHEMA",
    "TEMPORAL_TRACK_REVIEW_DECISION_SCHEMA",
    "TEMPORAL_TRACK_REVIEW_DECISIONS",
    "TemporalTrackCandidateRef",
    "TemporalTrackCandidateSet",
    "TemporalTrackReviewDecision",
]
