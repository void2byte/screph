"""Bounded metadata projection for CV artifact health, review and canonical evidence."""

from __future__ import annotations

from typing import Any, Mapping
from pathlib import Path
from ai_agent.adapters.cv_payloads import (
    _compact_value,
    _mapping,
    _safe_text,
)


def _agent_export_readiness_context(
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    if not summary:
        return {"available": False, "state": "missing"}
    reasons = [
        reason
        for reason in (
            _agent_status_key(item)
            for item in list(summary.get("reasons") or [])[:16]
        )
        if reason
    ]
    terminal_types = [
        item
        for item in (
            _agent_preview_kind_key(value)
            for value in list(summary.get("terminal_export_types") or [])[:12]
        )
        if item
    ]
    health = (
        _agent_artifact_health(summary.get("canonical_evidence_health"))
        or "unknown"
    )
    health_reason = (
        _agent_artifact_health_reason(
            summary.get("canonical_evidence_health_reason")
        )
        or "unknown"
    )
    return {
        "available": True,
        "state": _agent_status_key(summary.get("state")) or "unknown",
        "ready": bool(summary.get("ready")),
        "terminal_export_types": terminal_types,
        "reasons": list(dict.fromkeys(reasons)),
        "canonical_evidence_available": bool(
            summary.get("canonical_evidence_available")
        ),
        "canonical_evidence_health": health,
        "canonical_evidence_health_reason": health_reason,
        "canonical_evidence_issue_total": _agent_non_negative_int(
            summary.get("canonical_evidence_issue_total")
        ),
    }


def _agent_apply_preview_context(
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    if not summary:
        return {"available": False, "state": "missing"}
    blockers = [
        blocker
        for blocker in (
            _agent_status_key(item)
            for item in list(summary.get("blockers") or [])[:16]
        )
        if blocker
    ]
    duplicate_locations = [
        location
        for location in (
            _agent_apply_preview_location_key(item)
            for item in list(summary.get("duplicate_locations") or [])[:12]
        )
        if location
    ]
    issue_counts = _agent_issue_counts_context(
        _mapping(summary.get("artifact_issue_counts"))
    )
    status_counts = _agent_artifact_status_counts_context(
        _mapping(summary.get("artifact_status_counts"))
    )
    artifact_health = _agent_artifact_health(summary.get("artifact_health"))
    if not artifact_health and issue_counts:
        artifact_health = _agent_artifact_health_from_issues(issue_counts)
    artifact_health_reason = _agent_artifact_health_reason(
        summary.get("artifact_health_reason")
    )
    if not artifact_health_reason and issue_counts:
        artifact_health_reason = _agent_artifact_health_reason_from_issues(
            issue_counts
        )
    return {
        "available": bool(summary.get("available")),
        "state": _agent_status_key(summary.get("state")) or "unknown",
        "operation": _agent_apply_preview_operation_text(summary.get("operation")),
        "target_kind": _agent_status_key(summary.get("target_kind")),
        "target_ref": _agent_apply_preview_identifier_text(
            summary.get("target_ref")
        ),
        "element_id": _agent_apply_preview_identifier_text(
            summary.get("element_id")
        ),
        "feature_id": _agent_apply_preview_identifier_text(
            summary.get("feature_id")
        ),
        "markup_candidate_id": _agent_apply_preview_identifier_text(
            summary.get("markup_candidate_id")
        ),
        "decision_id": _agent_apply_preview_identifier_text(
            summary.get("decision_id")
        ),
        "cv_mode": _agent_apply_preview_identifier_text(summary.get("cv_mode")),
        "type_namespace": _agent_apply_preview_identifier_text(
            summary.get("type_namespace")
        ),
        "type_catalog_id": _agent_apply_preview_identifier_text(
            summary.get("type_catalog_id")
        ),
        "type_id": _agent_apply_preview_identifier_text(summary.get("type_id")),
        "create_elements": _agent_non_negative_int(summary.get("create_elements")),
        "create_features": _agent_non_negative_int(summary.get("create_features")),
        "update_elements": _agent_non_negative_int(summary.get("update_elements")),
        "update_features": _agent_non_negative_int(summary.get("update_features")),
        "delete_elements": _agent_non_negative_int(summary.get("delete_elements")),
        "delete_features": _agent_non_negative_int(summary.get("delete_features")),
        "evidence_ref_count": _agent_non_negative_int(
            summary.get("evidence_ref_count")
        ),
        "blockers": list(dict.fromkeys(blockers)),
        "duplicate_locations": list(dict.fromkeys(duplicate_locations)),
        "unsupported_canonical_target_kind": _agent_status_key(
            summary.get("unsupported_canonical_target_kind")
        ),
        "artifact_check_state": _agent_status_key(
            summary.get("artifact_check_state")
        ),
        "artifact_health": artifact_health or "unknown",
        "artifact_health_reason": artifact_health_reason or "unknown",
        "artifact_issue_total": sum(issue_counts.values()),
        "artifact_issue_counts": issue_counts,
        "artifact_status_counts": status_counts,
        "error_present": bool(_safe_text(summary.get("error"))),
    }


def _agent_canonical_evidence_context(
    summary: Mapping[str, Any],
) -> dict[str, Any]:
    if not summary:
        return {"available": False, "state": "missing"}
    statuses = [
        _agent_artifact_status_context(item)
        for item in list(summary.get("artifact_statuses") or [])[:12]
        if isinstance(item, Mapping)
    ]
    status_counts = _agent_artifact_status_counts_context(
        _mapping(summary.get("artifact_status_counts"))
    )
    if not status_counts:
        status_counts = _agent_artifact_status_counts_from_statuses(statuses)
    preview_kind_counts = _agent_preview_kind_counts_context(
        _mapping(summary.get("artifact_preview_kind_counts"))
    )
    if not preview_kind_counts:
        preview_kind_counts = _agent_preview_kind_counts_from_statuses(statuses)
    invalid_ref_count = int(summary.get("artifact_invalid_ref_count") or 0)
    if not invalid_ref_count:
        invalid_ref_count = sum(
            1
            for item in statuses
            if item.get("status") == "invalid_ref"
            or item.get("artifact_ref") == "invalid_ref"
        )
    issue_counts = _agent_issue_counts_context(
        _mapping(summary.get("artifact_issue_counts"))
    )
    if not issue_counts:
        issue_counts = _agent_issue_counts_from_summary(
            missing=int(summary.get("artifact_missing_count") or 0),
            invalid_ref=invalid_ref_count,
            preview_error=int(summary.get("artifact_preview_error_count") or 0),
            preview_skipped=int(summary.get("artifact_preview_skipped_count") or 0),
        )
    artifact_health = _agent_artifact_health(summary.get("artifact_health"))
    if not artifact_health:
        artifact_health = _agent_artifact_health_from_issues(issue_counts)
    artifact_health_reason = _agent_artifact_health_reason(
        summary.get("artifact_health_reason")
    )
    if not artifact_health_reason:
        artifact_health_reason = _agent_artifact_health_reason_from_issues(
            issue_counts
        )
    return {
        "available": bool(summary.get("available")),
        "state": _safe_text(summary.get("state") or "unknown"),
        "target_kind": _safe_text(summary.get("target_kind")),
        "target_ref": _safe_text(summary.get("target_ref")),
        "element_id": _safe_text(summary.get("element_id")),
        "feature_id": _safe_text(summary.get("feature_id")),
        "selection_source": _safe_text(summary.get("selection_source")),
        "type_catalog_id": _safe_text(summary.get("type_catalog_id")),
        "type_id": _safe_text(summary.get("type_id")),
        "cv_mode": _safe_text(summary.get("cv_mode")),
        "run_id": _safe_text(summary.get("run_id")),
        "plan_id": _safe_text(summary.get("plan_id")),
        "hash_context_state": _safe_text(summary.get("hash_context_state")),
        "task_card_hash": _agent_authority_hash(summary.get("task_card_hash")),
        "pipeline_spec_hash": _agent_authority_hash(
            summary.get("pipeline_spec_hash")
        ),
        "pipeline_spec_hash_schema": (
            "industrial-pipeline-spec-hash.v1"
            if str(summary.get("pipeline_spec_hash_schema") or "").strip()
            == "industrial-pipeline-spec-hash.v1"
            else ""
        ),
        "markup_candidate_id": _safe_text(summary.get("markup_candidate_id")),
        "markup_refs_ref": _agent_artifact_ref_text(summary.get("markup_refs_ref")),
        "source_artifact_ref": _agent_artifact_ref_text(
            summary.get("source_artifact_ref")
        ),
        "markup_ref": _agent_markup_ref_context(
            _mapping(summary.get("markup_ref"))
        ),
        "markup_candidate_ref": _agent_markup_ref_context(
            _mapping(summary.get("markup_candidate_ref"))
        ),
        "evidence_ref_count": int(summary.get("evidence_ref_count") or 0),
        "artifact_count": len(statuses),
        "artifact_status_counts": status_counts,
        "artifact_present_count": sum(
            1 for item in statuses if item.get("status") == "present"
        ),
        "artifact_missing_count": int(summary.get("artifact_missing_count") or 0),
        "artifact_invalid_ref_count": invalid_ref_count,
        "artifact_preview_error_count": int(
            summary.get("artifact_preview_error_count") or 0
        ),
        "artifact_preview_skipped_count": int(
            summary.get("artifact_preview_skipped_count") or 0
        ),
        "artifact_metadata_preview_count": int(
            summary.get("artifact_metadata_preview_count") or 0
        ),
        "artifact_health": artifact_health,
        "artifact_health_reason": artifact_health_reason,
        "artifact_issue_total": sum(issue_counts.values()),
        "artifact_issue_counts": issue_counts,
        "artifact_preview_kinds": list(preview_kind_counts),
        "artifact_preview_kind_counts": preview_kind_counts,
        "artifact_statuses": statuses,
        "blockers": [
            _safe_text(item)
            for item in list(summary.get("blockers") or [])[:12]
            if _safe_text(item)
        ],
    }


def _agent_artifact_health(value: object) -> str:
    text = _safe_text(value).lower()
    return text if text in {"ok", "warning", "blocked"} else ""


def _agent_artifact_health_from_issues(
    issue_counts: Mapping[str, int],
) -> str:
    if (
        int(issue_counts.get("missing", 0))
        or int(issue_counts.get("invalid_ref", 0))
        or int(issue_counts.get("unreadable", 0))
    ):
        return "blocked"
    if issue_counts:
        return "warning"
    return "ok"


def _agent_artifact_health_reason(value: object) -> str:
    text = _safe_text(value).lower()
    return (
        text
        if text
        in {
            "none",
            "invalid_ref",
            "missing",
            "unreadable",
            "preview_error",
            "preview_skipped",
            "store_unavailable",
            "no_artifacts",
        }
        else ""
    )


def _agent_artifact_health_reason_from_issues(
    issue_counts: Mapping[str, int],
) -> str:
    for key in (
        "invalid_ref",
        "missing",
        "unreadable",
        "preview_error",
        "preview_skipped",
    ):
        if int(issue_counts.get(key, 0)):
            return key
    return "none"


def _agent_issue_counts_context(
    counts: Mapping[str, Any],
) -> dict[str, int]:
    payload: dict[str, int] = {}
    for key, value in counts.items():
        issue = _agent_issue_key(key)
        if not issue:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count <= 0:
            continue
        payload[issue] = count
    return dict(sorted(payload.items()))


def _agent_non_negative_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _agent_issue_counts_from_summary(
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


def _agent_issue_key(value: object) -> str:
    text = _safe_text(value).lower()
    if text in {
        "invalid_ref",
        "missing",
        "unreadable",
        "preview_error",
        "preview_skipped",
    }:
        return text
    return ""


def _agent_artifact_status_counts_context(
    counts: Mapping[str, Any],
) -> dict[str, int]:
    payload: dict[str, int] = {}
    for key, value in counts.items():
        status = _agent_status_key(key)
        if not status:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count <= 0:
            continue
        payload[status] = count
    return dict(sorted(payload.items()))


def _agent_artifact_status_counts_from_statuses(
    statuses: list[dict[str, Any]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in statuses:
        status = _agent_status_key(item.get("status"))
        if not status:
            continue
        counts[status] = counts.get(status, 0) + 1
    return dict(sorted(counts.items()))


def _agent_status_key(value: object) -> str:
    text = _safe_text(value).lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _agent_apply_preview_location_key(value: object) -> str:
    text = _safe_text(value)
    if not text or len(text) > 96:
        return ""
    if any(char in text for char in {":", "/", "\\"}):
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-", "."}) for ch in text):
        return ""
    return text


def _agent_apply_preview_operation_text(value: object) -> str:
    text = _safe_text(value)
    if not text or len(text) > 96:
        return ""
    if any(char in text for char in {":", "/", "\\"}):
        return ""
    return text


def _agent_apply_preview_identifier_text(value: object) -> str:
    text = _safe_text(value)
    if not text or len(text) > 160:
        return ""
    if "/" in text or "\\" in text:
        return ""
    if len(text) >= 2 and text[1] == ":" and text[0].isascii() and text[0].isalpha():
        return ""
    if not all(ch.isascii() and ch.isprintable() for ch in text):
        return ""
    return text


def _agent_preview_kind_counts_context(
    counts: Mapping[str, Any],
) -> dict[str, int]:
    payload: dict[str, int] = {}
    for key, value in counts.items():
        kind = _agent_preview_kind_key(key)
        if not kind:
            continue
        try:
            count = int(value)
        except (TypeError, ValueError):
            continue
        if count <= 0:
            continue
        payload[kind] = count
    return dict(sorted(payload.items()))


def _agent_preview_kind_counts_from_statuses(
    statuses: list[dict[str, Any]],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in statuses:
        kind = _agent_preview_kind_key(
            _mapping(item.get("metadata")).get("preview_kind")
        )
        if not kind:
            continue
        counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items()))


def _agent_preview_kind_key(value: object) -> str:
    text = _safe_text(value).lower()
    if not text or len(text) > 64:
        return ""
    if not all(ch.isascii() and (ch.isalnum() or ch in {"_", "-"}) for ch in text):
        return ""
    return text


def _agent_artifact_status_context(status: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "kind": _safe_text(status.get("kind") or "artifact"),
        "artifact_ref": _agent_artifact_ref_text(status.get("artifact_ref")),
        "status": _safe_text(status.get("status") or "unknown"),
        "exists": status.get("exists"),
        "markup_candidate_id": _safe_text(status.get("markup_candidate_id")),
        "decision_id": _safe_text(status.get("decision_id")),
        "metadata": _agent_artifact_metadata_context(
            _mapping(status.get("metadata"))
        ),
    }


def _agent_artifact_metadata_context(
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
            payload[key] = _compact_value(metadata.get(key))
    if metadata.get("preview_error"):
        payload["preview_error"] = True
    return payload


def _agent_artifact_ref_text(value: object) -> str:
    text = _safe_text(value).replace("\\", "/")
    if not text:
        return ""
    parts = [part for part in text.split("/") if part]
    if (
        text.startswith("/")
        or Path(text).is_absolute()
        or any(part == ".." for part in parts)
        or any(":" in part for part in parts)
    ):
        return "invalid_ref"
    return text


def _agent_authority_hash(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        return ""
    try:
        int(normalized[7:], 16)
    except ValueError:
        return ""
    return normalized


def _agent_markup_ref_context(ref: Mapping[str, Any]) -> dict[str, Any]:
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
            payload[key] = _compact_value(ref.get(key))
    return payload
