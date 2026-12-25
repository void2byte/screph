from __future__ import annotations

import json
import logging
from typing import Any, Mapping

from screen_selector.cv.industrial.canonical_evidence import _promotion_preview_canvas
from screen_selector.cv.industrial.domain.runs import IndustrialCvRun
from screen_selector.cv.industrial.evidence_artifacts import (
    _artifact_health_summary_from_statuses,
    _industrial_evidence_artifact_status,
    _industrial_evidence_store_root,
)
from screen_selector.cv.industrial.workflow_status import industrial_workflow_status
from screen_selector.cv.review_targets import (
    build_review_target,
    normalize_review_target_payload,
)

logger = logging.getLogger(__name__)

_INDUSTRIAL_APPLY_PREVIEW_EVIDENCE_HEALTH_BLOCKERS = frozenset(
    {
        "evidence_artifact_health_blocked",
        "evidence_artifact_health_warning",
    }
)


def _current_industrial_run_for_provider(panel: object) -> object:
    run = getattr(panel, "industrial_cv_run", None) or getattr(
        panel, "industrial_run", None
    )
    if run is None:
        return None
    if isinstance(run, IndustrialCvRun):
        return run
    if isinstance(run, Mapping):
        return IndustrialCvRun.from_dict(dict(run))
    return run


def _compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _workflow_summary() -> dict[str, Any]:
    return industrial_workflow_status()


def _program_runtime_summary(panel: object) -> dict[str, Any]:
    try:
        from screen_selector.program_mode_runtime import (
            build_program_mode_runtime_snapshot,
            program_mode_runtime_blocking_reasons,
            program_mode_runtime_primary_blocking_code,
            program_mode_runtime_ready,
        )

        runtime = build_program_mode_runtime_snapshot(
            panel,
            context="IndustrialCvWorkspace",
        )
        reasons = program_mode_runtime_blocking_reasons(runtime)
        return {
            "schema_version": str(runtime.get("schema_version") or ""),
            "program_mode": str(runtime.get("program_mode") or ""),
            "cv_mode": str(runtime.get("cv_mode") or ""),
            "selector_mode": str(runtime.get("selector_mode") or ""),
            "aligned": bool(runtime.get("aligned")),
            "mode_runtime_ready": bool(runtime.get("mode_runtime_ready")),
            "ready": program_mode_runtime_ready(runtime),
            "primary_blocking_code": (
                program_mode_runtime_primary_blocking_code(runtime) or "none"
            ),
            "blocking_reasons": len(reasons),
        }
    except Exception as exc:
        logger.exception("industrial_workspace.program_runtime_snapshot_failed")
        return {
            "schema_version": "program-mode-runtime.v1",
            "program_mode": "",
            "cv_mode": "",
            "selector_mode": "",
            "aligned": False,
            "mode_runtime_ready": False,
            "ready": False,
            "primary_blocking_code": "program_runtime_snapshot_failed",
            "blocking_reasons": 1,
            "error": str(exc),
        }


def _ensure_industrial_core_capability(
    capability: str,
    operation: str,
) -> None:
    workflow = industrial_workflow_status()
    if bool(workflow.get(capability)):
        return
    reason = str(workflow.get("blocked_reason") or "industrial_core_workflow_not_ready")
    raise ValueError(
        f"{operation} is unavailable; capability {capability!r} is blocked "
        f"while {reason}."
    )


def _plan_summary(plan: object) -> dict[str, Any]:
    payload = _to_mapping(plan)
    actions = list(payload.get("actions") or [])
    return {
        "available": bool(payload),
        "plan_id": str(payload.get("plan_id") or ""),
        "cv_mode": str(payload.get("cv_mode") or ""),
        "action_count": len(actions),
    }


def _run_summary(run: object) -> dict[str, Any]:
    payload = _to_mapping(run)
    artifact_refs = _mapping(payload.get("artifact_refs"))
    output_summary = _industrial_output_summary(payload)
    return {
        "available": bool(payload),
        "run_id": str(payload.get("run_id") or ""),
        "plan_id": str(payload.get("plan_id") or ""),
        "run_ref": str(payload.get("run_ref") or payload.get("artifact_ref") or ""),
        "status": str(payload.get("status") or ""),
        "diagnostics": len(list(payload.get("diagnostics") or [])),
        "artifact_ref_count": len(artifact_refs),
        "measurement_count": output_summary["measurements"],
        "decision_count": output_summary["decisions"],
        "decision_failed": output_summary["decision_failed"],
    }


def _evidence_summary(run: object, export: object) -> dict[str, Any]:
    run_payload = _to_mapping(run)
    export_payload = _to_mapping(export)
    artifact_refs = _mapping(run_payload.get("artifact_refs"))
    export_artifacts = [
        item
        for item in list(export_payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    keys = sorted(str(key) for key in artifact_refs)
    return {
        "available": bool(artifact_refs or export_artifacts),
        "artifact_ref_count": len(artifact_refs),
        "artifact_keys": keys,
        "artifact_refs": {str(key): str(artifact_refs[key]) for key in keys},
        "trace_ref": str(artifact_refs.get("trace") or ""),
        "diagnostics_ref": str(artifact_refs.get("diagnostics") or ""),
        "report_ref": str(artifact_refs.get("report") or ""),
        "markup_refs_ref": str(artifact_refs.get("markup_refs") or ""),
        "exported_artifacts": len(export_artifacts),
    }


def _markup_summary(panel: object, run: object) -> dict[str, Any]:
    explicit = _to_mapping(
        getattr(panel, "industrial_cv_markup_refs", None)
        or getattr(panel, "industrial_markup_refs", None)
    )
    run_payload = _to_mapping(run)
    artifact_refs = _mapping(run_payload.get("artifact_refs"))
    markup_refs_ref = str(
        getattr(panel, "industrial_cv_markup_refs_ref", None)
        or getattr(panel, "industrial_markup_refs_ref", None)
        or artifact_refs.get("markup_refs")
        or explicit.get("markup_refs_ref")
        or ""
    ).strip()
    payload = explicit
    if not payload and run_payload:
        from screen_selector.cv.industrial.domain.markup import (
            map_industrial_run_to_markup_refs,
        )

        run_obj = _current_industrial_run_for_provider(_PanelRunProxy(run))
        if run_obj is not None:
            payload = map_industrial_run_to_markup_refs(
                run_obj,
                artifact_refs={
                    str(key): str(value) for key, value in artifact_refs.items()
                },
            ).to_dict()
    summary = _mapping(payload.get("summary"))
    refs = [
        dict(item)
        for item in list(payload.get("refs") or payload.get("links") or [])
        if isinstance(item, Mapping)
    ]
    candidate_refs = [_review_candidate_from_markup_ref(item) for item in refs[:5]]
    by_kind = _mapping(summary.get("by_evidence_kind")) or _count_refs_by_kind(refs)
    candidate_count = int(summary.get("candidate_count") or len(refs) or 0)
    catalog = str(payload.get("type_catalog_id") or "industrial").strip()
    return {
        "available": bool(payload or markup_refs_ref or candidate_count),
        "type_catalog_id": catalog,
        "type_namespace": str(payload.get("type_namespace") or "screph.industrial"),
        "run_id": str(payload.get("run_id") or "").strip(),
        "plan_id": str(payload.get("plan_id") or "").strip(),
        "markup_refs_ref": markup_refs_ref,
        "candidate_count": candidate_count,
        "candidate_refs": candidate_refs,
        "candidate_refs_shown": len(candidate_refs),
        "candidate_contract_missing": sum(
            1 for item in refs if not str(item.get("markup_candidate_id") or "").strip()
        ),
        "by_evidence_kind": {str(key): int(by_kind.get(key) or 0) for key in by_kind},
        "refs_truncated": bool(
            payload.get("refs_truncated") or payload.get("links_truncated")
        ),
    }


def _review_candidate_from_markup_ref(ref: Mapping[str, Any]) -> dict[str, Any]:
    artifact_ref = str(
        ref.get("source_artifact_ref") or ref.get("artifact_ref") or ""
    ).strip()
    return {
        "markup_candidate_id": str(ref.get("markup_candidate_id") or "").strip(),
        "evidence_kind": str(ref.get("evidence_kind") or "").strip(),
        "evidence_id": str(ref.get("evidence_id") or "").strip(),
        "run_id": str(ref.get("run_id") or "").strip(),
        "action_id": str(ref.get("action_id") or "").strip(),
        "frame_id": str(ref.get("frame_id") or "").strip(),
        "type_id": str(ref.get("type_id") or "").strip(),
        "artifact_ref": artifact_ref,
        "element_id": str(ref.get("element_id") or "").strip(),
        "region_id": str(ref.get("region_id") or "").strip(),
        "feature_id": str(ref.get("feature_id") or "").strip(),
        "source_artifact_key": str(ref.get("source_artifact_key") or "").strip(),
        "geometry": dict(ref.get("geometry") or {}),
        "properties": dict(ref.get("properties") or {}),
    }


def _review_candidates_summary(
    markup: Mapping[str, Any],
    review: Mapping[str, Any],
    workflow: Mapping[str, Any],
) -> dict[str, Any]:
    candidates = [
        dict(item)
        for item in list(markup.get("candidate_refs") or [])
        if isinstance(item, Mapping)
    ]
    candidate_count = int(markup.get("candidate_count") or len(candidates) or 0)
    contract_missing = int(markup.get("candidate_contract_missing") or 0)
    workflow_ready = bool(workflow.get("workflow_ready"))
    candidate_decision_ready = bool(workflow.get("candidate_decision_ready"))
    blockers: list[str] = []
    if not markup.get("available"):
        blockers.append("markup_refs_missing")
    if str(markup.get("type_catalog_id") or "").strip() not in {"", "industrial"}:
        blockers.append("catalog_mismatch")
    if candidate_count <= 0:
        blockers.append("candidate_refs_missing")
    if contract_missing:
        blockers.append("candidate_contract_missing")
    if bool(review.get("workflow_bypass")):
        blockers.append("review_workflow_bypass")
    if not candidate_decision_ready:
        blockers.append("candidate_decision_not_ready")
    decision = str(review.get("decision") or "").strip().lower()
    reviewed_candidate_id = str(review.get("markup_candidate_id") or "").strip()
    if decision and bool(review.get("workflow_bypass")):
        state = "restricted"
    elif decision:
        state = "reviewed" if decision == "accepted" else "review_recorded"
    elif blockers:
        state = "blocked"
    elif candidates:
        state = "ready"
    else:
        state = "empty"
    return {
        "available": bool(markup.get("available") or candidate_count or candidates),
        "state": state,
        "candidate_count": candidate_count,
        "candidate_refs_shown": len(candidates),
        "candidates": candidates,
        "run_id": str(markup.get("run_id") or "").strip(),
        "markup_refs_ref": str(markup.get("markup_refs_ref") or "").strip(),
        "first_candidate_id": (
            str(candidates[0].get("markup_candidate_id") or "") if candidates else ""
        ),
        "first_evidence_kind": (
            str(candidates[0].get("evidence_kind") or "") if candidates else ""
        ),
        "first_type_id": str(candidates[0].get("type_id") or "") if candidates else "",
        "reviewed_candidate_id": reviewed_candidate_id,
        "decision": decision,
        "blockers": blockers,
        "workflow_ready": workflow_ready,
        "candidate_decision_ready": candidate_decision_ready,
    }


def _review_preflight_summary(
    markup: Mapping[str, Any],
    review_candidates: Mapping[str, Any],
    run: Mapping[str, Any],
    workflow: Mapping[str, Any],
    selected_candidate_id: str,
    audit_context: Mapping[str, Any],
    *,
    expected_context_revision: str = "",
    context_revision_error: str = "",
) -> dict[str, Any]:
    candidates = [
        dict(item)
        for item in list(review_candidates.get("candidates") or [])
        if isinstance(item, Mapping)
    ]
    candidate = _select_review_candidate(candidates, selected_candidate_id)
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    candidate_run_id = str(candidate.get("run_id") or "").strip()
    markup_run_id = str(markup.get("run_id") or "").strip()
    markup_plan_id = str(markup.get("plan_id") or "").strip()
    run_plan_id = str(run.get("plan_id") or "").strip()
    run_id = str(run.get("run_id") or candidate.get("run_id") or "").strip()
    plan_id = str(run_plan_id or markup_plan_id).strip()
    run_ref = str(run.get("run_ref") or run_id).strip()
    markup_refs_ref = str(markup.get("markup_refs_ref") or "").strip()
    artifact_ref = str(candidate.get("artifact_ref") or markup_refs_ref).strip()
    catalog = str(markup.get("type_catalog_id") or "").strip()
    workflow_ready = bool(workflow.get("workflow_ready"))
    candidate_decision_ready = bool(workflow.get("candidate_decision_ready"))
    target_preview, target_error = _review_target_preview_for_candidate(
        candidate,
        artifact_ref=artifact_ref,
        run_ref=run_ref,
    )
    audit = _normalized_review_audit_context(audit_context)
    blockers: list[str] = []
    if not review_candidates.get("available"):
        blockers.append("review_candidates_missing")
    if selected_candidate_id and not candidate:
        blockers.append("selected_candidate_missing")
    elif not candidate:
        blockers.append("candidate_not_selected")
    if candidate and not candidate_id:
        blockers.append("candidate_id_missing")
    if not markup.get("available"):
        blockers.append("markup_refs_missing")
    if not markup_refs_ref:
        blockers.append("markup_refs_ref_missing")
    if catalog not in {"", "industrial"}:
        blockers.append("catalog_mismatch")
    if "candidate_contract_missing" in list(review_candidates.get("blockers") or []):
        blockers.append("candidate_contract_missing")
    if "review_workflow_bypass" in list(review_candidates.get("blockers") or []):
        blockers.append("review_workflow_bypass")
    if not run_id:
        blockers.append("run_id_missing")
    if candidate_run_id and run_id and candidate_run_id != run_id:
        blockers.append("candidate_run_mismatch")
    if markup_run_id and run_id and markup_run_id != run_id:
        blockers.append("markup_run_mismatch")
    if run_plan_id and markup_plan_id and run_plan_id != markup_plan_id:
        blockers.append("markup_plan_mismatch")
    if not artifact_ref:
        blockers.append("artifact_ref_missing")
    if target_error:
        blockers.append("review_target_invalid")
    if candidate and not bool(audit.get("confirmed")):
        blockers.append("operator_confirmation_missing")
    if candidate and not str(audit.get("actor_id") or "").strip():
        blockers.append("audit_actor_missing")
    if candidate and not str(audit.get("context_revision") or "").strip():
        blockers.append("context_revision_missing")
    if candidate and not str(audit.get("confirmed_at") or "").strip():
        blockers.append("confirmation_timestamp_missing")
    if candidate and context_revision_error:
        blockers.append("context_revision_unavailable")
    audit_revision = str(audit.get("context_revision") or "").strip()
    if (
        candidate
        and audit_revision
        and expected_context_revision
        and audit_revision != expected_context_revision
    ):
        blockers.append("context_revision_mismatch")
    blockers.extend(
        _review_audit_consistency_blockers(
            audit,
            candidate_id=candidate_id,
            run_id=run_id,
            plan_id=plan_id,
            markup_refs_ref=markup_refs_ref,
            artifact_ref=artifact_ref,
        )
    )
    if not candidate_decision_ready:
        blockers.append("candidate_decision_not_ready")
    blockers = _dedupe_text(blockers)
    has_candidate_reference = bool(candidate_id or selected_candidate_id)
    if not has_candidate_reference:
        state = "empty"
    elif blockers:
        state = "blocked"
    else:
        state = "ready"
    return {
        "available": has_candidate_reference,
        "state": state,
        "can_prepare": state == "ready",
        "selected_candidate_id": selected_candidate_id or candidate_id,
        "candidate_id": candidate_id,
        "artifact_ref": artifact_ref,
        "run_id": run_id,
        "candidate_run_id": candidate_run_id,
        "markup_run_id": markup_run_id,
        "plan_id": plan_id,
        "markup_plan_id": markup_plan_id,
        "run_ref": run_ref,
        "type_catalog_id": catalog,
        "review_target": target_preview,
        "review_target_error": target_error,
        "audit": audit,
        "expected_context_revision": expected_context_revision,
        "context_revision_error": context_revision_error,
        "workflow_ready": workflow_ready,
        "candidate_decision_ready": candidate_decision_ready,
        "blockers": blockers,
    }


def _review_audit_consistency_blockers(
    audit: Mapping[str, Any],
    *,
    candidate_id: str,
    run_id: str,
    plan_id: str,
    markup_refs_ref: str,
    artifact_ref: str,
) -> list[str]:
    blockers: list[str] = []
    audit_candidate_id = str(audit.get("candidate_id") or "").strip()
    audit_run_id = str(audit.get("run_id") or "").strip()
    audit_plan_id = str(audit.get("plan_id") or "").strip()
    audit_markup_refs_ref = str(audit.get("markup_refs_ref") or "").strip()
    audit_artifact_ref = str(audit.get("artifact_ref") or "").strip()
    audit_decision = str(audit.get("decision") or "").strip().lower()
    if not audit_candidate_id:
        blockers.append("audit_candidate_missing")
    elif candidate_id and audit_candidate_id != candidate_id:
        blockers.append("audit_candidate_mismatch")
    if run_id:
        if not audit_run_id:
            blockers.append("audit_run_missing")
        elif audit_run_id != run_id:
            blockers.append("audit_run_mismatch")
    if plan_id:
        if not audit_plan_id:
            blockers.append("audit_plan_missing")
        elif audit_plan_id != plan_id:
            blockers.append("audit_plan_mismatch")
    if markup_refs_ref:
        if not audit_markup_refs_ref:
            blockers.append("audit_markup_refs_missing")
        elif audit_markup_refs_ref != markup_refs_ref:
            blockers.append("audit_markup_refs_mismatch")
    if artifact_ref:
        if not audit_artifact_ref:
            blockers.append("audit_artifact_missing")
        elif audit_artifact_ref != artifact_ref:
            blockers.append("audit_artifact_mismatch")
    if audit_decision not in {"accepted", "rejected"}:
        blockers.append("audit_decision_missing")
    return blockers


def _review_audit_context(panel: object) -> dict[str, Any]:
    raw = getattr(panel, "industrial_cv_review_audit_context", None)
    if raw is None:
        raw = getattr(panel, "industrial_review_audit_context", None)
    return _normalized_review_audit_context(_mapping(raw))


def _normalized_review_audit_context(
    audit_context: Mapping[str, Any],
) -> dict[str, Any]:
    caller = str(audit_context.get("caller") or "").strip()
    actor_id = str(
        audit_context.get("operator_id")
        or audit_context.get("actor_id")
        or audit_context.get("user_id")
        or caller
        or ""
    ).strip()
    confirmed_at = str(
        audit_context.get("confirmed_at") or audit_context.get("timestamp") or ""
    ).strip()
    context_revision = str(
        audit_context.get("context_revision")
        or audit_context.get("run_revision")
        or audit_context.get("revision")
        or ""
    ).strip()
    confirmation_id = str(
        audit_context.get("confirmation_id")
        or audit_context.get("confirmation_ref")
        or ""
    ).strip()
    return {
        "confirmed": audit_context.get("confirmed") is True,
        "actor_id": actor_id,
        "caller": caller,
        "confirmed_at": confirmed_at,
        "context_revision": context_revision,
        "confirmation_id": confirmation_id,
        "decision": str(audit_context.get("decision") or "").strip().lower(),
        "candidate_id": str(
            audit_context.get("candidate_id")
            or audit_context.get("markup_candidate_id")
            or ""
        ).strip(),
        "run_id": str(audit_context.get("run_id") or "").strip(),
        "run_ref": str(audit_context.get("run_ref") or "").strip(),
        "plan_id": str(audit_context.get("plan_id") or "").strip(),
        "plan_ref": str(audit_context.get("plan_ref") or "").strip(),
        "markup_refs_ref": str(audit_context.get("markup_refs_ref") or "").strip(),
        "artifact_ref": str(audit_context.get("artifact_ref") or "").strip(),
        "source": str(audit_context.get("source") or "").strip(),
    }


def _review_target_preview_for_candidate(
    candidate: Mapping[str, Any],
    *,
    artifact_ref: str,
    run_ref: str,
) -> tuple[dict[str, Any], str]:
    if not candidate:
        return {}, ""
    try:
        return (
            build_review_target(
                element_id=candidate.get("element_id"),
                region_id=candidate.get("region_id"),
                feature_id=candidate.get("feature_id"),
                markup_candidate_id=candidate.get("markup_candidate_id"),
                artifact_ref=artifact_ref,
                run_ref=run_ref,
            ).to_dict(),
            "",
        )
    except ValueError as exc:
        return {}, str(exc)


def _select_review_candidate(
    candidates: list[dict[str, Any]],
    selected_candidate_id: str,
) -> dict[str, Any]:
    selected = str(selected_candidate_id or "").strip()
    if selected:
        for candidate in candidates:
            if str(candidate.get("markup_candidate_id") or "").strip() == selected:
                return dict(candidate)
        return {}
    if candidates:
        return dict(candidates[0])
    return {}


def _candidate_row_index(
    candidates: list[dict[str, Any]],
    selected_candidate_id: str,
) -> int:
    selected = str(selected_candidate_id or "").strip()
    if selected:
        for index, candidate in enumerate(candidates):
            if str(candidate.get("markup_candidate_id") or "").strip() == selected:
                return index
    return 0


def _dedupe_text(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


class _PanelRunProxy:
    def __init__(self, run: object) -> None:
        self.industrial_cv_run = run


def _review_summary(
    review: object,
    *,
    state: str = "",
    audit_result: object = None,
) -> dict[str, Any]:
    payload = _to_mapping(review)
    metadata = _mapping(payload.get("metadata"))
    workflow = _mapping(metadata.get("workflow_status"))
    target = _review_target_summary(payload)
    audit = _to_mapping(audit_result)
    persistence = _mapping(audit.get("persistence"))
    return {
        "available": bool(payload),
        "decision_id": str(payload.get("decision_id") or ""),
        "decision": str(payload.get("decision") or ""),
        "run_id": str(payload.get("run_id") or ""),
        "state": state or ("draft" if payload else ""),
        "artifact_ref": str(payload.get("artifact_ref") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "review_target": target,
        "audit_available": bool(audit),
        "audit_id": str(audit.get("audit_id") or ""),
        "audit_confirmation_id": str(audit.get("confirmation_id") or ""),
        "audit_context_revision": str(audit.get("context_revision") or ""),
        "audit_persistence_status": str(persistence.get("status") or ""),
        "audit_persistence_ref": str(persistence.get("ref") or ""),
        "workflow_bypass": bool(metadata.get("workflow_bypass")),
        "workflow_ready": bool(workflow.get("workflow_ready", True)),
        "workflow_reason": str(workflow.get("blocked_reason") or ""),
    }


def _count_refs_by_kind(refs: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in refs:
        kind = str(item.get("evidence_kind") or "unknown")
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _industrial_output_summary(run_payload: Mapping[str, Any]) -> dict[str, int]:
    measurements = 0
    decisions = 0
    failed = 0
    for output in _mapping(run_payload.get("outputs")).values():
        if not isinstance(output, Mapping):
            continue
        industrial = _mapping(_mapping(output.get("data")).get("industrial"))
        measurement_rows = [
            item
            for item in list(industrial.get("measurements") or [])
            if isinstance(item, Mapping)
        ]
        decision_rows = [
            item
            for item in list(industrial.get("decisions") or [])
            if isinstance(item, Mapping)
        ]
        measurements += len(measurement_rows)
        decisions += len(decision_rows)
        failed += sum(1 for item in decision_rows if item.get("passed") is False)
    return {
        "measurements": measurements,
        "decisions": decisions,
        "decision_failed": failed,
    }


def _review_target_summary(review_payload: Mapping[str, Any]) -> dict[str, Any]:
    if not review_payload:
        return {}
    metadata = _mapping(review_payload.get("metadata"))
    raw_target = metadata.get("review_target")
    if raw_target is not None:
        if not isinstance(raw_target, Mapping):
            raise ValueError(
                "Industrial review metadata.review_target must be an object."
            )
        try:
            return normalize_review_target_payload(
                raw_target,
                context="industrial.review.metadata.review_target",
            )
        except ValueError as exc:
            logger.error("Industrial review target normalization failed: %s", exc)
            return {"error": str(exc)}
    try:
        return build_review_target(
            element_id=review_payload.get("element_id"),
            region_id=review_payload.get("region_id"),
            feature_id=review_payload.get("feature_id"),
            markup_candidate_id=review_payload.get("markup_candidate_id"),
            artifact_ref=review_payload.get("artifact_ref"),
            run_ref=review_payload.get("run_ref"),
            source_ref=metadata.get("source_ref"),
            legacy_target_ref=review_payload.get("run_id"),
        ).to_dict()
    except ValueError as exc:
        logger.error("Industrial review target normalization failed: %s", exc)
        return {"error": str(exc)}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _to_mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _industrial_apply_preview_blocked_reason(preview: Mapping[str, Any]) -> str:
    blockers = [
        str(item)
        for item in list(preview.get("blockers") or [])
        if str(item or "").strip()
    ]
    state = str(preview.get("state") or "").strip()
    parts = [",".join(blockers) or f"state={state or 'unknown'}"]
    error = str(preview.get("error") or "").strip()
    if error:
        parts.append(f"error={error}")
    unsupported_target_kind = str(
        preview.get("unsupported_canonical_target_kind") or ""
    ).strip()
    if unsupported_target_kind:
        parts.append(f"unsupported_canonical_target_kind={unsupported_target_kind}")
    duplicate_locations = [
        str(item)
        for item in list(preview.get("duplicate_locations") or [])
        if str(item or "").strip()
    ]
    if duplicate_locations:
        parts.append("duplicate_locations=" + ",".join(duplicate_locations))
    artifact_reason = str(preview.get("artifact_health_reason") or "").strip()
    if artifact_reason:
        parts.append(f"artifact_health_reason={artifact_reason}")
    issue_counts = _mapping(preview.get("artifact_issue_counts"))
    if issue_counts:
        parts.append(f"artifact_issue_counts={_compact_json(issue_counts)}")
    return "; ".join(parts)


def _ensure_industrial_apply_preview_ready(
    panel: object,
    patch: Mapping[str, Any],
    *,
    preview: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_preview = (
        dict(preview)
        if isinstance(preview, Mapping)
        else _industrial_apply_preview_summary(
            patch,
            panel=panel,
            canvas=_promotion_preview_canvas(panel),
        )
    )
    state = str(resolved_preview.get("state") or "").strip()
    blockers = [
        str(item)
        for item in list(resolved_preview.get("blockers") or [])
        if str(item or "").strip()
    ]
    if state == "ready" and not blockers:
        return resolved_preview
    raise ValueError(
        "Industrial canonical markup apply preview is blocked: "
        + _industrial_apply_preview_blocked_reason(resolved_preview)
    )


def _ensure_industrial_apply_preview_evidence_health(
    panel: object,
    patch: Mapping[str, Any],
) -> None:
    preview = _industrial_apply_preview_summary(
        patch,
        panel=panel,
        canvas=_promotion_preview_canvas(panel),
    )
    blockers = set(str(item) for item in list(preview.get("blockers") or []))
    evidence_blockers = sorted(
        blockers.intersection(_INDUSTRIAL_APPLY_PREVIEW_EVIDENCE_HEALTH_BLOCKERS)
    )
    if evidence_blockers:
        issue_counts = _mapping(preview.get("artifact_issue_counts"))
        issue_counts_text = _compact_json(issue_counts) if issue_counts else "none"
        raise ValueError(
            "Industrial canonical markup apply preview is blocked: "
            + ",".join(evidence_blockers)
            + "; artifact_health_reason="
            + str(preview.get("artifact_health_reason") or "unknown")
            + "; artifact_issue_counts="
            + issue_counts_text
        )


def _ensure_industrial_apply_preview_mode_catalog(
    panel: object,
    patch: Mapping[str, Any],
) -> None:
    preview = _industrial_apply_preview_summary(
        patch,
        canvas=_promotion_preview_canvas(panel),
    )
    blockers = set(str(item) for item in list(preview.get("blockers") or []))
    catalog_blockers = sorted(
        blockers.intersection({"cv_mode_mismatch", "type_catalog_id_mismatch"})
    )
    if catalog_blockers:
        raise ValueError(
            "Industrial canonical markup apply preview is blocked: "
            + ",".join(catalog_blockers)
        )


def _attach_industrial_apply_preview_artifact_health(
    preview: dict[str, Any],
    *,
    panel: object,
    blockers: list[str],
) -> None:
    evidence_refs = [
        dict(item)
        for item in list(preview.get("evidence_refs") or [])
        if isinstance(item, Mapping)
    ]
    root = _industrial_evidence_store_root(panel)
    artifact_statuses = [
        _industrial_evidence_artifact_status(panel, item) for item in evidence_refs
    ]
    artifact_summary = _artifact_health_summary_from_statuses(artifact_statuses)
    artifact_check_state = "checked" if root else "not_checked"
    if not evidence_refs:
        artifact_check_state = "no_evidence_refs"
    if not root:
        artifact_summary["artifact_health"] = "not_checked"
        artifact_summary["artifact_health_reason"] = (
            "evidence_refs_missing" if not evidence_refs else "store_root_missing"
        )
    preview.update(
        {
            "artifact_check_state": artifact_check_state,
            **artifact_summary,
        }
    )
    if not root or not evidence_refs:
        return
    health = str(artifact_summary.get("artifact_health") or "").strip()
    if health in {"blocked", "warning"}:
        blockers.append(f"evidence_artifact_health_{health}")


def _industrial_apply_preview_summary(
    payload: Mapping[str, Any],
    *,
    panel: object | None = None,
    canvas: object | None,
) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        summarize_candidate_to_markup_apply_preview,
    )

    preview = summarize_candidate_to_markup_apply_preview(
        payload,
        canvas=canvas,
        operation_label="Industrial canonical markup apply",
    )
    if not preview.get("available") or preview.get("state") == "invalid":
        return preview
    blockers = [
        str(item)
        for item in list(preview.get("blockers") or [])
        if str(item or "").strip()
    ]
    cv_mode = str(preview.get("cv_mode") or "").strip()
    type_catalog_id = str(preview.get("type_catalog_id") or "").strip()
    if cv_mode and cv_mode != "industrial":
        blockers.append("cv_mode_mismatch")
    if type_catalog_id and type_catalog_id != "industrial":
        blockers.append("type_catalog_id_mismatch")
    if panel is not None:
        _attach_industrial_apply_preview_artifact_health(
            preview,
            panel=panel,
            blockers=blockers,
        )
    blockers = list(dict.fromkeys(blockers))
    preview["blockers"] = blockers
    if blockers and preview.get("state") == "ready":
        preview["state"] = "blocked"
    return preview


def _promotion_summary(
    promotion: object,
    *,
    audit_result: object = None,
    panel: object | None = None,
    canvas: object | None = None,
) -> dict[str, Any]:
    payload = _to_mapping(promotion)
    audit = _to_mapping(payload.get("audit")) or _to_mapping(audit_result)
    audit_status = str(audit.get("status") or "").strip()
    persistence = _mapping(audit.get("persistence"))
    elements = [
        item
        for item in list(payload.get("gui_elements") or [])
        if isinstance(item, Mapping)
    ]
    operations = [
        item
        for item in list(payload.get("operations") or [])
        if isinstance(item, Mapping)
    ]
    target_kind = str(payload.get("target_kind") or "").strip()
    target_ref = str(payload.get("target_ref") or "").strip()
    if not target_kind and elements:
        target_kind = "element"
        target_ref = str(payload.get("element_id") or elements[0].get("id") or "")
    return {
        "available": bool(payload),
        "schema_version": str(payload.get("schema_version") or ""),
        "state": (
            "failed"
            if audit_status == "failed"
            else "applied" if payload.get("applied") else "draft"
        ),
        "element_id": str(payload.get("element_id") or ""),
        "feature_id": str(payload.get("feature_id") or ""),
        "target_kind": target_kind,
        "target_ref": target_ref,
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "decision_id": str(payload.get("decision_id") or ""),
        "elements": len(elements),
        "operations": len(operations),
        "audit_available": bool(audit),
        "audit_status": audit_status,
        "confirmation_id": str(audit.get("confirmation_id") or ""),
        "applied_at": str(audit.get("applied_at") or ""),
        "revert_supported": bool(audit.get("revert_supported")),
        "error": str(audit.get("error") or ""),
        "rollback_success": bool(_mapping(audit.get("rollback")).get("success")),
        "audit_persistence_status": str(persistence.get("status") or ""),
        "audit_persistence_ref": str(persistence.get("ref") or ""),
        "apply_preview": _industrial_apply_preview_summary(
            payload,
            panel=panel,
            canvas=canvas,
        ),
    }


def _collection_summary(collection: object) -> dict[str, Any]:
    payload = _to_mapping(collection)
    metadata = _mapping(payload.get("metadata"))
    workflow = _mapping(metadata.get("workflow_status"))
    samples = [
        dict(item)
        for item in list(payload.get("samples") or [])
        if isinstance(item, Mapping)
    ]
    if not samples and isinstance(payload.get("sample"), Mapping):
        samples.append(dict(payload["sample"]))
    reviewed = sum(
        1
        for item in samples
        if str(item.get("label_trust") or "").strip().lower() == "reviewed"
    )
    usable_for_ml = sum(1 for item in samples if bool(item.get("usable_for_ml")))
    scope = str(metadata.get("collection_scope") or "").strip()
    workflow_bypass = bool(metadata.get("workflow_bypass"))
    workflow_ready = bool(workflow.get("workflow_ready"))
    training_performed = bool(payload.get("training_performed_by_screph")) or any(
        bool(item.get("training_performed_by_screph")) for item in samples
    )
    safety_reasons: list[str] = []
    if payload:
        if not scope:
            safety_reasons.append("collection_scope_missing")
        elif scope != "collection_only":
            safety_reasons.append("collection_scope_invalid")
        if training_performed:
            safety_reasons.append("training_scope_violation")
        if reviewed and workflow_bypass:
            safety_reasons.append("reviewed_workflow_bypass")
        if usable_for_ml and not workflow_ready:
            safety_reasons.append("usable_for_ml_workflow_not_ready")
        if (reviewed or usable_for_ml) and not workflow:
            safety_reasons.append("workflow_status_missing")
    invalid = any(
        reason
        in {
            "collection_scope_missing",
            "collection_scope_invalid",
            "training_scope_violation",
            "workflow_status_missing",
        }
        for reason in safety_reasons
    )
    return {
        "available": bool(payload),
        "state": (
            "invalid"
            if invalid
            else "restricted" if safety_reasons else "collected" if payload else ""
        ),
        "session_id": str(payload.get("session_id") or ""),
        "samples": len(samples),
        "reviewed_samples": reviewed,
        "usable_for_ml_samples": usable_for_ml,
        "collection_scope": scope,
        "training_performed_by_screph": training_performed,
        "workflow_bypass": workflow_bypass,
        "workflow_ready": workflow_ready,
        "workflow_reason": str(workflow.get("blocked_reason") or ""),
        "safety_reasons": safety_reasons,
    }


def _export_summary(export: object) -> dict[str, Any]:
    payload = _to_mapping(export)
    metadata = _mapping(payload.get("metadata"))
    workflow = _mapping(metadata.get("workflow_status"))
    artifacts = [
        item
        for item in list(payload.get("artifacts") or [])
        if isinstance(item, Mapping)
    ]
    review_refs = [
        str(item)
        for item in list(payload.get("review_decision_refs") or [])
        if str(item or "").strip()
    ]
    if str(payload.get("review_decision_ref") or "").strip():
        review_refs.append(str(payload.get("review_decision_ref")))
    return {
        "available": bool(payload),
        "run_id": str(payload.get("run_id") or ""),
        "artifacts": len(artifacts),
        "review_required": bool(payload.get("review_required", True)),
        "review_ref_count": len(review_refs),
        "markup_refs_ref": str(payload.get("markup_refs_ref") or ""),
        "type_catalog_id": str(payload.get("type_catalog_id") or ""),
        "state": "exported" if payload.get("created_at") else "draft",
        "workflow_bypass": bool(metadata.get("workflow_bypass")),
        "workflow_ready": bool(workflow.get("workflow_ready", True)),
        "workflow_reason": str(workflow.get("blocked_reason") or ""),
    }
