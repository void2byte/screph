"""Compact debug preview for semantic visual context payloads."""

from __future__ import annotations

from typing import Any, Mapping


def build_visual_context_preview_payload(value: object) -> dict[str, Any]:
    payload = _semantic_payload(value)
    summary = _mapping(payload.get("visual_summary"))
    diagnostics = _mapping_list(payload.get("diagnostics"))
    bbox_descriptions = _mapping_list(summary.get("bbox_descriptions"))
    labels = _string_list(summary.get("detected_labels"))
    elements = _mapping_list(summary.get("elements"))
    features = _mapping_list(summary.get("features"))
    edges = _mapping_list(summary.get("edges"))

    return {
        "visual_context_ref": str(payload.get("visual_context_ref") or ""),
        "source_image_id": str(payload.get("source_image_id") or ""),
        "artifact_ref": str(payload.get("artifact_ref") or ""),
        "selection_snapshot_id": str(payload.get("selection_snapshot_id") or ""),
        "target": _mapping(summary.get("target")),
        "current_element_id": str(summary.get("current_element_id") or ""),
        "previous_element_id": str(summary.get("previous_element_id") or ""),
        "recent_element_ids": _string_list(summary.get("recent_element_ids"))[:10],
        "text_preview": _text_preview(summary),
        "detected_labels": labels[:24],
        "bbox_count": len(bbox_descriptions),
        "element_count": len(elements),
        "feature_count": len(features),
        "edge_count": len(edges),
        "elements": [_element_preview(item) for item in elements[:8]],
        "features": [_feature_preview(item) for item in features[:8]],
        "edges": [_edge_preview(item) for item in edges[:8]],
        "diagnostics": diagnostics,
    }


def _semantic_payload(value: object) -> dict[str, Any]:
    converter = getattr(value, "to_semantic_visual_context", None)
    if callable(converter):
        value = converter()
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _element_preview(item: Mapping[str, Any]) -> dict[str, Any]:
    annotations = _mapping_list(item.get("cv_annotations"))
    return {
        "id": str(item.get("id") or ""),
        "type": str(item.get("element_type") or ""),
        "name": str(item.get("name") or ""),
        "parent_id": str(item.get("parent_id") or ""),
        "description": _trim(item.get("description_human"), 180),
        "ocr_text": _trim(item.get("ocr_text"), 180),
        "cv_annotation_count": len(annotations),
        "cv_labels": _unique(
            [
                label
                for annotation in annotations
                for label in _string_list(annotation.get("labels"))
            ]
        )[:16],
    }


def _feature_preview(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id") or ""),
        "kind": str(item.get("kind") or ""),
        "owner_element_id": str(item.get("owner_element_id") or ""),
        "description": _trim(item.get("description_human"), 160),
    }


def _edge_preview(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id") or ""),
        "source": dict(item.get("source") or {}) if isinstance(item.get("source"), Mapping) else {},
        "target": dict(item.get("target") or {}) if isinstance(item.get("target"), Mapping) else {},
        "edge_type": str(item.get("edge_type") or ""),
        "description": _trim(item.get("description"), 160),
    }


def _text_preview(summary: Mapping[str, Any]) -> str:
    for key in ("text", "ocr_text", "selector_context_text", "description"):
        text = _trim(summary.get(key), 600)
        if text:
            return text
    return ""


def _mapping(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _mapping_list(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _string_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(item or "").strip() for item in value if str(item or "").strip()]


def _unique(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _trim(value: object, limit: int) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text[: max(1, int(limit))]
