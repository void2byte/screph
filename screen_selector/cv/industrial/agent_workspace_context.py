from __future__ import annotations

from typing import Any, Mapping


def _workspace_context_from_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    value = payload.get("workspace_context")
    return dict(value) if isinstance(value, Mapping) else {}


def _canonical_evidence_from_workspace_context(
    workspace_context: dict[str, Any] | None,
) -> dict[str, Any]:
    context = _as_mapping(workspace_context)
    summary = _as_mapping(context.get("canonical_evidence"))
    if not summary:
        return {"available": False, "state": "missing"}
    statuses = [
        _canonical_artifact_status_context(item)
        for item in list(summary.get("artifact_statuses") or [])[:12]
        if isinstance(item, Mapping)
    ]
    present_count = sum(1 for item in statuses if item.get("status") == "present")
    status_counts = _canonical_artifact_status_counts_context(
        _as_mapping(summary.get("artifact_status_counts"))
    )
    if not status_counts:
        status_counts = _canonical_artifact_status_counts_from_statuses(statuses)
    preview_kind_counts = _canonical_preview_kind_counts_context(
        _as_mapping(summary.get("artifact_preview_kind_counts"))
    )
    if not preview_kind_counts:
        preview_kind_counts = _canonical_preview_kind_counts_from_statuses(statuses)
    invalid_ref_count = _integer(summary.get("artifact_invalid_ref_count"))
    if not invalid_ref_count:
        invalid_ref_count = sum(
            1
            for item in statuses
            if item.get("status") == "invalid_ref"
            or item.get("artifact_ref") == "invalid_ref"
        )
    issue_counts = _canonical_issue_counts_context(
        _as_mapping(summary.get("artifact_issue_counts"))
    )
    if not issue_counts:
        issue_counts = _canonical_issue_counts_from_summary(
            missing=_integer(summary.get("artifact_missing_count")),
            invalid_ref=invalid_ref_count,
            preview_error=_integer(summary.get("artifact_preview_error_count")),
            preview_skipped=_integer(summary.get("artifact_preview_skipped_count")),
        )
    artifact_health = _canonical_artifact_health(summary.get("artifact_health"))
    if not artifact_health:
        artifact_health = _canonical_artifact_health_from_issues(issue_counts)
    artifact_health_reason = _canonical_artifact_health_reason(
        summary.get("artifact_health_reason")
    )
    if not artifact_health_reason:
        artifact_health_reason = _canonical_artifact_health_reason_from_issues(
            issue_counts
        )
    return {
        "available": bool(summary.get("available")),
        "state": _text(summary.get("state") or "unknown"),
        "target_kind": _text(summary.get("target_kind")),
        "target_ref": _text(summary.get("target_ref")),
        "element_id": _text(summary.get("element_id")),
        "feature_id": _text(summary.get("feature_id")),
        "selection_source": _text(summary.get("selection_source")),
        "type_catalog_id": _text(summary.get("type_catalog_id")),
        "type_id": _text(summary.get("type_id")),
        "cv_mode": _text(summary.get("cv_mode")),
        "run_id": _text(summary.get("run_id")),
        "plan_id": _text(summary.get("plan_id")),
        "hash_context_state": _text(summary.get("hash_context_state")),
        "task_card_hash": _canonical_authority_hash(summary.get("task_card_hash")),
        "pipeline_spec_hash": _canonical_authority_hash(
            summary.get("pipeline_spec_hash")
        ),
        "pipeline_spec_hash_schema": (
            "industrial-pipeline-spec-hash.v1"
            if str(summary.get("pipeline_spec_hash_schema") or "").strip()
            == "industrial-pipeline-spec-hash.v1"
            else ""
        ),
        "markup_candidate_id": _text(summary.get("markup_candidate_id")),
        "markup_refs_ref": _canonical_artifact_ref_text(summary.get("markup_refs_ref")),
        "source_artifact_ref": _canonical_artifact_ref_text(
            summary.get("source_artifact_ref")
        ),
        "markup_ref": _canonical_ref_context(_as_mapping(summary.get("markup_ref"))),
        "markup_candidate_ref": _canonical_ref_context(
            _as_mapping(summary.get("markup_candidate_ref"))
        ),
        "evidence_ref_count": _integer(summary.get("evidence_ref_count")),
        "artifact_count": _integer(summary.get("artifact_count")) or len(statuses),
        "artifact_status_counts": status_counts,
        "artifact_present_count": (
            _integer(summary.get("artifact_present_count")) or present_count
        ),
        "artifact_missing_count": _integer(summary.get("artifact_missing_count")),
        "artifact_invalid_ref_count": invalid_ref_count,
        "artifact_preview_error_count": _integer(
            summary.get("artifact_preview_error_count")
        ),
        "artifact_preview_skipped_count": _integer(
            summary.get("artifact_preview_skipped_count")
        ),
        "artifact_metadata_preview_count": _integer(
            summary.get("artifact_metadata_preview_count")
        ),
        "artifact_health": artifact_health,
        "artifact_health_reason": artifact_health_reason,
        "artifact_issue_total": sum(issue_counts.values()),
        "artifact_issue_counts": issue_counts,
        "artifact_preview_kinds": list(preview_kind_counts),
        "artifact_preview_kind_counts": preview_kind_counts,
        "artifact_statuses": statuses,
        "blockers": [
            _text(item)
            for item in list(summary.get("blockers") or [])[:12]
            if _text(item)
        ],
    }


def _apply_preview_from_workspace_context(
    workspace_context: dict[str, Any] | None,
) -> dict[str, Any]:
    context = _as_mapping(workspace_context)
    promotion = _as_mapping(context.get("promotion_patch"))
    summary = _as_mapping(promotion.get("apply_preview")) or _as_mapping(
        context.get("apply_preview")
    )
    if not summary:
        return {"available": False, "state": "missing"}
    blockers = [
        blocker
        for blocker in (
            _canonical_status_key(item)
            for item in list(summary.get("blockers") or [])[:16]
        )
        if blocker
    ]
    duplicate_locations = [
        location
        for location in (
            _apply_preview_location_key(item)
            for item in list(summary.get("duplicate_locations") or [])[:12]
        )
        if location
    ]
    issue_counts = _canonical_issue_counts_context(
        _as_mapping(summary.get("artifact_issue_counts"))
    )
    status_counts = _canonical_artifact_status_counts_context(
        _as_mapping(summary.get("artifact_status_counts"))
    )
    artifact_health = _canonical_artifact_health(summary.get("artifact_health"))
    artifact_health_reason = _canonical_artifact_health_reason(
        summary.get("artifact_health_reason")
    )
    return {
        "available": bool(summary.get("available")),
        "state": _canonical_status_key(summary.get("state")) or "unknown",
        "operation": _apply_preview_operation_text(summary.get("operation")),
        "target_kind": _canonical_status_key(summary.get("target_kind")),
        "target_ref": _apply_preview_identifier_text(summary.get("target_ref")),
        "element_id": _apply_preview_identifier_text(summary.get("element_id")),
        "feature_id": _apply_preview_identifier_text(summary.get("feature_id")),
        "markup_candidate_id": _apply_preview_identifier_text(
            summary.get("markup_candidate_id")
        ),
        "decision_id": _apply_preview_identifier_text(summary.get("decision_id")),
        "cv_mode": _apply_preview_identifier_text(summary.get("cv_mode")),
        "type_namespace": _apply_preview_identifier_text(summary.get("type_namespace")),
        "type_catalog_id": _apply_preview_identifier_text(
            summary.get("type_catalog_id")
        ),
        "type_id": _apply_preview_identifier_text(summary.get("type_id")),
        "create_elements": _integer(summary.get("create_elements")),
        "create_features": _integer(summary.get("create_features")),
        "update_elements": _integer(summary.get("update_elements")),
        "update_features": _integer(summary.get("update_features")),
        "delete_elements": _integer(summary.get("delete_elements")),
        "delete_features": _integer(summary.get("delete_features")),
        "evidence_ref_count": _integer(summary.get("evidence_ref_count")),
        "blockers": list(dict.fromkeys(blockers)),
        "duplicate_locations": list(dict.fromkeys(duplicate_locations)),
        "unsupported_canonical_target_kind": _canonical_status_key(
            summary.get("unsupported_canonical_target_kind")
        ),
        "artifact_check_state": _canonical_status_key(
            summary.get("artifact_check_state")
        ),
        "artifact_health": artifact_health or "unknown",
        "artifact_health_reason": artifact_health_reason or "unknown",
        "artifact_issue_total": sum(issue_counts.values()),
        "artifact_issue_counts": issue_counts,
        "artifact_status_counts": status_counts,
        "error_present": bool(
            _text(summary.get("error")) or summary.get("error_present")
        ),
    }


def _export_readiness_from_workspace_context(
    workspace_context: dict[str, Any] | None,
) -> dict[str, Any]:
    context = _as_mapping(workspace_context)
    summary = _as_mapping(context.get("export_readiness"))
    if not summary:
        return {"available": False, "state": "missing"}
    reasons = [
        reason
        for reason in (
            _canonical_status_key(item)
            for item in list(summary.get("reasons") or [])[:16]
        )
        if reason
    ]
    terminal_types = [
        kind
        for kind in (
            _canonical_preview_kind_key(item)
            for item in list(summary.get("terminal_export_types") or [])[:12]
        )
        if kind
    ]
    evidence_health = (
        _canonical_artifact_health(summary.get("canonical_evidence_health"))
        or "unknown"
    )
    evidence_reason = (
        _canonical_artifact_health_reason(
            summary.get("canonical_evidence_health_reason")
        )
        or "unknown"
    )
    return {
        "available": True,
        "state": _canonical_status_key(summary.get("state")) or "unknown",
        "ready": bool(summary.get("ready")),
        "terminal_export_types": terminal_types,
        "reasons": list(dict.fromkeys(reasons)),
        "canonical_evidence_available": bool(
            summary.get("canonical_evidence_available")
        ),
        "canonical_evidence_health": evidence_health,
        "canonical_evidence_health_reason": evidence_reason,
        "canonical_evidence_issue_total": _integer(
            summary.get("canonical_evidence_issue_total")
        ),
    }


def _canonical_artifact_health(value: object) -> str:
    text = _text(value).lower()
    return text if text in {"ok", "warning", "blocked"} else ""


def _canonical_artifact_health_from_issues(
    issue_counts: Mapping[str, int],
) -> str:
    if _integer(issue_counts.get("missing")) or _integer(
        issue_counts.get("invalid_ref")
    ):
        return "blocked"
    if issue_counts:
        return "warning"
    return "ok"


def _canonical_artifact_health_reason(value: object) -> str:
    text = _text(value).lower()
    return (
        text
        if text
        in {"none", "invalid_ref", "missing", "preview_error", "preview_skipped"}
        else ""
    )


def _canonical_artifact_health_reason_from_issues(
    issue_counts: Mapping[str, int],
) -> str:
    for key in ("invalid_ref", "missing", "preview_error", "preview_skipped"):
        if _integer(issue_counts.get(key)):
            return key
    return "none"


def _canonical_issue_counts_context(
    counts: Mapping[str, Any],
) -> dict[str, int]:
    payload: dict[str, int] = {}
    for key, value in counts.items():
        issue = _canonical_issue_key(key)
        if not issue:
            continue
        count = _integer(value)
        if count <= 0:
            continue
        payload[issue] = count
    return dict(sorted(payload.items()))


def _canonical_issue_counts_from_summary(
    *,
    missing: int,
    invalid_ref: int,
    preview_error: int,
    preview_skipped: int,
) -> dict[str, int]:
    return {
        key: value
        for key, value in {
            "invalid_ref": invalid_ref,
            "missing": missing,
            "preview_error": preview_error,
            "preview_skipped": preview_skipped,
        }.items()
        if value > 0
    }


def _canonical_issue_key(value: object) -> str:
    text = _text(value).lower()
    if text in {"invalid_ref", "missing", "preview_error", "preview_skipped"}:
        return text
    return ""


def _canonical_artifact_status_counts_context(
    counts: Mapping[str, Any],
) -> dict[str, int]:
    payload: dict[str, int] = {}
    for key, value in counts.items():
        status = _canonical_status_key(key)
        if not status:
            continue
        count = _integer(value)
        if count <= 0:
            continue
        payload[status] = count
    return dict(sorted(payload.items()))


def _canonical_artifact_status_counts_from_statuses(
    statuses: list[dict[str, Any]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in statuses:
        status = _canonical_status_key(item.get("status"))
        if not status:
            continue
        counts[status] = counts.get(status, 0) + 1
    return dict(sorted(counts.items()))


def _canonical_status_key(value: object) -> str:
    text = _text(value).lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _canonical_preview_kind_counts_context(
    counts: Mapping[str, Any],
) -> dict[str, int]:
    payload: dict[str, int] = {}
    for key, value in counts.items():
        kind = _canonical_preview_kind_key(key)
        if not kind:
            continue
        count = _integer(value)
        if count <= 0:
            continue
        payload[kind] = count
    return dict(sorted(payload.items()))


def _canonical_preview_kind_counts_from_statuses(
    statuses: list[dict[str, Any]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in statuses:
        kind = _canonical_preview_kind_key(
            _as_mapping(item.get("metadata")).get("preview_kind")
        )
        if not kind:
            continue
        counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items()))


def _canonical_preview_kind_key(value: object) -> str:
    text = _text(value).lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _apply_preview_location_key(value: object) -> str:
    text = _text(value)
    if not text or len(text) > 96:
        return ""
    if any(char in text for char in {":", "/", "\\"}):
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-", "."}) for ch in text):
        return ""
    return text


def _apply_preview_operation_text(value: object) -> str:
    text = _text(value)
    if not text or len(text) > 96:
        return ""
    if any(char in text for char in {":", "/", "\\"}):
        return ""
    return text


def _apply_preview_identifier_text(value: object) -> str:
    text = _text(value)
    if not text or len(text) > 160:
        return ""
    if "/" in text or "\\" in text:
        return ""
    if len(text) >= 2 and text[1] == ":" and text[0].isascii() and text[0].isalpha():
        return ""
    if not all(ch.isascii() and ch.isprintable() for ch in text):
        return ""
    return text


def _canonical_artifact_status_context(
    status: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "kind": _text(status.get("kind") or "artifact"),
        "artifact_ref": _canonical_artifact_ref_text(status.get("artifact_ref")),
        "status": _text(status.get("status") or "unknown"),
        "exists": status.get("exists"),
        "markup_candidate_id": _text(status.get("markup_candidate_id")),
        "decision_id": _text(status.get("decision_id")),
        "metadata": _canonical_artifact_metadata_context(
            _as_mapping(status.get("metadata"))
        ),
    }


def _canonical_artifact_metadata_context(
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    if not metadata:
        return {}
    payload: dict[str, Any] = {}
    for key in (
        "suffix",
        "preview_kind",
        "byte_size",
        "json_top_level",
        "json_key_count",
        "json_keys",
        "json_item_count",
        "image_format",
        "image_width",
        "image_height",
        "preview_limit_bytes",
    ):
        if key in metadata:
            payload[key] = metadata.get(key)
    if metadata.get("preview_error"):
        payload["preview_error"] = True
    return payload


def _canonical_artifact_ref_text(value: object) -> str:
    text = _text(value).replace("\\", "/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part]
    if (
        text.startswith("/")
        or any(part == ".." for part in parts)
        or any(":" in part for part in parts)
    ):
        return "invalid_ref"
    return text


def _canonical_authority_hash(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        return ""
    try:
        int(normalized[7:], 16)
    except ValueError:
        return ""
    return normalized


def _canonical_ref_context(ref: Mapping[str, Any]) -> dict[str, Any]:
    if not ref:
        return {}
    payload: dict[str, Any] = {}
    for key in (
        "schema_version",
        "target_kind",
        "target_ref",
        "element_id",
        "type_namespace",
        "type_catalog_id",
        "type_id",
    ):
        if key in ref:
            payload[key] = ref.get(key)
    return payload


def _canonical_evidence_warnings(summary: Mapping[str, Any]) -> list[str]:
    if not bool(summary.get("available")):
        return []
    warnings: list[str] = []
    state = _text(summary.get("state"))
    if state and state != "linked":
        warnings.append(f"canonical_evidence_{state}")
    for blocker in list(summary.get("blockers") or [])[:12]:
        blocker_text = _text(blocker)
        if blocker_text:
            warnings.append(f"canonical_evidence_{blocker_text}")
    artifact_health = _canonical_artifact_health(summary.get("artifact_health"))
    if artifact_health in {"warning", "blocked"}:
        warnings.append(f"canonical_evidence_artifact_health_{artifact_health}")
    if _integer(summary.get("artifact_missing_count")):
        warnings.append("canonical_evidence_missing_artifacts")
    if _integer(summary.get("artifact_preview_error_count")):
        warnings.append("canonical_evidence_preview_errors")
    if _integer(summary.get("artifact_invalid_ref_count")):
        warnings.append("canonical_evidence_invalid_artifact_refs")
    if _integer(summary.get("artifact_preview_skipped_count")):
        warnings.append("canonical_evidence_preview_skipped")
    return list(dict.fromkeys(warnings))


def _apply_preview_warnings(summary: Mapping[str, Any]) -> list[str]:
    if not bool(summary.get("available")):
        return []
    warnings: list[str] = []
    state = _canonical_status_key(summary.get("state"))
    if state and state != "ready":
        warnings.append(f"apply_preview_{state}")
    for blocker in list(summary.get("blockers") or [])[:16]:
        blocker_text = _canonical_status_key(blocker)
        if blocker_text:
            warnings.append(f"apply_preview_{blocker_text}")
    artifact_health = _canonical_artifact_health(summary.get("artifact_health"))
    if artifact_health in {"warning", "blocked"}:
        warnings.append(f"apply_preview_artifact_health_{artifact_health}")
    if bool(summary.get("error_present")):
        warnings.append("apply_preview_error")
    return list(dict.fromkeys(warnings))


def _export_readiness_warnings(summary: Mapping[str, Any]) -> list[str]:
    if not bool(summary.get("available")):
        return []
    warnings: list[str] = []
    state = _text(summary.get("state"))
    if state and state not in {"ready", "not_requested"}:
        warnings.append(f"export_readiness_{state}")
    if not bool(summary.get("ready")) and state != "not_requested":
        warnings.append("export_readiness_not_ready")
    for reason in list(summary.get("reasons") or [])[:16]:
        reason_text = _canonical_status_key(reason)
        if reason_text:
            warnings.append(f"export_readiness_{reason_text}")
    return list(dict.fromkeys(warnings))


def _as_mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: object) -> str:
    return str(value or "").strip()


def _integer(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
