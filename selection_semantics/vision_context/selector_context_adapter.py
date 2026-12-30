"""Build ref-only visual summaries from selector context maps."""

from __future__ import annotations

from typing import Any, Mapping

from .context import SelectionVisionContext


def build_selection_vision_context_from_selector_context(
    selector_context: Mapping[str, Any] | None,
    *,
    target_kind: str = "",
    target_id: str = "",
    visual_context_ref: str = "",
    source_image_id: str = "",
    artifact_ref: str = "",
    selection_snapshot_id: str = "",
    image_hash: str = "",
) -> SelectionVisionContext:
    """Summarize selector element maps without reading or passing pixels."""

    context = dict(selector_context or {})
    elements = _mapping_list(context.get("elements"))
    features = _mapping_list(context.get("features"))
    edges = _mapping_list(context.get("edges"))
    current_element_id = str(
        target_id if target_kind == "element" and target_id else context.get("current_element_id")
        or ""
    )
    previous_element_id = str(context.get("previous_element_id") or "")
    recent_element_ids = _string_list(context.get("recent_element_ids"))
    if not recent_element_ids:
        recent_element_ids = _string_list(context.get("element_order"))[-5:]
    target_feature = _first_by_id(features, target_id) if target_kind == "feature" else {}
    if target_feature and not current_element_id:
        current_element_id = str(target_feature.get("owner_element_id") or "")
    included_element_ids = _ordered_unique(
        [previous_element_id, current_element_id, *recent_element_ids]
    )
    included_set = set(included_element_ids)
    compact_elements = [
        _element_summary(item)
        for item in elements
        if str(item.get("id") or "") in included_set
    ]
    compact_features = [
        _feature_summary(item)
        for item in features
        if (
            str(item.get("owner_element_id") or "") in included_set
            or str(item.get("id") or "") == str(target_id or "")
        )
    ]
    compact_edges = [
        _edge_summary(item)
        for item in edges
        if _edge_is_related(item, included_set, target_kind=target_kind, target_id=target_id)
    ]
    bbox_descriptions = (
        [_bbox_description("element", item) for item in compact_elements]
        + [_bbox_description("feature", item) for item in compact_features]
        + _cv_bbox_descriptions(compact_elements)
    )
    bbox_descriptions = [item for item in bbox_descriptions if item]
    detected_labels = _detected_labels(compact_elements, compact_features, compact_edges)
    summary = {
        "visual_context_source": "selector_context_adapter",
        "selector_context_source": str(context.get("source") or ""),
        "target": {"kind": str(target_kind or ""), "id": str(target_id or "")},
        "current_element_id": current_element_id,
        "previous_element_id": previous_element_id,
        "recent_element_ids": included_element_ids,
        "elements": compact_elements,
        "features": compact_features,
        "edges": compact_edges,
        "context_scope": (
            dict(context.get("context_scope") or {})
            if isinstance(context.get("context_scope"), Mapping)
            else {}
        ),
    }
    resolved_ref = str(visual_context_ref or "").strip()
    if not resolved_ref and (target_kind or target_id):
        resolved_ref = f"selector-context://{target_kind or 'target'}/{target_id or 'current'}"
    return SelectionVisionContext(
        visual_context_ref=resolved_ref,
        source_image_id=str(source_image_id or context.get("source_image_id") or ""),
        artifact_ref=str(artifact_ref or context.get("artifact_ref") or ""),
        selection_snapshot_id=str(
            selection_snapshot_id or context.get("selection_snapshot_id") or ""
        ),
        image_hash=str(image_hash or context.get("source_image_hash") or ""),
        ocr_text=_joined_text(compact_elements, compact_features, compact_edges),
        detected_labels=tuple(detected_labels),
        bbox_descriptions=tuple(bbox_descriptions),
        summary=summary,
        diagnostics=tuple(_diagnostic_items(context.get("visual_context_diagnostics"))),
    )


def _mapping_list(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _diagnostic_items(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _string_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item or "") for item in value if str(item or "").strip()]


def _ordered_unique(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _first_by_id(items: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
    target = str(item_id or "")
    for item in items:
        if str(item.get("id") or "") == target:
            return dict(item)
    return {}


def _element_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    summary = {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "element_type": str(item.get("element_type") or ""),
        "bbox": _bbox(item.get("bbox")),
        "parent_id": str(item.get("parent_id") or ""),
        "children_ids": _string_list(item.get("children_ids")),
        "description_human": str(item.get("description_human") or "")[:240],
        "ocr_text": str(item.get("ocr_text") or "")[:240],
        "image_series_count": int(item.get("image_series_count") or 0),
    }
    ocr_confidence = _float_or_none(item.get("ocr_confidence"))
    if ocr_confidence is not None:
        summary["ocr_confidence"] = ocr_confidence
    cv_annotations = _cv_annotation_summaries(item.get("cv_annotations"))
    if cv_annotations:
        summary["cv_annotations"] = cv_annotations
    return summary


def _feature_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id") or ""),
        "kind": str(item.get("kind") or ""),
        "owner_element_id": str(item.get("owner_element_id") or ""),
        "bbox": _bbox(item.get("bbox")),
        "description_human": str(item.get("description_human") or "")[:200],
    }


def _edge_summary(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(item.get("id") or ""),
        "source": _endpoint_summary(item.get("source")),
        "target": _endpoint_summary(item.get("target")),
        "edge_type": str(item.get("edge_type") or ""),
        "description": str(item.get("description") or "")[:200],
    }


def _edge_is_related(
    item: Mapping[str, Any],
    included_element_ids: set[str],
    *,
    target_kind: str,
    target_id: str,
) -> bool:
    if target_kind == "edge" and str(item.get("id") or "") == str(target_id or ""):
        return True
    if target_kind == "feature" and any(
        endpoint["kind"] == "feature" and endpoint["id"] == str(target_id or "")
        for endpoint in (
            _endpoint_summary(item.get("source")),
            _endpoint_summary(item.get("target")),
        )
    ):
        return True
    return (
        _endpoint_element_id(item.get("source")) in included_element_ids
        or _endpoint_element_id(item.get("target")) in included_element_ids
    )


def _endpoint_summary(value: object) -> dict[str, str]:
    endpoint = value if isinstance(value, Mapping) else {}
    return {
        "kind": str(endpoint.get("kind") or ""),
        "id": str(endpoint.get("id") or ""),
    }


def _endpoint_element_id(value: object) -> str:
    endpoint = _endpoint_summary(value)
    return endpoint["id"] if endpoint["kind"] == "element" else ""


def _bbox_description(kind: str, item: Mapping[str, Any]) -> dict[str, Any]:
    bbox = _bbox(item.get("bbox"))
    if not any(bbox.values()):
        return {}
    label = (
        str(item.get("element_type") or "")
        or str(item.get("kind") or "")
        or str(item.get("name") or "")
        or str(item.get("id") or "")
    )
    return {
        "kind": kind,
        "id": str(item.get("id") or ""),
        "label": label,
        "bbox": bbox,
    }


def _detected_labels(
    elements: list[dict[str, Any]],
    features: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> list[str]:
    return _ordered_unique(
        [
            *(str(item.get("element_type") or "") for item in elements),
            *(
                label
                for item in elements
                for annotation in _mapping_list(item.get("cv_annotations"))
                for label in _string_list(annotation.get("labels"))
            ),
            *(str(item.get("kind") or "") for item in features),
            *(str(item.get("edge_type") or "") for item in edges),
        ]
    )


def _joined_text(
    elements: list[dict[str, Any]],
    features: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> str:
    parts = []
    for item in elements:
        for key in ("description_human", "ocr_text"):
            text = str(item.get(key) or "").strip()
            if text:
                parts.append(text)
        for annotation in _mapping_list(item.get("cv_annotations")):
            text = str(annotation.get("text") or "").strip()
            if text:
                parts.append(text)
    for item in features:
        text = str(item.get("description_human") or "").strip()
        if text:
            parts.append(text)
    for item in edges:
        text = str(item.get("description") or "").strip()
        if text:
            parts.append(text)
    return "; ".join(parts)[:1000]


def _bbox(value: object) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {"x": 0, "y": 0, "w": 0, "h": 0}
    x = _int(value.get("x", value.get("x1", 0)))
    y = _int(value.get("y", value.get("y1", 0)))
    w = _int(value.get("w", value.get("width", 0)))
    h = _int(value.get("h", value.get("height", 0)))
    if not w and "x2" in value:
        w = max(0, _int(value.get("x2")) - x)
    if not h and "y2" in value:
        h = max(0, _int(value.get("y2")) - y)
    return {"x": x, "y": y, "w": w, "h": h}


def _cv_annotation_summaries(value: object) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for item in _mapping_list(value):
        payload: dict[str, Any] = {}
        for key in ("cv_run_id", "output_kind", "annotation", "region_id", "text", "count"):
            value_item = item.get(key)
            if value_item in (None, "", [], {}):
                continue
            payload[key] = value_item
        labels = _string_list(item.get("labels"))
        if labels:
            payload["labels"] = labels[:24]
        bboxes = [
            dict(bbox)
            for bbox in _mapping_list(item.get("bboxes"))
            if isinstance(bbox.get("bbox"), Mapping)
        ]
        if bboxes:
            payload["bboxes"] = bboxes[:32]
        if payload:
            summaries.append(payload)
    return summaries[:8]


def _cv_bbox_descriptions(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    descriptions: list[dict[str, Any]] = []
    for element in elements:
        owner_id = str(element.get("id") or "")
        for annotation in _mapping_list(element.get("cv_annotations")):
            run_id = str(annotation.get("cv_run_id") or "")
            for index, item in enumerate(_mapping_list(annotation.get("bboxes"))):
                bbox = _bbox(item.get("bbox"))
                if not any(bbox.values()):
                    continue
                descriptions.append(
                    {
                        "kind": "cv_detection",
                        "id": f"{owner_id}:{run_id}:{index}",
                        "owner_element_id": owner_id,
                        "label": str(item.get("label") or ""),
                        "source": str(item.get("source") or ""),
                        "bbox": bbox,
                    }
                )
    return descriptions


def _float_or_none(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def _int(value: object) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0
