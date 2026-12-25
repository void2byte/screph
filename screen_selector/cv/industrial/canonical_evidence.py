from __future__ import annotations

import logging
from typing import Any, Mapping

from screen_selector.cv.industrial.evidence_artifacts import (
    _EVIDENCE_METADATA_PREVIEW_KINDS,
    _artifact_health,
    _artifact_health_reason,
    _artifact_issue_counts,
    _artifact_preview_kind_counts,
    _artifact_status_counts,
    _industrial_evidence_artifact_status,
    _run_id_from_artifact_refs,
)

logger = logging.getLogger(__name__)


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _industrial_authority_hash(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if not normalized.startswith("sha256:") or len(normalized) != 71:
        return ""
    try:
        int(normalized[7:], 16)
    except ValueError:
        return ""
    return normalized


def _canvas_controller(panel: object) -> object:
    for candidate in (
        getattr(panel, "canvas_controller", None),
        getattr(panel, "canvas", None),
        getattr(getattr(panel, "mw", None), "canvas_controller", None),
        getattr(getattr(panel, "mw", None), "canvas", None),
        getattr(getattr(panel, "main_window", None), "canvas_controller", None),
        getattr(getattr(panel, "main_window", None), "canvas", None),
    ):
        if candidate is not None:
            return candidate
    raise ValueError("CanvasController is required for Industrial canonical evidence.")


def _promotion_preview_canvas(panel: object) -> object | None:
    try:
        return _canvas_controller(panel)
    except ValueError:
        return None


def _canonical_markup_evidence_summary(
    panel: object,
    *,
    promotion_summary: Mapping[str, Any],
) -> dict[str, Any]:
    target_kind, target_ref = _selected_industrial_markup_target(panel)
    selection_source = "selection"
    if not target_ref:
        target_kind = str(promotion_summary.get("target_kind") or "").strip()
        target_ref = str(promotion_summary.get("target_ref") or "").strip()
        if not target_ref:
            target_ref = str(promotion_summary.get("element_id") or "").strip()
            target_kind = "element" if target_ref else ""
        selection_source = "latest_apply"
    if not target_ref:
        return {
            "available": False,
            "state": "missing",
            "blockers": ["target_ref_missing"],
        }
    target = _lookup_industrial_canvas_target(
        panel,
        target_kind=target_kind,
        target_ref=target_ref,
    )
    if target is None:
        return {
            "available": True,
            "state": "target_missing",
            "target_kind": target_kind,
            "target_ref": target_ref,
            "element_id": target_ref if target_kind == "element" else "",
            "feature_id": target_ref if target_kind == "feature" else "",
            "selection_source": selection_source,
            "blockers": ["target_missing"],
        }
    properties = _element_properties_mapping(target)
    markup_ref = _mapping(properties.get("markup_ref"))
    candidate_ref = _mapping(properties.get("markup_candidate_ref"))
    evidence_refs = [
        dict(item)
        for item in list(properties.get("evidence_refs") or [])
        if isinstance(item, Mapping)
    ]
    if not evidence_refs and isinstance(properties.get("evidence_refs"), Mapping):
        evidence_refs = [dict(properties.get("evidence_refs") or {})]
    artifact_statuses = [
        _industrial_evidence_artifact_status(panel, item) for item in evidence_refs
    ]
    artifact_missing = [
        item for item in artifact_statuses if item.get("status") == "missing"
    ]
    artifact_invalid = [
        item for item in artifact_statuses if item.get("status") == "invalid_ref"
    ]
    artifact_preview_errors = [
        item
        for item in artifact_statuses
        if _mapping(item.get("metadata")).get("preview_error")
    ]
    artifact_preview_skipped = [
        item
        for item in artifact_statuses
        if _mapping(item.get("metadata")).get("preview_kind") == "json_too_large"
    ]
    artifact_metadata_previews = [
        item
        for item in artifact_statuses
        if _mapping(item.get("metadata")).get("preview_kind")
        in _EVIDENCE_METADATA_PREVIEW_KINDS
    ]
    artifact_status_counts = _artifact_status_counts(artifact_statuses)
    artifact_preview_kind_counts = _artifact_preview_kind_counts(artifact_statuses)
    artifact_issue_counts = _artifact_issue_counts(
        missing=len(artifact_missing),
        invalid_ref=len(artifact_invalid),
        preview_error=len(artifact_preview_errors),
        preview_skipped=len(artifact_preview_skipped),
    )
    artifact_issue_total = sum(artifact_issue_counts.values())
    artifact_health = _artifact_health(artifact_issue_counts)
    artifact_health_reason = _artifact_health_reason(artifact_issue_counts)
    artifact_refs = [
        str(item.get("artifact_ref") or "")
        for item in artifact_statuses
        if str(item.get("artifact_ref") or "").strip()
    ]
    markup_refs_ref = str(
        properties.get("markup_refs_ref") or properties.get("mode_package_ref") or ""
    )
    source_artifact_ref = str(properties.get("source_artifact_ref") or "")
    run_id = str(properties.get("run_id") or "").strip() or _run_id_from_artifact_refs(
        [markup_refs_ref, source_artifact_ref, *artifact_refs]
    )
    task_card_hash_raw = str(properties.get("task_card_hash") or "").strip()
    pipeline_spec_hash_raw = str(properties.get("pipeline_spec_hash") or "").strip()
    task_card_hash = _industrial_authority_hash(task_card_hash_raw)
    pipeline_spec_hash = _industrial_authority_hash(pipeline_spec_hash_raw)
    pipeline_spec_hash_schema = str(
        properties.get("pipeline_spec_hash_schema") or ""
    ).strip()
    hash_context_state = (
        "invalid"
        if (task_card_hash_raw and not task_card_hash)
        or (pipeline_spec_hash_raw and not pipeline_spec_hash)
        or (
            pipeline_spec_hash_schema
            and pipeline_spec_hash_schema != "industrial-pipeline-spec-hash.v1"
        )
        else (
            "ready"
            if task_card_hash
            and pipeline_spec_hash
            and pipeline_spec_hash_schema == "industrial-pipeline-spec-hash.v1"
            else (
                "partial"
                if task_card_hash or pipeline_spec_hash or pipeline_spec_hash_schema
                else "missing"
            )
        )
    )
    blockers: list[str] = []
    if not markup_ref:
        blockers.append("markup_ref_missing")
    if not evidence_refs:
        blockers.append("evidence_refs_missing")
    if artifact_missing:
        blockers.append("artifact_missing")
    if artifact_invalid:
        blockers.append("artifact_invalid_ref")
    if hash_context_state == "invalid":
        blockers.append("task_spec_hash_context_invalid")
    state = (
        "unlinked"
        if {"markup_ref_missing", "evidence_refs_missing"}.intersection(blockers)
        else "degraded" if blockers else "linked"
    )
    return {
        "available": True,
        "state": state,
        "target_kind": target_kind,
        "target_ref": target_ref,
        "element_id": target_ref if target_kind == "element" else "",
        "feature_id": target_ref if target_kind == "feature" else "",
        "selection_source": selection_source,
        "type_namespace": str(
            getattr(target, "type_namespace", "")
            or properties.get("type_namespace")
            or ""
        ),
        "type_catalog_id": str(
            getattr(target, "type_catalog_id", "")
            or properties.get("type_catalog_id")
            or ""
        ),
        "type_id": str(
            getattr(target, "type_id", "") or properties.get("type_id") or ""
        ),
        "element_bounds": _canonical_evidence_target_bounds(target),
        "cv_mode": str(properties.get("cv_mode") or ""),
        "run_id": run_id,
        "plan_id": str(properties.get("plan_id") or ""),
        "task_card_hash": task_card_hash,
        "pipeline_spec_hash": pipeline_spec_hash,
        "pipeline_spec_hash_schema": pipeline_spec_hash_schema,
        "hash_context_state": hash_context_state,
        "markup_ref": dict(markup_ref),
        "markup_candidate_ref": dict(candidate_ref),
        "markup_candidate_id": str(properties.get("markup_candidate_id") or ""),
        "markup_refs_ref": markup_refs_ref,
        "source_artifact_ref": source_artifact_ref,
        "evidence_refs": evidence_refs,
        "evidence_ref_count": len(evidence_refs),
        "artifact_refs": artifact_refs,
        "artifact_statuses": artifact_statuses,
        "artifact_status_counts": artifact_status_counts,
        "artifact_missing_count": len(artifact_missing),
        "artifact_invalid_ref_count": len(artifact_invalid),
        "artifact_preview_error_count": len(artifact_preview_errors),
        "artifact_preview_skipped_count": len(artifact_preview_skipped),
        "artifact_metadata_preview_count": len(artifact_metadata_previews),
        "artifact_health": artifact_health,
        "artifact_health_reason": artifact_health_reason,
        "artifact_issue_total": artifact_issue_total,
        "artifact_issue_counts": artifact_issue_counts,
        "artifact_preview_kinds": list(artifact_preview_kind_counts),
        "artifact_preview_kind_counts": artifact_preview_kind_counts,
        "blockers": blockers,
    }


def _selected_industrial_markup_element_id(panel: object) -> str:
    explicit = str(
        getattr(panel, "industrial_cv_selected_markup_element_id", None)
        or getattr(panel, "industrial_selected_markup_element_id", None)
        or ""
    ).strip()
    if explicit:
        return explicit
    for owner in (
        getattr(getattr(panel, "mw", None), "info_panel_controller", None),
        getattr(getattr(panel, "main_window", None), "info_panel_controller", None),
    ):
        selected = str(getattr(owner, "current_selected_element_id", "") or "").strip()
        if selected:
            return selected
    canvas = _promotion_preview_canvas(panel)
    subject = getattr(canvas, "selection_subject", None)
    return str(getattr(subject, "id", "") or "").strip()


def _selected_industrial_markup_target(panel: object) -> tuple[str, str]:
    explicit_feature = str(
        getattr(panel, "industrial_cv_selected_markup_feature_id", None)
        or getattr(panel, "industrial_selected_markup_feature_id", None)
        or ""
    ).strip()
    if explicit_feature:
        return "feature", explicit_feature
    canvas = _promotion_preview_canvas(panel)
    selected_feature = str(
        getattr(canvas, "selected_feature_id", "") if canvas is not None else ""
    ).strip()
    if selected_feature:
        return "feature", selected_feature
    element_id = _selected_industrial_markup_element_id(panel)
    return ("element", element_id) if element_id else ("", "")


def _lookup_industrial_canvas_element(panel: object, element_id: str) -> object | None:
    normalized = str(element_id or "").strip()
    if not normalized:
        return None
    owners: list[object] = []
    canvas = _promotion_preview_canvas(panel)
    if canvas is not None:
        owners.extend(
            item
            for item in (
                canvas,
                getattr(canvas, "element_controller", None),
                getattr(canvas, "graph_manager", None),
            )
            if item is not None
        )
    for owner in owners:
        getter = getattr(owner, "get_element_by_id", None)
        if callable(getter):
            try:
                element = getter(normalized)
            except Exception:
                logger.exception("industrial.workspace.element_lookup_failed")
                element = None
            if element is not None:
                return element
        for attr in ("elements_cache", "elements_data", "elements"):
            mapping = getattr(owner, attr, None)
            if isinstance(mapping, Mapping) and normalized in mapping:
                return mapping[normalized]
    return None


def _lookup_industrial_canvas_target(
    panel: object,
    *,
    target_kind: str,
    target_ref: str,
) -> object | None:
    if target_kind == "element":
        return _lookup_industrial_canvas_element(panel, target_ref)
    if target_kind != "feature":
        return None
    canvas = _promotion_preview_canvas(panel)
    if canvas is None:
        return None
    feature_controller = getattr(canvas, "feature_controller", None)
    for owner, attr in (
        (canvas, "features_map"),
        (canvas, "features_cache"),
        (feature_controller, "features_cache"),
    ):
        mapping = getattr(owner, attr, None) if owner is not None else None
        if isinstance(mapping, Mapping) and target_ref in mapping:
            return mapping[target_ref]
    return None


def _canonical_evidence_element_bounds(element: object) -> dict[str, float]:
    values = {
        key: _float_or_none(getattr(element, key, None))
        for key in ("x1", "y1", "x2", "y2")
    }
    if any(value is None for value in values.values()):
        return {}
    return _normalized_bounds(
        float(values["x1"] or 0.0),
        float(values["y1"] or 0.0),
        float(values["x2"] or 0.0),
        float(values["y2"] or 0.0),
    )


def _canonical_evidence_target_bounds(target: object) -> dict[str, float]:
    element_bounds = _canonical_evidence_element_bounds(target)
    if element_bounds:
        return element_bounds
    geometry = getattr(target, "geometry", None)
    bbox = getattr(geometry, "bbox", None)
    if not isinstance(bbox, Mapping):
        return {}
    x = _float_or_none(bbox.get("x"))
    y = _float_or_none(bbox.get("y"))
    w = _float_or_none(bbox.get("w", bbox.get("width")))
    h = _float_or_none(bbox.get("h", bbox.get("height")))
    if None in {x, y, w, h} or float(w or 0.0) <= 0.0 or float(h or 0.0) <= 0.0:
        return {}
    return _normalized_bounds(
        float(x or 0.0),
        float(y or 0.0),
        float(x or 0.0) + float(w or 0.0),
        float(y or 0.0) + float(h or 0.0),
    )


def _normalized_bounds(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
) -> dict[str, float]:
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}


def _float_or_none(value: object) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _element_properties_mapping(element: object) -> dict[str, Any]:
    if isinstance(element, Mapping):
        properties = element.get("properties")
    else:
        properties = getattr(element, "properties", None)
    return dict(properties) if isinstance(properties, Mapping) else {}
