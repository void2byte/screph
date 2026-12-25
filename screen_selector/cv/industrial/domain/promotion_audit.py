from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

INDUSTRIAL_PROMOTION_APPLY_AUDIT_SCHEMA = "industrial-markup-promotion-audit.v2"
INDUSTRIAL_PROMOTION_APPLY_STATUSES = {
    "applied",
    "failed",
}


@dataclass(frozen=True)
class IndustrialPromotionApplyAudit:
    audit_id: str
    status: str
    run_id: str
    target_kind: str
    target_ref: str
    candidate_id: str
    decision_id: str
    patch_revision: str
    context_revision: str
    confirmation_id: str
    operation: str = "create"
    expected_target_revision: str = ""
    actual_target_revision: str = ""
    run_ref: str = ""
    plan_id: str = ""
    markup_refs_ref: str = ""
    evidence_ref: str = ""
    element_id: str = ""
    feature_id: str = ""
    actor: str = ""
    confirmed_at: str = ""
    applied_at: str = ""
    failed_at: str = ""
    rollback: dict[str, Any] = field(default_factory=dict)
    source: str = "industrial_workspace.promotion_apply"
    revert_supported: bool = False
    repair_note: str = ""
    workflow_status: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = INDUSTRIAL_PROMOTION_APPLY_AUDIT_SCHEMA

    def __post_init__(self) -> None:
        audit_id = str(self.audit_id or "").strip()
        status = str(self.status or "").strip().lower()
        target_kind = str(self.target_kind or "").strip()
        target_ref = str(self.target_ref or "").strip()
        operation = str(self.operation or "").strip().lower()
        if not audit_id:
            raise ValueError("Industrial promotion apply audit_id is required.")
        if status not in INDUSTRIAL_PROMOTION_APPLY_STATUSES:
            allowed = ", ".join(sorted(INDUSTRIAL_PROMOTION_APPLY_STATUSES))
            raise ValueError(
                f"Industrial promotion apply audit status must be one of: {allowed}."
            )
        if target_kind not in {"element", "feature"}:
            raise ValueError(
                "Industrial promotion apply audit target_kind must be element or feature."
            )
        if not target_ref:
            raise ValueError("Industrial promotion apply audit target_ref is required.")
        if operation not in {"create", "update"}:
            raise ValueError(
                "Industrial promotion apply audit operation must be create or update."
            )
        expected_target_revision = str(
            self.expected_target_revision or ""
        ).strip()
        actual_target_revision = str(self.actual_target_revision or "").strip()
        if operation == "create" and (
            expected_target_revision or actual_target_revision
        ):
            raise ValueError(
                "Industrial create audit must not carry target revisions."
            )
        if operation == "update" and (
            not expected_target_revision or not actual_target_revision
        ):
            raise ValueError(
                "Industrial update audit requires expected and actual target revisions."
            )
        for field_name in (
            "run_id",
            "run_ref",
            "plan_id",
            "markup_refs_ref",
            "evidence_ref",
            "candidate_id",
            "decision_id",
            "patch_revision",
            "context_revision",
            "confirmation_id",
            "actor",
            "confirmed_at",
        ):
            if not str(getattr(self, field_name) or "").strip():
                raise ValueError(
                    f"Industrial promotion apply audit {field_name} is required."
                )
        if status == "applied" and not str(self.applied_at or "").strip():
            raise ValueError("Industrial promotion apply audit applied_at is required.")
        if status == "failed" and not str(self.failed_at or "").strip():
            raise ValueError("Industrial promotion apply audit failed_at is required.")
        if not str(self.repair_note or "").strip():
            raise ValueError("Industrial promotion apply audit repair_note is required.")
        object.__setattr__(self, "audit_id", audit_id)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "run_id", str(self.run_id or "").strip())
        object.__setattr__(self, "target_kind", target_kind)
        object.__setattr__(self, "target_ref", target_ref)
        object.__setattr__(self, "operation", operation)
        object.__setattr__(
            self, "expected_target_revision", expected_target_revision
        )
        object.__setattr__(self, "actual_target_revision", actual_target_revision)
        element_id = str(self.element_id or "").strip()
        feature_id = str(self.feature_id or "").strip()
        if target_kind == "element":
            if element_id and element_id != target_ref:
                raise ValueError(
                    "Industrial promotion apply audit element_id must match target_ref."
                )
            element_id = target_ref
            feature_id = ""
        else:
            if feature_id and feature_id != target_ref:
                raise ValueError(
                    "Industrial promotion apply audit feature_id must match target_ref."
                )
            feature_id = target_ref
            element_id = ""
        object.__setattr__(self, "element_id", element_id)
        object.__setattr__(self, "feature_id", feature_id)
        object.__setattr__(self, "candidate_id", str(self.candidate_id or "").strip())
        object.__setattr__(self, "decision_id", str(self.decision_id or "").strip())
        object.__setattr__(
            self,
            "patch_revision",
            str(self.patch_revision or "").strip(),
        )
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
        object.__setattr__(self, "run_ref", str(self.run_ref or "").strip())
        object.__setattr__(self, "plan_id", str(self.plan_id or "").strip())
        object.__setattr__(
            self,
            "markup_refs_ref",
            str(self.markup_refs_ref or "").strip(),
        )
        object.__setattr__(self, "evidence_ref", str(self.evidence_ref or "").strip())
        object.__setattr__(self, "actor", str(self.actor or "").strip())
        object.__setattr__(self, "confirmed_at", str(self.confirmed_at or "").strip())
        object.__setattr__(self, "applied_at", str(self.applied_at or "").strip())
        object.__setattr__(self, "failed_at", str(self.failed_at or "").strip())
        object.__setattr__(self, "rollback", dict(self.rollback or {}))
        object.__setattr__(self, "source", str(self.source or "").strip())
        object.__setattr__(self, "revert_supported", False)
        object.__setattr__(self, "repair_note", str(self.repair_note or ""))
        object.__setattr__(self, "workflow_status", dict(self.workflow_status or {}))
        object.__setattr__(self, "metadata", dict(self.metadata or {}))

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "IndustrialPromotionApplyAudit":
        if not isinstance(payload, dict):
            raise ValueError("Industrial promotion apply audit must be an object.")
        schema_version = str(payload.get("schema_version") or "")
        if schema_version != INDUSTRIAL_PROMOTION_APPLY_AUDIT_SCHEMA:
            raise ValueError(
                "Industrial promotion apply audit has an unsupported schema_version."
            )
        status = str(payload.get("status") or "").strip().lower()
        confirmation_id = str(payload.get("confirmation_id") or "").strip()
        audit_id = str(payload.get("audit_id") or "").strip()
        if not audit_id and confirmation_id:
            audit_id = f"{status}_{confirmation_id}"
        return cls(
            audit_id=audit_id,
            status=status,
            run_id=str(payload.get("run_id") or ""),
            run_ref=str(payload.get("run_ref") or ""),
            plan_id=str(payload.get("plan_id") or ""),
            markup_refs_ref=str(payload.get("markup_refs_ref") or ""),
            evidence_ref=str(payload.get("evidence_ref") or ""),
            target_kind=str(payload.get("target_kind") or ""),
            target_ref=str(payload.get("target_ref") or ""),
            element_id=str(payload.get("element_id") or ""),
            feature_id=str(payload.get("feature_id") or ""),
            candidate_id=str(
                payload.get("candidate_id")
                or payload.get("markup_candidate_id")
                or ""
            ),
            decision_id=str(payload.get("decision_id") or ""),
            patch_revision=str(payload.get("patch_revision") or ""),
            context_revision=str(payload.get("context_revision") or ""),
            confirmation_id=confirmation_id,
            operation=str(payload.get("operation") or "create"),
            expected_target_revision=str(
                payload.get("expected_target_revision") or ""
            ),
            actual_target_revision=str(
                payload.get("actual_target_revision") or ""
            ),
            actor=str(payload.get("actor") or payload.get("operator_id") or ""),
            confirmed_at=str(payload.get("confirmed_at") or ""),
            applied_at=str(payload.get("applied_at") or ""),
            failed_at=str(payload.get("failed_at") or ""),
            rollback=(
                dict(payload.get("rollback"))
                if isinstance(payload.get("rollback"), dict)
                else {}
            ),
            source=str(payload.get("source") or "industrial_workspace.promotion_apply"),
            revert_supported=bool(payload.get("revert_supported")),
            repair_note=str(payload.get("repair_note") or ""),
            workflow_status=dict(payload.get("workflow_status") or {}),
            metadata=dict(payload.get("metadata") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "audit_id": self.audit_id,
            "status": self.status,
            "run_id": self.run_id,
            "run_ref": self.run_ref,
            "plan_id": self.plan_id,
            "markup_refs_ref": self.markup_refs_ref,
            "evidence_ref": self.evidence_ref,
            "target_kind": self.target_kind,
            "target_ref": self.target_ref,
            "operation": self.operation,
            "expected_target_revision": self.expected_target_revision,
            "actual_target_revision": self.actual_target_revision,
            "element_id": self.element_id,
            "feature_id": self.feature_id,
            "candidate_id": self.candidate_id,
            "markup_candidate_id": self.candidate_id,
            "decision_id": self.decision_id,
            "patch_revision": self.patch_revision,
            "context_revision": self.context_revision,
            "confirmation_id": self.confirmation_id,
            "actor": self.actor,
            "confirmed_at": self.confirmed_at,
            "source": self.source,
            "revert_supported": False,
            "repair_note": self.repair_note,
            "workflow_status": dict(self.workflow_status or {}),
            "metadata": dict(self.metadata or {}),
        }
        if self.applied_at:
            payload["applied_at"] = self.applied_at
        if self.failed_at:
            payload["failed_at"] = self.failed_at
        if self.rollback:
            payload["rollback"] = dict(self.rollback)
        return payload
