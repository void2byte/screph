from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .review import INDUSTRIAL_REVIEW_DECISIONS


INDUSTRIAL_REVIEW_DECISION_AUDIT_SCHEMA = "industrial-review-decision-audit.v1"


@dataclass(frozen=True)
class IndustrialReviewDecisionAudit:
    audit_id: str
    decision_id: str
    decision: str
    run_id: str
    run_ref: str
    plan_id: str
    artifact_ref: str
    actor: str
    confirmed_at: str
    context_revision: str
    confirmation_id: str
    confirmed: bool = True
    markup_candidate_id: str = ""
    markup_refs_ref: str = ""
    plan_ref: str = ""
    source: str = "industrial_workspace.review_candidate_action"
    workflow_status: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INDUSTRIAL_REVIEW_DECISION_AUDIT_SCHEMA

    def __post_init__(self) -> None:
        audit_id = str(self.audit_id or "").strip()
        decision_id = str(self.decision_id or "").strip()
        decision = str(self.decision or "").strip().lower()
        if not audit_id:
            raise ValueError("Industrial review decision audit_id is required.")
        if not decision_id:
            raise ValueError("Industrial review decision audit decision_id is required.")
        if decision not in INDUSTRIAL_REVIEW_DECISIONS:
            allowed = ", ".join(sorted(INDUSTRIAL_REVIEW_DECISIONS))
            raise ValueError(
                f"Industrial review decision audit decision must be one of: {allowed}."
            )
        if self.confirmed is not True:
            raise ValueError("Industrial review decision audit must be confirmed.")
        for field_name in (
            "run_id",
            "run_ref",
            "plan_id",
            "artifact_ref",
            "actor",
            "confirmed_at",
            "context_revision",
            "confirmation_id",
            "source",
        ):
            if not str(getattr(self, field_name) or "").strip():
                raise ValueError(
                    f"Industrial review decision audit {field_name} is required."
                )
        markup_candidate_id = str(self.markup_candidate_id or "").strip()
        markup_refs_ref = str(self.markup_refs_ref or "").strip()
        if markup_candidate_id and not markup_refs_ref:
            raise ValueError(
                "Industrial review decision audit markup_refs_ref is required "
                "for markup candidate review."
            )
        object.__setattr__(self, "audit_id", audit_id)
        object.__setattr__(self, "decision_id", decision_id)
        object.__setattr__(self, "decision", decision)
        object.__setattr__(self, "run_id", str(self.run_id or "").strip())
        object.__setattr__(self, "run_ref", str(self.run_ref or "").strip())
        object.__setattr__(self, "plan_id", str(self.plan_id or "").strip())
        object.__setattr__(self, "artifact_ref", str(self.artifact_ref or "").strip())
        object.__setattr__(self, "actor", str(self.actor or "").strip())
        object.__setattr__(self, "confirmed_at", str(self.confirmed_at or "").strip())
        object.__setattr__(
            self,
            "context_revision",
            str(self.context_revision or "").strip(),
        )
        object.__setattr__(
            self,
            "confirmation_id",
            str(self.confirmation_id or "").strip(),
        )
        object.__setattr__(self, "confirmed", True)
        object.__setattr__(self, "markup_candidate_id", markup_candidate_id)
        object.__setattr__(self, "markup_refs_ref", markup_refs_ref)
        object.__setattr__(self, "plan_ref", str(self.plan_ref or "").strip())
        object.__setattr__(self, "source", str(self.source or "").strip())
        object.__setattr__(self, "workflow_status", dict(self.workflow_status or {}))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialReviewDecisionAudit":
        if not isinstance(payload, dict):
            raise ValueError("Industrial review decision audit must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != INDUSTRIAL_REVIEW_DECISION_AUDIT_SCHEMA:
            raise ValueError(
                "Industrial review decision audit has an unsupported schema_version."
            )
        decision_id = str(payload.get("decision_id") or "").strip()
        confirmation_id = str(payload.get("confirmation_id") or "").strip()
        audit_id = str(payload.get("audit_id") or "").strip()
        if not audit_id and decision_id and confirmation_id:
            audit_id = f"{decision_id}_{confirmation_id}"
        return cls(
            audit_id=audit_id,
            decision_id=decision_id,
            decision=str(payload.get("decision") or ""),
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            plan_ref=str(payload.get("plan_ref") or ""),
            artifact_ref=str(payload.get("artifact_ref") or ""),
            markup_candidate_id=str(
                payload.get("markup_candidate_id")
                or payload.get("candidate_id")
                or ""
            ),
            markup_refs_ref=str(payload.get("markup_refs_ref") or ""),
            actor=str(
                payload.get("actor")
                or payload.get("actor_id")
                or payload.get("operator_id")
                or payload.get("caller")
                or ""
            ),
            confirmed_at=str(payload.get("confirmed_at") or ""),
            context_revision=str(payload.get("context_revision") or ""),
            confirmation_id=confirmation_id,
            confirmed=payload.get("confirmed") is True,
            source=str(
                payload.get("source")
                or "industrial_workspace.review_candidate_action"
            ),
            workflow_status=dict(payload.get("workflow_status") or {}),
            metadata=dict(payload.get("metadata") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "audit_id": self.audit_id,
            "decision_id": self.decision_id,
            "decision": self.decision,
            "run_id": self.run_id,
            "run_ref": self.run_ref,
            "plan_id": self.plan_id,
            "artifact_ref": self.artifact_ref,
            "actor": self.actor,
            "confirmed_at": self.confirmed_at,
            "context_revision": self.context_revision,
            "confirmation_id": self.confirmation_id,
            "confirmed": True,
            "source": self.source,
            "workflow_status": dict(self.workflow_status or {}),
            "metadata": dict(self.metadata or {}),
        }
        if self.plan_ref:
            payload["plan_ref"] = self.plan_ref
        if self.markup_candidate_id:
            payload["markup_candidate_id"] = self.markup_candidate_id
            payload["candidate_id"] = self.markup_candidate_id
        if self.markup_refs_ref:
            payload["markup_refs_ref"] = self.markup_refs_ref
        return payload
