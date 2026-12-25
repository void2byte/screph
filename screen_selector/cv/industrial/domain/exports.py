from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .manifests import utc_now


INDUSTRIAL_CV_EXPORT_MANIFEST_SCHEMA = "industrial-cv-export-manifest.v1"


@dataclass(frozen=True)
class IndustrialExportManifest:
    session_id: str
    run_id: str
    run_ref: str
    plan_ref: str
    source_refs: tuple[str, ...] = ()
    artifacts: tuple[dict[str, Any], ...] = ()
    review_required: bool = True
    review_decision_ref: str = ""
    review_decision_refs: tuple[str, ...] = ()
    markup_refs_ref: str = ""
    type_catalog_id: str = ""
    created_at: str = field(default_factory=utc_now)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INDUSTRIAL_CV_EXPORT_MANIFEST_SCHEMA

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialExportManifest":
        if not isinstance(payload, dict):
            raise ValueError("Industrial export manifest must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != INDUSTRIAL_CV_EXPORT_MANIFEST_SCHEMA:
            raise ValueError(
                "Industrial export manifest has an unsupported schema_version."
            )
        return cls(
            session_id=str(payload.get("session_id") or ""),
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
            plan_ref=str(payload.get("plan_ref") or ""),
            source_refs=tuple(str(item) for item in payload.get("source_refs", []) or []),
            artifacts=tuple(
                dict(item)
                for item in payload.get("artifacts", []) or []
                if isinstance(item, dict)
            ),
            review_required=bool(payload.get("review_required", True)),
            review_decision_ref=str(payload.get("review_decision_ref") or ""),
            review_decision_refs=tuple(
                str(item) for item in payload.get("review_decision_refs", []) or []
            ),
            markup_refs_ref=str(payload.get("markup_refs_ref") or ""),
            type_catalog_id=str(payload.get("type_catalog_id") or ""),
            created_at=str(payload.get("created_at") or ""),
            metadata=dict(payload.get("metadata", {}) or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "run_ref": self.run_ref,
            "plan_ref": self.plan_ref,
            "source_refs": list(self.source_refs),
            "artifacts": [dict(item) for item in self.artifacts],
            "review_required": bool(self.review_required),
            "review_decision_ref": self.review_decision_ref,
            "review_decision_refs": list(self.review_decision_refs),
            "markup_refs_ref": self.markup_refs_ref,
            "type_catalog_id": self.type_catalog_id,
            "created_at": self.created_at,
            "metadata": dict(self.metadata or {}),
        }
