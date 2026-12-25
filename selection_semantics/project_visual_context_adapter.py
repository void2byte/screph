"""Adapt saved project OCR/CV metadata into ref-only semantic context."""

from __future__ import annotations

import logging
from typing import Any, Mapping

logger = logging.getLogger(__name__)


def enrich_project_payload_with_manifest_visual_context(
    project_payload: Mapping[str, Any] | None,
    data_manager: object,
) -> dict[str, Any]:
    """Attach manifest CV metrics to project element series by cv_run_id."""

    payload = dict(project_payload or {})
    diagnostics = _diagnostic_list(payload.get("visual_context_diagnostics"))
    if not _payload_has_cv_run_refs(payload):
        return payload

    project_dir = str(getattr(data_manager, "current_project_dir", "") or "").strip()
    artifact_root_rel = str(
        getattr(data_manager, "current_artifact_root_rel", "") or ""
    ).strip()
    manifest_index = getattr(data_manager, "current_manifest_index", None)
    if not project_dir or not artifact_root_rel or manifest_index is None:
        _append_diagnostic(
            diagnostics,
            "selection_semantics.cv_manifest_context_missing",
            (
                "Project contains cv_run_id entries, but the current project "
                "manifest is unavailable for semantic visual context."
            ),
        )
        payload["visual_context_diagnostics"] = diagnostics
        return payload

    enriched_elements: list[dict[str, Any]] = []
    for element in _mapping_list(payload.get("gui_elements")):
        enriched = dict(element)
        enriched_series: list[dict[str, Any]] = []
        for entry in _mapping_list(enriched.get("image_series")):
            enriched_series.append(
                _entry_with_manifest_cv_metadata(
                    entry,
                    project_dir=project_dir,
                    artifact_root_rel=artifact_root_rel,
                    manifest_index=manifest_index,
                    diagnostics=diagnostics,
                )
            )
        if enriched_series:
            enriched["image_series"] = enriched_series
        enriched_elements.append(enriched)
    payload["gui_elements"] = enriched_elements
    if diagnostics:
        payload["visual_context_diagnostics"] = diagnostics
    return payload


def build_project_element_visual_context(
    element: Mapping[str, Any],
) -> dict[str, Any]:
    """Extract text, labels and boxes from a project element without pixels."""

    payload = dict(element or {})
    result: dict[str, Any] = {}

    ocr_text = _trim_text(payload.get("ocr_text"), 400)
    if ocr_text:
        result["ocr_text"] = ocr_text

    ocr_confidence = _float_or_none(payload.get("ocr_confidence"))
    if ocr_confidence is not None:
        result["ocr_confidence"] = ocr_confidence

    annotations = _cv_annotation_contexts(payload.get("image_series"))
    if annotations:
        result["cv_annotations"] = annotations

    return result


def _payload_has_cv_run_refs(payload: Mapping[str, Any]) -> bool:
    for element in _mapping_list(payload.get("gui_elements")):
        for entry in _mapping_list(element.get("image_series")):
            if str(entry.get("cv_run_id") or "").strip():
                return True
    return False


def _entry_with_manifest_cv_metadata(
    entry: Mapping[str, Any],
    *,
    project_dir: str,
    artifact_root_rel: str,
    manifest_index: object,
    diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    payload = dict(entry)
    cv_metadata = payload.get("cv_metadata")
    if (
        isinstance(cv_metadata, Mapping)
        and isinstance(cv_metadata.get("metrics"), Mapping)
        and (
            isinstance(cv_metadata.get("result_payloads"), Mapping)
            or isinstance(cv_metadata.get("returned_data"), Mapping)
        )
    ):
        return payload
    run_id = str(payload.get("cv_run_id") or "").strip()
    if not run_id:
        return payload
    try:
        metadata = _build_cv_metadata_from_manifest_run(
            project_dir=project_dir,
            artifact_root_rel=artifact_root_rel,
            manifest_index=manifest_index,
            run_id=run_id,
            fallback_output_kind=str(payload.get("output_kind") or ""),
        )
    except Exception as exc:
        logger.exception("selection_semantics.cv_manifest_context_read_failed")
        _append_diagnostic(
            diagnostics,
            "selection_semantics.cv_manifest_context_read_failed",
            str(exc),
            cv_run_id=run_id,
        )
        return payload
    if not isinstance(metadata, Mapping) or not metadata:
        _append_diagnostic(
            diagnostics,
            "selection_semantics.cv_manifest_run_missing",
            "CV run metadata is missing from the current project manifest.",
            cv_run_id=run_id,
        )
        return payload
    metadata_payloads = {
        key: metadata.get(key)
        for key in ("metrics", "returned_data", "result_payloads")
        if isinstance(metadata.get(key), Mapping)
    }
    if not metadata_payloads:
        _append_diagnostic(
            diagnostics,
            "selection_semantics.cv_manifest_metrics_missing",
            "CV run metrics/result payloads are missing from the current project manifest.",
            cv_run_id=run_id,
        )
        return payload
    payload["cv_metadata"] = {
        "run_id": str(metadata.get("run_id") or run_id),
        "method_key": str(metadata.get("method_key") or ""),
        "runtime": str(metadata.get("runtime") or ""),
        **{
            key: dict(value)
            for key, value in metadata_payloads.items()
        },
    }
    return payload


def _build_cv_metadata_from_manifest_run(**kwargs: Any) -> dict[str, Any]:
    from screen_selector.selector.persistence.project_cv_store import (
        build_cv_metadata_from_manifest_run,
    )

    return build_cv_metadata_from_manifest_run(**kwargs)


def _diagnostic_list(value: object) -> list[dict[str, Any]]:
    return [dict(item) for item in _mapping_list(value)]


def _append_diagnostic(
    diagnostics: list[dict[str, Any]],
    code: str,
    message: str,
    **details: Any,
) -> None:
    item = {
        "code": str(code or "selection_semantics.visual_context_diagnostic"),
        "severity": "error",
        "message": str(message or code or "Semantic visual context error."),
    }
    for key, value in details.items():
        if value not in (None, "", [], {}):
            item[key] = value
    logger.error("%s: %s", item["code"], item["message"])
    diagnostics.append(item)


def _cv_annotation_contexts(value: object) -> list[dict[str, Any]]:
    annotations: list[dict[str, Any]] = []
    for entry in _mapping_list(value):
        metrics = _metrics_from_entry(entry)
        if not metrics and not str(entry.get("cv_run_id") or "").strip():
            continue
        annotation: dict[str, Any] = {}
        for source_key, target_key in (
            ("cv_run_id", "cv_run_id"),
            ("output_kind", "output_kind"),
            ("annotation", "annotation"),
            ("region_id", "region_id"),
        ):
            text = _trim_text(entry.get(source_key), 160)
            if text:
                annotation[target_key] = text

        text = _metric_text(metrics)
        if text:
            annotation["text"] = text
        labels = _metric_labels(metrics)
        if labels:
            annotation["labels"] = labels
        bboxes = _metric_bboxes(metrics)
        if bboxes:
            annotation["bboxes"] = bboxes
        count = _int_or_none(metrics.get("count"))
        if count is not None:
            annotation["count"] = count
        if annotation:
            annotations.append(annotation)
    return annotations[:8]


def _metrics_from_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key in ("metrics", "cv_metrics"):
        value = entry.get(key)
        if isinstance(value, Mapping):
            result.update(value)
            break
    cv_metadata = entry.get("cv_metadata")
    if not isinstance(cv_metadata, Mapping):
        return result
    if not result:
        for key in ("metrics", "payload", "returned_data"):
            value = cv_metadata.get(key)
            if isinstance(value, Mapping):
                result.update(value)
                break

    canonical = cv_metadata.get("result_payloads")
    if not isinstance(canonical, Mapping):
        returned_data = cv_metadata.get("returned_data")
        canonical_keys = (
            returned_data.get("canonical_payload_keys")
            if isinstance(returned_data, Mapping)
            else None
        )
        if isinstance(canonical_keys, list) and all(
            isinstance(key, str) and key in returned_data
            for key in canonical_keys
        ):
            canonical = {
                key: returned_data[key]
                for key in canonical_keys
            }
    if isinstance(canonical, Mapping):
        result.update(canonical)
    return result


def _metric_text(metrics: Mapping[str, Any]) -> str:
    for key in ("ocr_text", "recognized_text", "text"):
        text = _trim_text(metrics.get(key), 1200)
        if text:
            return text
    lines = [
        _trim_text(item, 160)
        for item in list(metrics.get("ocr_lines") or [])
        if _trim_text(item, 160)
    ]
    if lines:
        return "\n".join(lines)[:1200]
    ocr_words = [
        _trim_text(item.get("text"), 80)
        for item in _mapping_list(metrics.get("ocr_data"))
        if _trim_text(item.get("text"), 80)
    ]
    if ocr_words:
        return " ".join(ocr_words)[:1200]
    return _trim_text(metrics.get("text_preview") or metrics.get("labels_preview"), 400)


def _metric_labels(metrics: Mapping[str, Any]) -> list[str]:
    labels: list[str] = []
    for key in ("detected_labels", "labels", "class_names"):
        labels.extend(_string_list(metrics.get(key)))
    for item in _mapping_list(metrics.get("elements")):
        labels.append(
            _first_text(item, "label", "class", "class_name", "name", "text")
        )
    for item in _mapping_list(metrics.get("detections")):
        labels.append(_first_text(item, "label", "class", "class_name", "name"))
    return _ordered_unique(labels)[:24]


def _metric_bboxes(metrics: Mapping[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []

    for item in _mapping_list(metrics.get("ocr_data")):
        bbox = _bbox(item.get("box") or item.get("bbox"), xywh_sequence=True)
        if bbox:
            result.append(
                _bbox_payload(
                    "ocr_data",
                    bbox,
                    label=_trim_text(item.get("text"), 120),
                    confidence=item.get("conf") or item.get("confidence"),
                )
            )

    for source_key in ("elements", "detections"):
        for item in _mapping_list(metrics.get(source_key)):
            bbox = _bbox(item.get("bbox") or item.get("box"))
            if bbox:
                result.append(
                    _bbox_payload(
                        source_key,
                        bbox,
                        label=_first_text(
                            item,
                            "label",
                            "class",
                            "class_name",
                            "name",
                            "text",
                        ),
                        confidence=item.get("confidence") or item.get("score"),
                    )
                )

    labels = _string_list(metrics.get("labels"))
    for index, raw_bbox in enumerate(list(metrics.get("bboxes") or [])):
        bbox = _bbox(raw_bbox)
        if bbox:
            label = labels[index] if index < len(labels) else ""
            result.append(_bbox_payload("bboxes", bbox, label=label))

    return result[:32]


def _bbox_payload(
    source: str,
    bbox: dict[str, int],
    *,
    label: str = "",
    confidence: object = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "source": str(source or ""),
        "label": str(label or ""),
        "bbox": dict(bbox),
    }
    value = _float_or_none(confidence)
    if value is not None:
        payload["confidence"] = value
    return payload


def _bbox(value: object, *, xywh_sequence: bool = False) -> dict[str, int]:
    if isinstance(value, Mapping):
        x = _int(value.get("x", value.get("x1", 0)))
        y = _int(value.get("y", value.get("y1", 0)))
        w = _int(value.get("w", value.get("width", 0)))
        h = _int(value.get("h", value.get("height", 0)))
        if not w and "x2" in value:
            w = max(0, _int(value.get("x2")) - x)
        if not h and "y2" in value:
            h = max(0, _int(value.get("y2")) - y)
        return {"x": x, "y": y, "w": w, "h": h} if w or h else {}
    if not isinstance(value, (list, tuple)) or len(value) < 4:
        return {}
    x = _int(value[0])
    y = _int(value[1])
    third = _int(value[2])
    fourth = _int(value[3])
    if xywh_sequence:
        w = third
        h = fourth
    else:
        w = max(0, third - x)
        h = max(0, fourth - y)
    return {"x": x, "y": y, "w": w, "h": h} if w or h else {}


def _mapping_list(value: object) -> list[dict[str, Any]]:
    if isinstance(value, Mapping):
        raw_items = value.values()
    elif isinstance(value, (list, tuple)):
        raw_items = value
    else:
        raw_items = []
    return [dict(item) for item in raw_items if isinstance(item, Mapping)]


def _string_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return [_trim_text(item, 120) for item in value if _trim_text(item, 120)]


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


def _first_text(payload: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        text = _trim_text(payload.get(key), 120)
        if text:
            return text
    return ""


def _trim_text(value: object, limit: int) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text[: max(1, int(limit))]


def _float_or_none(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def _int_or_none(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except Exception:
        return None


def _int(value: object) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0
