from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Mapping


def build_applied_promotion_audit(
    *,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
    audit: Mapping[str, Any],
    target_kind: str,
    target_ref: str,
    operation: str,
    expected_target_revision: str,
    actual_target_revision: str,
    run_id: str,
    markup_refs_ref: str,
    workflow_status: Mapping[str, Any],
) -> dict[str, Any]:
    return _base_promotion_audit(
        status="applied",
        patch=patch,
        review=review,
        audit=audit,
        target_kind=target_kind,
        target_ref=target_ref,
        operation=operation,
        expected_target_revision=expected_target_revision,
        actual_target_revision=actual_target_revision,
        run_id=run_id,
        markup_refs_ref=markup_refs_ref,
        workflow_status=workflow_status,
    )


def build_failed_promotion_audit(
    *,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
    audit: Mapping[str, Any],
    target_kind: str,
    target_ref: str,
    operation: str,
    expected_target_revision: str,
    actual_target_revision: str,
    error: Exception,
    rollback: Mapping[str, Any],
    run_id: str,
    markup_refs_ref: str,
    workflow_status: Mapping[str, Any],
) -> dict[str, Any]:
    payload = _base_promotion_audit(
        status="failed",
        patch=patch,
        review=review,
        audit=audit,
        target_kind=target_kind,
        target_ref=target_ref,
        operation=operation,
        expected_target_revision=expected_target_revision,
        actual_target_revision=actual_target_revision,
        run_id=run_id,
        markup_refs_ref=markup_refs_ref,
        workflow_status=workflow_status,
    )
    payload.update(
        {
            "error_type": type(error).__name__,
            "error": str(error),
            "rollback": dict(rollback),
            "repair_note": (
                "Foundation Industrial canonical markup apply failed after mutation; "
                "verify rollback and repair the project manually if needed."
            ),
        }
    )
    return payload


def promotion_patch_revision(patch: Mapping[str, Any]) -> str:
    payload = json.dumps(
        dict(patch),
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


def _base_promotion_audit(
    *,
    status: str,
    patch: Mapping[str, Any],
    review: Mapping[str, Any],
    audit: Mapping[str, Any],
    target_kind: str,
    target_ref: str,
    operation: str,
    expected_target_revision: str,
    actual_target_revision: str,
    run_id: str,
    markup_refs_ref: str,
    workflow_status: Mapping[str, Any],
) -> dict[str, Any]:
    confirmation_id = str(audit.get("confirmation_id") or "")
    timestamp_key = "applied_at" if status == "applied" else "failed_at"
    repair_note = (
        "Confirmed Industrial canonical markup apply completed. Failed mutations "
        "are rolled back automatically; a later operator revert is not yet exposed."
    )
    return {
        "schema_version": "industrial-markup-promotion-audit.v2",
        "audit_id": f"{status}_{_safe_component(confirmation_id)}",
        "status": status,
        timestamp_key: _utc_stamp(),
        "confirmation_id": confirmation_id,
        "confirmed_at": str(audit.get("confirmed_at") or ""),
        "actor": str(
            audit.get("operator_id") or audit.get("actor") or audit.get("caller") or ""
        ),
        "context_revision": str(audit.get("context_revision") or ""),
        "patch_revision": promotion_patch_revision(patch),
        "target_kind": target_kind,
        "target_ref": target_ref,
        "operation": operation,
        "expected_target_revision": expected_target_revision,
        "actual_target_revision": actual_target_revision,
        "element_id": target_ref if target_kind == "element" else "",
        "feature_id": target_ref if target_kind == "feature" else "",
        "candidate_id": str(
            patch.get("markup_candidate_id") or review.get("markup_candidate_id") or ""
        ),
        "decision_id": str(patch.get("decision_id") or review.get("decision_id") or ""),
        "run_id": str(run_id or review.get("run_id") or ""),
        "run_ref": str(audit.get("run_ref") or ""),
        "plan_id": str(audit.get("plan_id") or ""),
        "markup_refs_ref": str(markup_refs_ref or ""),
        "evidence_ref": str(audit.get("evidence_ref") or ""),
        "source": "industrial_workspace.promotion_apply",
        "revert_supported": False,
        "repair_note": repair_note,
        "workflow_status": dict(workflow_status),
    }


def _safe_component(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "unknown"


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
