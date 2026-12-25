from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Mapping

from screen_selector.cv.review_targets import build_review_target


def build_industrial_review_decision_draft(
    *,
    snapshot: Mapping[str, Any],
    run_payload: Mapping[str, Any],
    decision: str,
    selected_candidate_id: str = "",
    workflow_status: Mapping[str, Any],
    created_at: str | None = None,
) -> dict[str, Any]:
    normalized_decision = str(decision or "").strip().lower()
    if normalized_decision not in {"accepted", "rejected"}:
        raise ValueError("Industrial review decision must be accepted or rejected.")

    preflight = _mapping(snapshot.get("review_preflight"))
    if preflight and not bool(preflight.get("can_prepare")):
        blockers = ",".join(
            str(item) for item in list(preflight.get("blockers") or [])
        )
        raise ValueError(
            "Industrial review preflight failed: "
            f"{blockers or 'unknown_blocker'}."
        )

    audit = dict(_mapping(preflight.get("audit")))
    audit_decision = str(audit.get("decision") or "").strip().lower()
    if audit_decision != normalized_decision:
        raise ValueError(
            "Industrial review audit decision mismatch: "
            f"expected {normalized_decision}, found {audit_decision or 'missing'}."
        )

    candidates_summary = _mapping(snapshot.get("review_candidates"))
    candidates = [
        dict(item)
        for item in list(candidates_summary.get("candidates") or [])
        if isinstance(item, Mapping)
    ]
    candidate_id = str(selected_candidate_id or "").strip()
    if candidate_id:
        candidates = [
            item
            for item in candidates
            if str(item.get("markup_candidate_id") or "").strip() == candidate_id
        ]
        if not candidates:
            raise ValueError("Selected Industrial review candidate was not found.")
    if not candidates:
        raise ValueError("Industrial review candidate is required.")

    candidate = candidates[0]
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError(
            "Industrial review candidate markup_candidate_id is required."
        )

    markup = _mapping(snapshot.get("markup_refs"))
    markup_refs_ref = str(markup.get("markup_refs_ref") or "").strip()
    if not markup_refs_ref:
        raise ValueError("Industrial review requires markup_refs_ref.")

    run_id = str(
        run_payload.get("run_id") or candidate.get("run_id") or ""
    ).strip()
    if not run_id:
        raise ValueError(
            "Industrial run is required before preparing review decision."
        )
    run_ref = str(
        run_payload.get("run_ref") or run_payload.get("artifact_ref") or ""
    ).strip()
    artifact_ref = str(candidate.get("artifact_ref") or markup_refs_ref).strip()
    review_target = build_review_target(
        element_id=candidate.get("element_id"),
        region_id=candidate.get("region_id"),
        feature_id=candidate.get("feature_id"),
        markup_candidate_id=candidate_id,
        artifact_ref=artifact_ref,
        run_ref=run_ref,
    ).to_dict()
    stamp = str(created_at or _utc_stamp()).strip()
    return {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": (
            f"review_{_safe_component(run_id)}_{_safe_component(stamp)}"
        ),
        "run_id": run_id,
        "run_ref": run_ref,
        "artifact_ref": artifact_ref,
        "markup_candidate_id": candidate_id,
        "decision": normalized_decision,
        "notes": "",
        "metadata": {
            "review_target": review_target,
            "audit": audit,
            "markup_refs_ref": markup_refs_ref,
            "type_catalog_id": "industrial",
            "workflow_status": dict(workflow_status),
            "workflow_bypass": False,
        },
        "training_performed_by_screph": False,
    }


def _mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _safe_component(value: object) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("_") or "item"


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
