from __future__ import annotations

from typing import Any, Mapping

_PERSISTENCE_DIAGNOSTIC_LIMIT = 16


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


def _non_negative_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _artifact_status_key(value: object) -> str:
    text = str(value or "").strip().lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _run_id_from_artifact_refs(refs: list[str]) -> str:
    for ref in refs:
        normalized = str(ref or "").replace("\\", "/").strip("/")
        parts = [part for part in normalized.split("/") if part]
        if len(parts) >= 2 and parts[0] == "runs":
            return parts[1]
    return ""


def _diagnostics_summary(
    run: object,
    *,
    extra_diagnostics: object = (),
) -> dict[str, Any]:
    payload = _to_mapping(run)
    rows = [
        dict(item)
        for item in list(payload.get("diagnostics") or [])
        if isinstance(item, Mapping)
    ]
    rows.extend(
        dict(item)
        for item in list(extra_diagnostics or [])
        if isinstance(item, Mapping)
    )
    normalized_rows: list[dict[str, Any]] = []
    counts = {"error": 0, "warning": 0, "info": 0}
    contract_missing = 0
    for row in rows:
        severity = str(row.get("severity") or "error").strip().lower()
        if severity not in counts:
            severity = "error"
        counts[severity] += 1
        normalized = dict(row)
        normalized["severity"] = severity
        contract_complete = bool(
            _mapping(row.get("required"))
            and _mapping(row.get("found"))
            and str(row.get("safe_action") or "").strip()
        )
        normalized["contract_complete"] = contract_complete
        normalized_rows.append(normalized)
        if not contract_complete:
            contract_missing += 1
    primary = next(
        (
            row
            for severity in ("error", "warning", "info")
            for row in normalized_rows
            if row["severity"] == severity
        ),
        {},
    )
    codes = list(
        dict.fromkeys(
            str(row.get("code") or "industrial_diagnostic") for row in normalized_rows
        )
    )
    return {
        "available": bool(normalized_rows),
        "count": len(normalized_rows),
        "errors": counts["error"],
        "warnings": counts["warning"],
        "info": counts["info"],
        "codes": codes,
        "contract_missing": contract_missing,
        "rows": normalized_rows,
        "primary": (
            {
                "code": str(primary.get("code") or ""),
                "message": str(primary.get("message") or ""),
                "severity": str(primary.get("severity") or ""),
                "plan_id": str(primary.get("plan_id") or ""),
                "run_id": str(primary.get("run_id") or ""),
                "action_id": str(primary.get("action_id") or ""),
                "step_id": str(primary.get("step_id") or ""),
                "step_type": str(primary.get("step_type") or ""),
                "required": dict(_mapping(primary.get("required"))),
                "found": dict(_mapping(primary.get("found"))),
                "safe_action": str(primary.get("safe_action") or ""),
            }
            if primary
            else {}
        ),
    }


def _workspace_diagnostics_summary(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for key in ("diagnostics", "review_preflight_diagnostics"):
        summary = _mapping(snapshot.get(key))
        rows.extend(
            dict(item)
            for item in list(summary.get("rows") or [])
            if isinstance(item, Mapping)
        )
    rows.extend(_candidate_apply_preview_diagnostics(snapshot.get("promotion_patch")))
    rows.extend(_canonical_evidence_diagnostics(snapshot.get("canonical_evidence")))
    plan_dry_run = _mapping(snapshot.get("plan_dry_run"))
    rows.extend(
        {
            **dict(item),
            "diagnostic_source": "plan_dry_run",
        }
        for item in list(plan_dry_run.get("diagnostics") or [])
        if isinstance(item, Mapping)
    )
    return _diagnostics_summary({}, extra_diagnostics=rows)


def _canonical_evidence_diagnostics(summary: object) -> list[dict[str, Any]]:
    evidence = _mapping(summary)
    if not evidence.get("available"):
        return []
    health = str(evidence.get("artifact_health") or "").strip()
    if health not in {"warning", "blocked"}:
        return []
    reason = str(evidence.get("artifact_health_reason") or "unknown").strip()
    issue_counts = dict(_mapping(evidence.get("artifact_issue_counts")))
    severity = "error" if health == "blocked" else "warning"
    return [
        {
            "severity": severity,
            "code": f"canonical_evidence_artifact_health_{health}",
            "message": (
                "Industrial canonical evidence artifacts are " f"{health}: {reason}."
            ),
            "diagnostic_source": "canonical_evidence",
            "run_id": str(evidence.get("run_id") or ""),
            "action_id": str(evidence.get("element_id") or ""),
            "required": {
                "artifact_health": "ok",
                "artifact_issue_total": 0,
                "artifact_refs": "relative to industrial store root",
                "missing_artifacts": 0,
                "invalid_artifact_refs": 0,
                "preview_errors": 0,
                "preview_skipped": 0,
            },
            "found": {
                "state": str(evidence.get("state") or "unknown"),
                "element_id": str(evidence.get("element_id") or ""),
                "selection_source": str(evidence.get("selection_source") or ""),
                "markup_candidate_id": str(evidence.get("markup_candidate_id") or ""),
                "artifact_health": health,
                "artifact_health_reason": reason,
                "artifact_issue_total": _non_negative_int(
                    evidence.get("artifact_issue_total")
                ),
                "artifact_issue_counts": issue_counts,
                "artifact_status_counts": dict(
                    _mapping(evidence.get("artifact_status_counts"))
                ),
                "artifact_missing_count": _non_negative_int(
                    evidence.get("artifact_missing_count")
                ),
                "artifact_invalid_ref_count": _non_negative_int(
                    evidence.get("artifact_invalid_ref_count")
                ),
                "artifact_preview_error_count": _non_negative_int(
                    evidence.get("artifact_preview_error_count")
                ),
                "artifact_preview_skipped_count": _non_negative_int(
                    evidence.get("artifact_preview_skipped_count")
                ),
                "blockers": [
                    str(item)
                    for item in list(evidence.get("blockers") or [])
                    if str(item or "").strip()
                ],
            },
            "safe_action": (
                "Do not use this evidence package for export or production "
                "review. Restore missing/invalid refs, inspect preview errors, "
                "or regenerate the Industrial run."
            ),
        }
    ]


def _candidate_apply_preview_diagnostics(
    summary: object,
) -> list[dict[str, Any]]:
    promotion = _mapping(summary)
    if not promotion.get("available"):
        return []
    preview = _mapping(promotion.get("apply_preview"))
    if not preview.get("available"):
        return []
    state = str(preview.get("state") or "").strip()
    blockers = [
        blocker
        for blocker in (
            _artifact_status_key(item) for item in list(preview.get("blockers") or [])
        )
        if blocker
    ]
    if state == "invalid" and not blockers:
        blockers.append("apply_preview_invalid")
    blockers = list(dict.fromkeys(blockers))
    if not blockers and state not in {"blocked", "invalid"}:
        return []
    if not blockers:
        blockers.append("blocked")
    evidence_refs = [
        dict(item)
        for item in list(preview.get("evidence_refs") or [])
        if isinstance(item, Mapping)
    ]
    artifact_refs = [
        str(item.get("artifact_ref") or "")
        for item in evidence_refs
        if str(item.get("artifact_ref") or "").strip()
    ]
    run_id = _run_id_from_artifact_refs(artifact_refs)
    duplicate_locations = [
        str(item)
        for item in list(preview.get("duplicate_locations") or [])
        if str(item or "").strip()
    ]
    issue_counts = dict(_mapping(preview.get("artifact_issue_counts")))
    status_counts = dict(_mapping(preview.get("artifact_status_counts")))
    rows: list[dict[str, Any]] = []
    for blocker in blockers:
        severity = _candidate_apply_preview_blocker_severity(blocker, preview)
        rows.append(
            {
                "severity": severity,
                "code": f"candidate_apply_preview_{blocker}",
                "message": (
                    "Industrial canonical markup apply preview is blocked: "
                    f"{blocker}."
                ),
                "diagnostic_source": "candidate_apply_preview",
                "run_id": run_id,
                "action_id": str(preview.get("target_ref") or ""),
                "required": {
                    "apply_preview_state": "ready",
                    "cv_mode": "industrial",
                    "type_catalog_id": "industrial",
                    "canonical_target_kind": "element or feature",
                    "target_ref": "new canvas target id",
                    "artifact_health": "ok",
                    "artifact_refs": "present and readable in industrial store",
                },
                "found": {
                    "state": state or "unknown",
                    "blocker": blocker,
                    "blockers": blockers,
                    "target_kind": str(preview.get("target_kind") or ""),
                    "target_ref": str(preview.get("target_ref") or ""),
                    "element_id": str(preview.get("element_id") or ""),
                    "feature_id": str(preview.get("feature_id") or ""),
                    "markup_candidate_id": str(
                        preview.get("markup_candidate_id") or ""
                    ),
                    "decision_id": str(preview.get("decision_id") or ""),
                    "cv_mode": str(preview.get("cv_mode") or ""),
                    "type_namespace": str(preview.get("type_namespace") or ""),
                    "type_catalog_id": str(preview.get("type_catalog_id") or ""),
                    "type_id": str(preview.get("type_id") or ""),
                    "duplicate_locations": duplicate_locations,
                    "evidence_ref_count": _non_negative_int(
                        preview.get("evidence_ref_count")
                    ),
                    "artifact_check_state": str(
                        preview.get("artifact_check_state") or ""
                    ),
                    "artifact_health": str(preview.get("artifact_health") or ""),
                    "artifact_health_reason": str(
                        preview.get("artifact_health_reason") or ""
                    ),
                    "artifact_issue_total": _non_negative_int(
                        preview.get("artifact_issue_total")
                    ),
                    "artifact_issue_counts": issue_counts,
                    "artifact_status_counts": status_counts,
                    "artifact_missing_count": _non_negative_int(
                        preview.get("artifact_missing_count")
                    ),
                    "artifact_invalid_ref_count": _non_negative_int(
                        preview.get("artifact_invalid_ref_count")
                    ),
                    "artifact_preview_error_count": _non_negative_int(
                        preview.get("artifact_preview_error_count")
                    ),
                    "artifact_preview_skipped_count": _non_negative_int(
                        preview.get("artifact_preview_skipped_count")
                    ),
                    "unsupported_canonical_target_kind": str(
                        preview.get("unsupported_canonical_target_kind") or ""
                    ),
                    "error": str(preview.get("error") or ""),
                },
                "safe_action": _candidate_apply_preview_safe_action(blocker),
            }
        )
    return rows


def _candidate_apply_preview_blocker_severity(
    blocker: str,
    preview: Mapping[str, Any],
) -> str:
    if blocker == "evidence_artifact_health_warning":
        return "warning"
    if str(preview.get("state") or "").strip() == "invalid":
        return "error"
    if blocker in {
        "apply_preview_invalid",
        "cv_mode_mismatch",
        "type_catalog_id_mismatch",
        "element_id_duplicate",
        "feature_id_duplicate",
        "evidence_artifact_health_blocked",
        "unsupported_canonical_target_kind",
    }:
        return "error"
    return "warning"


def _candidate_apply_preview_safe_action(blocker: str) -> str:
    if blocker in {"cv_mode_mismatch", "type_catalog_id_mismatch"}:
        return (
            "Do not apply this canonical markup apply draft. Regenerate it in "
            "Industrial mode with the Industrial type catalog."
        )
    if blocker in {"element_id_duplicate", "feature_id_duplicate"}:
        return (
            "Do not apply this canonical markup apply draft. Pick a new canonical markup "
            "target id or resolve the existing canvas target conflict."
        )
    if blocker.startswith("evidence_artifact_health_"):
        return (
            "Do not apply this canonical markup apply draft. Restore missing/invalid "
            "evidence artifacts, inspect preview errors, or regenerate the "
            "Industrial run before applying."
        )
    if blocker == "apply_preview_invalid":
        return (
            "Do not apply this canonical markup apply draft. Fix the payload so "
            "the canonical markup apply preview can be built."
        )
    if blocker == "unsupported_canonical_target_kind":
        return (
            "Do not apply this canonical markup apply draft. Implement the requested "
            "canonical target kind or regenerate the draft for an enabled target."
        )
    return (
        "Do not apply this canonical markup apply draft until the preview "
        "blockers are resolved."
    )


def _review_preflight_diagnostics(
    preflight: Mapping[str, Any],
) -> list[dict[str, Any]]:
    if not preflight.get("available") or bool(preflight.get("can_prepare")):
        return []
    blockers = [
        str(item)
        for item in list(preflight.get("blockers") or [])
        if str(item or "").strip()
    ]
    if not blockers:
        return []
    run_id = str(preflight.get("run_id") or "").strip()
    target = _mapping(preflight.get("review_target"))
    audit = _mapping(preflight.get("audit"))
    selected_candidate_id = str(
        preflight.get("selected_candidate_id") or preflight.get("candidate_id") or ""
    ).strip()
    return [
        {
            "severity": "warning",
            "code": "review_preflight_blocked",
            "message": (
                "Industrial review preflight is blocked: " f"{', '.join(blockers)}."
            ),
            "diagnostic_source": "review_preflight",
            "run_id": run_id,
            "action_id": selected_candidate_id,
            "required": {
                "selected_candidate": (
                    "current Industrial markup candidate with persisted refs"
                ),
                "markup_refs_ref": "present",
                "artifact_ref": "present",
                "run_id": "present",
                "operator_confirmation": "explicit UI confirmation",
                "audit_actor": "operator/caller id",
                "audit_candidate": "matches selected candidate",
                "audit_run": "matches current run",
                "audit_plan": "matches current plan",
                "audit_markup_refs": "matches persisted markup refs",
                "audit_artifact": "matches candidate artifact",
                "audit_decision": "present",
                "context_revision": "present",
                "confirmation_timestamp": "present",
                "candidate_decision_ready": True,
            },
            "found": {
                "selected_candidate_id": selected_candidate_id,
                "candidate_id": str(preflight.get("candidate_id") or ""),
                "artifact_ref": str(preflight.get("artifact_ref") or ""),
                "run_id": run_id,
                "candidate_run_id": str(preflight.get("candidate_run_id") or ""),
                "markup_run_id": str(preflight.get("markup_run_id") or ""),
                "run_ref": str(preflight.get("run_ref") or ""),
                "plan_id": str(preflight.get("plan_id") or ""),
                "markup_plan_id": str(preflight.get("markup_plan_id") or ""),
                "type_catalog_id": str(preflight.get("type_catalog_id") or ""),
                "review_target_kind": str(target.get("target_kind") or ""),
                "review_target_ref": str(target.get("target_ref") or ""),
                "review_target_error": str(preflight.get("review_target_error") or ""),
                "operator_confirmed": bool(audit.get("confirmed")),
                "audit_actor_id": str(audit.get("actor_id") or ""),
                "audit_context_revision": str(audit.get("context_revision") or ""),
                "expected_context_revision": str(
                    preflight.get("expected_context_revision") or ""
                ),
                "context_revision_error": str(
                    preflight.get("context_revision_error") or ""
                ),
                "candidate_decision_ready": bool(
                    preflight.get("candidate_decision_ready")
                ),
                "audit_confirmed_at": str(audit.get("confirmed_at") or ""),
                "audit_confirmation_id": str(audit.get("confirmation_id") or ""),
                "audit_decision": str(audit.get("decision") or ""),
                "audit_candidate_id": str(audit.get("candidate_id") or ""),
                "audit_run_id": str(audit.get("run_id") or ""),
                "audit_plan_id": str(audit.get("plan_id") or ""),
                "audit_markup_refs_ref": str(audit.get("markup_refs_ref") or ""),
                "audit_artifact_ref": str(audit.get("artifact_ref") or ""),
                "audit_source": str(audit.get("source") or ""),
                "workflow_ready": bool(preflight.get("workflow_ready")),
                "blockers": blockers,
            },
            "safe_action": (
                "Do not accept, reject, promote or export this Industrial "
                "candidate. Resolve the blockers and rerun review preflight."
            ),
        }
    ]


def _panel_persistence_diagnostics(panel: object) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in list(
            getattr(panel, "industrial_cv_persistence_diagnostics", ()) or ()
        )
        if isinstance(item, Mapping)
    ]


def _append_industrial_workspace_diagnostic(
    panel: object,
    diagnostic: Mapping[str, Any],
) -> None:
    rows = _panel_persistence_diagnostics(panel)
    rows.append(dict(diagnostic))
    rows = rows[-_PERSISTENCE_DIAGNOSTIC_LIMIT:]
    setattr(panel, "industrial_cv_persistence_diagnostics", rows)


def _load_latest_diagnostic_from_exception(
    panel: object,
    exc: Exception,
) -> dict[str, Any]:
    from screen_selector.cv.industrial.domain.diagnostics import IndustrialDiagnostic

    message = str(exc)
    root = getattr(panel, "industrial_cv_store_root", None) or getattr(
        panel,
        "industrial_store_root",
        None,
    )
    session_id = str(
        getattr(panel, "industrial_cv_session_id", None)
        or getattr(panel, "industrial_session_id", None)
        or ""
    ).strip()
    code = "load_latest_failed"
    required: dict[str, Any] = {
        "store": "readable Industrial run manifest and artifacts",
    }
    found: dict[str, Any] = {
        "error_type": type(exc).__name__,
        "error": message,
        "store_root_configured": bool(root),
        "session_id_configured": bool(session_id),
    }
    safe_action = (
        "Do not review or export restored Industrial state. Configure the "
        "correct store root/session id or repair the persisted artifacts, "
        "then load again."
    )
    if "requires store_root and session_id" in message:
        code = "load_latest_context_missing"
        required = {
            "store_root": "explicit Industrial store root",
            "session_id": "explicit Industrial store session id",
        }
        found.update(
            {
                "store_root": str(root or ""),
                "session_id": session_id,
            }
        )
        safe_action = (
            "Set industrial_cv_store_root and industrial_cv_session_id before "
            "loading the latest Industrial run."
        )
    elif "has no persisted runs" in message:
        code = "load_latest_run_missing"
        required = {"run_manifest": "at least one persisted Industrial run"}
    elif "run_id mismatch" in message:
        code = "load_latest_manifest_mismatch"
        required = {
            "sidecar_manifest": (
                "same run_id and plan_id as the latest Industrial run"
            ),
        }
        safe_action = (
            "Do not use the restored Industrial state. Repair or regenerate the "
            "markup refs, export or collection manifest so it references the "
            "latest run."
        )
    elif "plan_id mismatch" in message:
        code = "load_latest_manifest_mismatch"
        required = {
            "sidecar_manifest": (
                "same run_id and plan_id as the latest Industrial run"
            ),
        }
        safe_action = (
            "Do not use the restored Industrial state. Repair or regenerate the "
            "markup refs package so it references the latest run plan."
        )
    elif "plan artifact mismatch" in message:
        code = "load_latest_manifest_mismatch"
        required = {
            "plan_artifact": "same plan_id as the latest Industrial run",
        }
        safe_action = (
            "Do not use the restored Industrial state. Repair or regenerate the "
            "persisted Industrial plan artifact for the latest run."
        )
    elif (
        "must be a JSON object" in message
        or "missing" in message.lower()
        or "markup refs package" in message
        or "markup ref " in message
        or "unsupported schema_version" in message
        or "cv_mode must be industrial" in message
        or "plan artifact" in message
        or "Industrial CV plan" in message
    ):
        code = "load_latest_artifact_invalid"
        required = {
            "artifact": "valid Industrial latest-run JSON artifacts",
        }
    diagnostic = IndustrialDiagnostic(
        code=code,
        message="Industrial latest run could not be loaded.",
        severity="error",
        required=required,
        found=found,
        safe_action=safe_action,
        details={"load_stage": "load_latest_run"},
    ).to_dict()
    diagnostic["diagnostic_source"] = "load_latest"
    return diagnostic


def _persistence_diagnostic_from_exception(exc: Exception) -> dict[str, Any]:
    from screen_selector.cv.industrial.domain.diagnostics import IndustrialDiagnostic

    try:
        from screen_selector.cv.industrial.store import IndustrialCvPersistenceError
    except Exception:
        IndustrialCvPersistenceError = ()  # type: ignore[assignment]

    if isinstance(exc, IndustrialCvPersistenceError):
        diagnostic = dict(exc.diagnostic.to_dict())
    else:
        diagnostic = IndustrialDiagnostic(
            code="persistence_failed",
            message="Industrial run persistence failed.",
            severity="error",
            required={
                "persistence": "successful artifact and manifest write",
            },
            found={
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            safe_action=(
                "Do not review or export this run. Correct the storage error, "
                "then rerun the Industrial plan."
            ),
            details={"persistence_stage": "unknown"},
        ).to_dict()
    diagnostic["diagnostic_source"] = "persistence"
    return diagnostic


def _is_industrial_persistence_error(exc: Exception) -> bool:
    try:
        from screen_selector.cv.industrial.store import IndustrialCvPersistenceError
    except Exception:
        return False
    return isinstance(exc, IndustrialCvPersistenceError)
