from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from screen_selector.cv.region_correction import RegionCorrectionArtifactV1

from .manifests import utc_now


INDUSTRIAL_CV_REVIEW_DECISION_SCHEMA = "industrial-cv-review-decision.v2"
INDUSTRIAL_REVIEW_DECISIONS = {
    "accepted",
    "rejected",
    "needs_rework",
}


@dataclass(frozen=True)
class IndustrialReviewDecision:
    decision_id: str
    run_id: str
    artifact_ref: str
    decision: str
    run_ref: str = ""
    markup_candidate_id: str = ""
    element_id: str = ""
    region_id: str = ""
    feature_id: str = ""
    edited_geometry: dict[str, Any] | None = None
    notes: str = ""
    reviewer: str = ""
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    region_correction: RegionCorrectionArtifactV1 | None = None
    schema_version: str = INDUSTRIAL_CV_REVIEW_DECISION_SCHEMA
    training_performed_by_screph: bool = False

    def __post_init__(self) -> None:
        decision_id = str(self.decision_id or "").strip()
        run_id = str(self.run_id or "").strip()
        artifact_ref = str(self.artifact_ref or "").strip()
        decision = str(self.decision or "").strip().lower()
        markup_candidate_id = str(self.markup_candidate_id or "").strip()
        element_id = str(self.element_id or "").strip()
        region_id = str(self.region_id or "").strip()
        feature_id = str(self.feature_id or "").strip()
        if not decision_id:
            raise ValueError("Industrial review decision_id is required.")
        if not run_id:
            raise ValueError("Industrial review run_id is required.")
        if not artifact_ref:
            raise ValueError("Industrial review artifact_ref is required.")
        if decision not in INDUSTRIAL_REVIEW_DECISIONS:
            allowed = ", ".join(sorted(INDUSTRIAL_REVIEW_DECISIONS))
            raise ValueError(
                f"Industrial review decision must be one of: {allowed}."
            )
        object.__setattr__(self, "decision_id", decision_id)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "artifact_ref", artifact_ref)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "run_ref", str(self.run_ref or "").strip())
        object.__setattr__(self, "markup_candidate_id", markup_candidate_id)
        object.__setattr__(self, "element_id", element_id)
        object.__setattr__(self, "region_id", region_id)
        object.__setattr__(self, "feature_id", feature_id)
        object.__setattr__(self, "notes", str(self.notes or ""))
        object.__setattr__(self, "reviewer", str(self.reviewer or ""))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))
        if self.region_correction is not None and not isinstance(
            self.region_correction,
            RegionCorrectionArtifactV1,
        ):
            raise TypeError(
                "Industrial region_correction must be RegionCorrectionArtifactV1."
            )
        object.__setattr__(self, "training_performed_by_screph", False)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialReviewDecision":
        if not isinstance(payload, dict):
            raise ValueError("Industrial review decision payload must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != INDUSTRIAL_CV_REVIEW_DECISION_SCHEMA:
            raise ValueError(
                "Industrial review decision has an unsupported schema_version."
            )
        return cls(
            decision_id=str(payload.get("decision_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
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
            region_correction=(
                RegionCorrectionArtifactV1.from_dict(payload["region_correction"])
                if isinstance(payload.get("region_correction"), dict)
                else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "decision_id": self.decision_id,
            "run_id": self.run_id,
            "run_ref": self.run_ref,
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
            "region_correction": (
                self.region_correction.to_dict()
                if self.region_correction is not None
                else None
            ),
            "training_performed_by_screph": False,
        }
