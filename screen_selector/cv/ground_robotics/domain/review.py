from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


GROUND_ROBOTICS_REVIEW_DECISION_SCHEMA = "ground-robotics-review-decision.v1"
GROUND_ROBOTICS_REVIEW_DECISIONS = {
    "accepted",
    "rejected",
    "needs_rework",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class GroundRoboticsReviewDecision:
    decision_id: str
    source_id: str
    artifact_ref: str
    decision: str
    markup_candidate_id: str = ""
    element_id: str = ""
    region_id: str = ""
    feature_id: str = ""
    edited_geometry: dict[str, Any] | None = None
    notes: str = ""
    reviewer: str = ""
    created_at: str = field(default_factory=_utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = GROUND_ROBOTICS_REVIEW_DECISION_SCHEMA

    def __post_init__(self) -> None:
        decision_id = str(self.decision_id or "").strip()
        source_id = str(self.source_id or "").strip()
        artifact_ref = str(self.artifact_ref or "").strip()
        decision = str(self.decision or "").strip().lower()
        if not decision_id:
            raise ValueError("Ground robotics review decision_id is required.")
        if not source_id:
            raise ValueError("Ground robotics review source_id is required.")
        if not artifact_ref:
            raise ValueError("Ground robotics review artifact_ref is required.")
        if decision not in GROUND_ROBOTICS_REVIEW_DECISIONS:
            allowed = ", ".join(sorted(GROUND_ROBOTICS_REVIEW_DECISIONS))
            raise ValueError(
                f"Ground robotics review decision must be one of: {allowed}."
            )
        object.__setattr__(self, "decision_id", decision_id)
        object.__setattr__(self, "source_id", source_id)
        object.__setattr__(self, "artifact_ref", artifact_ref)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(
            self,
            "markup_candidate_id",
            str(self.markup_candidate_id or "").strip(),
        )
        object.__setattr__(self, "element_id", str(self.element_id or "").strip())
        object.__setattr__(self, "region_id", str(self.region_id or "").strip())
        object.__setattr__(self, "feature_id", str(self.feature_id or "").strip())
        object.__setattr__(self, "notes", str(self.notes or ""))
        object.__setattr__(self, "reviewer", str(self.reviewer or ""))
        object.__setattr__(self, "created_at", str(self.created_at or ""))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GroundRoboticsReviewDecision":
        if not isinstance(payload, dict):
            raise ValueError("Ground robotics review decision payload must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != GROUND_ROBOTICS_REVIEW_DECISION_SCHEMA:
            raise ValueError(
                "Ground robotics review decision has an unsupported schema_version."
            )
        return cls(
            decision_id=str(payload.get("decision_id") or ""),
            source_id=str(payload.get("source_id") or ""),
            artifact_ref=str(payload.get("artifact_ref") or ""),
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            element_id=str(payload.get("element_id") or ""),
            region_id=str(payload.get("region_id") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            decision=str(payload.get("decision") or ""),
            edited_geometry=(
                dict(payload.get("edited_geometry"))
                if isinstance(payload.get("edited_geometry"), dict)
                else None
            ),
            notes=str(payload.get("notes") or ""),
            reviewer=str(payload.get("reviewer") or ""),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "decision_id": self.decision_id,
            "source_id": self.source_id,
            "artifact_ref": self.artifact_ref,
            "markup_candidate_id": self.markup_candidate_id,
            "element_id": self.element_id,
            "region_id": self.region_id,
            "feature_id": self.feature_id,
            "decision": self.decision,
            "edited_geometry": (
                dict(self.edited_geometry)
                if isinstance(self.edited_geometry, dict)
                else None
            ),
            "notes": self.notes,
            "reviewer": self.reviewer,
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
        }
