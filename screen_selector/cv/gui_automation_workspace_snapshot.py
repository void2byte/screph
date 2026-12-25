from __future__ import annotations

from typing import Any, Mapping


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


def _markup_summary(markup_refs: object) -> dict[str, Any]:
    payload = _to_mapping(markup_refs)
    summary = _mapping(payload.get("summary"))
    refs = [
        item for item in list(payload.get("refs") or []) if isinstance(item, Mapping)
    ]
    return {
        "available": bool(payload),
        "source_id": str(payload.get("source_id") or ""),
        "type_catalog_id": str(payload.get("type_catalog_id") or ""),
        "candidate_count": int(summary.get("candidate_count") or len(refs) or 0),
    }


def _review_summary(review: object) -> dict[str, Any]:
    payload = _to_mapping(review)
    return {
        "available": bool(payload),
        "decision_id": str(payload.get("decision_id") or ""),
        "decision": str(payload.get("decision") or ""),
        "source_id": str(payload.get("source_id") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "artifact_ref": str(payload.get("artifact_ref") or ""),
    }


def _promotion_summary(
    promotion: object,
    *,
    canvas: object | None = None,
) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        summarize_candidate_to_markup_apply_preview,
    )

    payload = _to_mapping(promotion)
    operations = [
        item
        for item in list(payload.get("operations") or [])
        if isinstance(item, Mapping)
        and item.get("target_kind") in {"element", "feature"}
    ]
    return {
        "available": bool(payload),
        "schema_version": str(payload.get("schema_version") or ""),
        "state": "applied" if payload.get("applied") else "draft",
        "target_kind": str(payload.get("target_kind") or ""),
        "target_ref": str(payload.get("target_ref") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "decision_id": str(payload.get("decision_id") or ""),
        "targets": len(operations),
        "apply_preview": summarize_candidate_to_markup_apply_preview(
            payload,
            canvas=canvas,
            operation_label="GUI automation promotion",
        ),
    }
