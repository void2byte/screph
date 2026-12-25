from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...markup_types import (
    UAV_MARKUP_CATALOG,
    require_markup_type_catalog,
    validate_markup_type_ref,
)
from .manifests import utc_now


UAV_CV_REVIEW_DECISION_SCHEMA = "uav-cv-review-decision.v2"
UAV_REVIEW_DECISIONS = {"accepted", "rejected", "needs_rework"}


@dataclass(frozen=True)
class UavReviewDecision:
    decision_id: str
    run_id: str
    artifact_ref: str
    target_ref: str = ""
    decision: str = ""
    run_ref: str = ""
    markup_candidate_id: str = ""
    element_id: str = ""
    region_id: str = ""
    feature_id: str = ""
    type_namespace: str = ""
    type_catalog_id: str = ""
    type_id: str = ""
    edited_geometry: dict[str, Any] | None = None
    notes: str = ""
    reviewer: str = ""
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = UAV_CV_REVIEW_DECISION_SCHEMA
    training_performed_by_screph: bool = False

    def __post_init__(self) -> None:
        decision_id = str(self.decision_id or "").strip()
        run_id = str(self.run_id or "").strip()
        artifact_ref = str(self.artifact_ref or "").strip()
        target_ref = str(self.target_ref or "").strip()
        decision = str(self.decision or "").strip().lower()
        markup_candidate_id = str(self.markup_candidate_id or "").strip()
        element_id = str(self.element_id or "").strip()
        region_id = str(self.region_id or "").strip()
        feature_id = str(self.feature_id or "").strip()
        type_namespace = str(self.type_namespace or "").strip()
        type_catalog_id = str(self.type_catalog_id or "").strip()
        type_id = str(self.type_id or "").strip()
        if not decision_id:
            raise ValueError("UAV review decision_id is required.")
        if not run_id:
            raise ValueError("UAV review run_id is required.")
        if not artifact_ref:
            raise ValueError("UAV review artifact_ref is required.")
        if not any(
            (target_ref, markup_candidate_id, element_id, region_id, feature_id)
        ):
            raise ValueError(
                "UAV review target requires target_ref or a markup id "
                "(markup_candidate_id, element_id, region_id, feature_id)."
            )
        if decision not in UAV_REVIEW_DECISIONS:
            allowed = ", ".join(sorted(UAV_REVIEW_DECISIONS))
            raise ValueError(f"UAV review decision must be one of: {allowed}.")
        if type_id:
            normalized_type = validate_markup_type_ref(
                catalog_id=type_catalog_id or UAV_MARKUP_CATALOG.catalog_id,
                type_id=type_id,
            )
            type_namespace = normalized_type["type_namespace"]
            type_catalog_id = normalized_type["type_catalog_id"]
            type_id = normalized_type["type_id"]
        elif type_catalog_id:
            catalog = require_markup_type_catalog(type_catalog_id)
            type_namespace = type_namespace or catalog.type_namespace
            type_catalog_id = catalog.catalog_id
        object.__setattr__(self, "decision_id", decision_id)
        object.__setattr__(self, "run_id", run_id)
        object.__setattr__(self, "artifact_ref", artifact_ref)
        object.__setattr__(self, "target_ref", target_ref)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "run_ref", str(self.run_ref or "").strip())
        object.__setattr__(self, "markup_candidate_id", markup_candidate_id)
        object.__setattr__(self, "element_id", element_id)
        object.__setattr__(self, "region_id", region_id)
        object.__setattr__(self, "feature_id", feature_id)
        object.__setattr__(self, "type_namespace", type_namespace)
        object.__setattr__(self, "type_catalog_id", type_catalog_id)
        object.__setattr__(self, "type_id", type_id)
        object.__setattr__(self, "notes", str(self.notes or ""))
        object.__setattr__(self, "reviewer", str(self.reviewer or ""))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))
        object.__setattr__(self, "training_performed_by_screph", False)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "UavReviewDecision":
        if not isinstance(payload, dict):
            raise ValueError("UAV review decision payload must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != UAV_CV_REVIEW_DECISION_SCHEMA:
            raise ValueError("UAV review decision has an unsupported schema_version.")
        return cls(
            decision_id=str(payload.get("decision_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
            artifact_ref=str(payload.get("artifact_ref") or ""),
            target_ref=str(payload.get("target_ref") or ""),
            decision=str(payload.get("decision") or ""),
            markup_candidate_id=str(payload.get("markup_candidate_id") or ""),
            element_id=str(payload.get("element_id") or ""),
            region_id=str(payload.get("region_id") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            type_namespace=str(payload.get("type_namespace") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or ""),
            type_id=str(payload.get("type_id") or ""),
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
            "run_id": self.run_id,
            "run_ref": self.run_ref,
            "artifact_ref": self.artifact_ref,
            "target_ref": self.target_ref,
            "decision": self.decision,
            "markup_candidate_id": self.markup_candidate_id,
            "element_id": self.element_id,
            "region_id": self.region_id,
            "feature_id": self.feature_id,
            "type_namespace": self.type_namespace,
            "type_catalog_id": self.type_catalog_id,
            "type_id": self.type_id,
            "edited_geometry": (
                dict(self.edited_geometry)
                if isinstance(self.edited_geometry, dict)
                else None
            ),
            "notes": self.notes,
            "reviewer": self.reviewer,
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
            "training_performed_by_screph": False,
        }
