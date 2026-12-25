from __future__ import annotations

import json
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

_EVIDENCE_IMAGE_PREVIEW_MAX_WIDTH = 220
_EVIDENCE_IMAGE_PREVIEW_MAX_HEIGHT = 140
_EVIDENCE_IMAGE_PREVIEW_BOUNDS_COLOR = "#ffcc00"


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _review_target_ref_text(target: Mapping[str, Any]) -> str:
    target_kind = str(target.get("target_kind") or "").strip()
    target_ref = str(target.get("target_ref") or "").strip()
    if target_kind and target_ref:
        return f"{target_kind}:{target_ref}"
    return target_ref or target_kind or "none"


def _compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _candidate_apply_preview_summary_text(preview: Mapping[str, Any]) -> str:
    blockers = [
        str(item)
        for item in list(preview.get("blockers") or [])
        if str(item or "").strip()
    ]
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; operation={operation}; create={create}; update={update}; delete={delete}; "
        "health={health}; blockers={blockers}",
    ).format(
        state=preview.get("state") or "unknown",
        operation=preview.get("apply_operation") or "unknown",
        create=int(preview.get("create_elements") or 0)
        + int(preview.get("create_features") or 0),
        update=int(preview.get("update_elements") or 0)
        + int(preview.get("update_features") or 0),
        delete=int(preview.get("delete_elements") or 0)
        + int(preview.get("delete_features") or 0),
        health=(
            _canonical_evidence_artifact_health_value(preview)
            if "artifact_health" in preview
            else "not_checked"
        ),
        blockers=",".join(blockers) or "none",
    )


def _candidate_apply_preview_diff_rows(
    preview: Mapping[str, Any],
) -> list[dict[str, str]]:
    diff = _mapping(preview.get("diff"))
    candidate_id = str(preview.get("markup_candidate_id") or "").strip()
    rows: list[dict[str, str]] = []
    for action, key in (
        ("create", "create_elements"),
        ("create", "create_features"),
        ("update", "update_elements"),
        ("update", "update_features"),
        ("delete", "delete_elements"),
        ("delete", "delete_features"),
    ):
        for item in list(diff.get(key) or []):
            if not isinstance(item, Mapping):
                continue
            row = dict(item)
            rows.append(
                {
                    "action": action,
                    "element_id": str(row.get("id") or "unknown"),
                    "type": _candidate_apply_element_type_text(row, preview),
                    "geometry": _candidate_apply_geometry_text(row),
                    "markup_candidate_id": str(
                        row.get("markup_candidate_id") or candidate_id
                    ),
                }
            )
    return rows


def _candidate_apply_preview_evidence_rows(
    preview: Mapping[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in _canonical_evidence_artifact_rows(preview):
        item = dict(row)
        item["kind"] = str(item.get("kind") or "artifact")
        item["artifact_ref"] = str(item.get("artifact_ref") or "")
        item["status"] = str(item.get("status") or "not_checked")
        item["markup_candidate_id"] = str(item.get("markup_candidate_id") or "")
        rows.append(item)
    return rows


def _candidate_apply_element_type_text(
    element: Mapping[str, Any],
    preview: Mapping[str, Any],
) -> str:
    properties = _mapping(element.get("properties"))
    catalog = str(
        element.get("type_catalog_id")
        or properties.get("type_catalog_id")
        or preview.get("type_catalog_id")
        or ""
    ).strip()
    type_id = str(
        element.get("type_id")
        or properties.get("type_id")
        or preview.get("type_id")
        or ""
    ).strip()
    if catalog and type_id:
        return f"{catalog}:{type_id}"
    return type_id or catalog or "none"


def _candidate_apply_preview_details_text(preview: Mapping[str, Any]) -> str:
    blockers = [
        str(item)
        for item in list(preview.get("blockers") or [])
        if str(item or "").strip()
    ]
    duplicates = [
        str(item)
        for item in list(preview.get("duplicate_locations") or [])
        if str(item or "").strip()
    ]
    evidence_refs = [
        dict(item)
        for item in list(preview.get("evidence_refs") or [])
        if isinstance(item, Mapping)
    ]
    diff = _mapping(preview.get("diff"))
    proposed_targets = [
        dict(item)
        for key in (
            "create_elements",
            "create_features",
            "update_elements",
            "update_features",
        )
        for item in list(diff.get(key) or [])
        if isinstance(item, Mapping)
    ]
    evidence_text = (
        ";".join(_candidate_apply_evidence_ref_text(item) for item in evidence_refs)
        or "none"
    )
    markup_ref = _mapping(preview.get("markup_ref"))
    details_text = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}\n"
        "operation={operation}; changed={changed}\n"
        "target={target_kind}:{target_ref}\n"
        "markup_candidate_id={candidate_id}\n"
        "decision_id={decision_id}\n"
        "catalog={catalog}; type={type_id}; cv_mode={cv_mode}\n"
        "geometry={geometry}\n"
        "create={create}; update={update}; delete={delete}\n"
        "blockers={blockers}\n"
        "duplicates={duplicates}\n"
        "markup_ref={markup_ref}\n"
        "evidence_refs={evidence_refs}",
    ).format(
        state=preview.get("state") or "unknown",
        operation=preview.get("apply_operation") or "unknown",
        changed=",".join(
            str(item) for item in list(preview.get("changed_fields") or [])
        )
        or "none",
        target_kind=preview.get("target_kind") or "unknown",
        target_ref=preview.get("target_ref") or "unknown",
        candidate_id=preview.get("markup_candidate_id") or "unknown",
        decision_id=preview.get("decision_id") or "unknown",
        catalog=preview.get("type_catalog_id") or "none",
        type_id=preview.get("type_id") or "none",
        cv_mode=preview.get("cv_mode") or "none",
        geometry=(
            _candidate_apply_geometry_text(proposed_targets[0])
            if proposed_targets
            else "none"
        ),
        create=int(preview.get("create_elements") or 0)
        + int(preview.get("create_features") or 0),
        update=int(preview.get("update_elements") or 0)
        + int(preview.get("update_features") or 0),
        delete=int(preview.get("delete_elements") or 0)
        + int(preview.get("delete_features") or 0),
        blockers=",".join(blockers) or "none",
        duplicates=",".join(duplicates) or "none",
        markup_ref=_candidate_apply_markup_ref_text(markup_ref),
        evidence_refs=evidence_text,
    )
    artifact_text = _candidate_apply_preview_artifact_health_text(preview)
    unsupported_target_text = _candidate_apply_preview_unsupported_target_text(preview)
    error_text = _candidate_apply_preview_error_text(preview)
    return "\n".join(
        item
        for item in (
            details_text,
            unsupported_target_text,
            artifact_text,
            error_text,
        )
        if item
    )


def _candidate_apply_preview_unsupported_target_text(
    preview: Mapping[str, Any],
) -> str:
    target_kind = str(preview.get("unsupported_canonical_target_kind") or "").strip()
    if not target_kind:
        return ""
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "unsupported_canonical_target_kind={target_kind}",
    ).format(target_kind=target_kind)


def _candidate_apply_preview_error_text(preview: Mapping[str, Any]) -> str:
    error = str(preview.get("error") or "").strip()
    if not error:
        return ""
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "error={error}",
    ).format(error=error)


def _candidate_apply_preview_details_with_artifact_text(
    preview: Mapping[str, Any],
    artifact: Mapping[str, Any],
) -> str:
    base_text = _candidate_apply_preview_details_text(preview)
    if not artifact:
        return base_text
    return "\n\n".join(
        (
            base_text,
            _canonical_evidence_selected_artifact_text(artifact),
        )
    )


def _candidate_apply_preview_element_bounds(
    preview: Mapping[str, Any],
) -> dict[str, float]:
    diff = _mapping(preview.get("diff"))
    for key in (
        "create_elements",
        "update_elements",
        "create_features",
        "update_features",
    ):
        for item in list(diff.get(key) or []):
            if not isinstance(item, Mapping):
                continue
            bounds = _candidate_apply_element_bounds(item)
            if bounds:
                return bounds
    return {}


def _candidate_apply_element_bounds(element: Mapping[str, Any]) -> dict[str, float]:
    geometry = element.get("geometry")
    if isinstance(geometry, Mapping):
        feature_bbox = geometry.get("bbox")
        if isinstance(feature_bbox, Mapping):
            x = _float_or_none(feature_bbox.get("x"))
            y = _float_or_none(feature_bbox.get("y"))
            width = _float_or_none(feature_bbox.get("w", feature_bbox.get("width")))
            height = _float_or_none(feature_bbox.get("h", feature_bbox.get("height")))
            if None not in (x, y, width, height):
                return _normalized_bounds(
                    float(x or 0.0),
                    float(y or 0.0),
                    float(x or 0.0) + float(width or 0.0),
                    float(y or 0.0) + float(height or 0.0),
                )
    bbox = element.get("bounding_box")
    if isinstance(bbox, Mapping):
        x1 = _float_or_none(bbox.get("x1", bbox.get("x")))
        y1 = _float_or_none(bbox.get("y1", bbox.get("y")))
        width = _float_or_none(bbox.get("width"))
        height = _float_or_none(bbox.get("height"))
        if None not in (x1, y1, width, height):
            return _normalized_bounds(
                float(x1 or 0.0),
                float(y1 or 0.0),
                float(x1 or 0.0) + float(width or 0.0),
                float(y1 or 0.0) + float(height or 0.0),
            )
    values = {key: _float_or_none(element.get(key)) for key in ("x1", "y1", "x2", "y2")}
    if any(value is None for value in values.values()):
        return {}
    return _normalized_bounds(
        float(values["x1"] or 0.0),
        float(values["y1"] or 0.0),
        float(values["x2"] or 0.0),
        float(values["y2"] or 0.0),
    )


def _candidate_apply_preview_artifact_health_text(
    preview: Mapping[str, Any],
) -> str:
    if "artifact_health" not in preview:
        return ""
    status_counts = _mapping(preview.get("artifact_status_counts"))
    return (
        "artifact_check_state="
        f"{str(preview.get('artifact_check_state') or 'unknown')}; "
        "artifact_health="
        f"{_canonical_evidence_artifact_health_value(preview)}; "
        "artifact_health_reason="
        f"{_canonical_evidence_artifact_health_reason(preview)}; "
        "artifact_issue_total="
        f"{_canonical_evidence_artifact_issue_total(preview)}; "
        "artifact_issue_counts="
        f"{_canonical_evidence_artifact_issue_counts_text(preview)}; "
        "artifact_status_counts="
        f"{_compact_json(status_counts) if status_counts else 'none'}"
    )


def _candidate_apply_markup_ref_text(markup_ref: Mapping[str, Any]) -> str:
    target_kind = str(markup_ref.get("target_kind") or "").strip()
    target_ref = str(markup_ref.get("target_ref") or "").strip()
    if target_kind and target_ref:
        return f"{target_kind}:{target_ref}"
    return target_ref or target_kind or "none"


def _candidate_apply_evidence_ref_text(ref: Mapping[str, Any]) -> str:
    kind = str(ref.get("kind") or "").strip()
    artifact_ref = str(ref.get("artifact_ref") or "").strip()
    candidate_id = str(ref.get("markup_candidate_id") or "").strip()
    parts = [
        item
        for item in (
            f"kind={kind}" if kind else "",
            f"artifact={artifact_ref}" if artifact_ref else "",
            f"candidate={candidate_id}" if candidate_id else "",
        )
        if item
    ]
    return ",".join(parts) or _compact_json(ref)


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


def _canonical_evidence_details_text(summary: Mapping[str, Any]) -> str:
    blockers = [
        str(item)
        for item in list(summary.get("blockers") or [])
        if str(item or "").strip()
    ]
    statuses = [
        dict(item)
        for item in list(summary.get("artifact_statuses") or [])
        if isinstance(item, Mapping)
    ]
    status_text = (
        ";".join(_canonical_evidence_artifact_status_text(item) for item in statuses)
        or "none"
    )
    details_text = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}\n"
        "target={target_kind}:{target_ref}; source={selection_source}\n"
        "candidate={candidate_id}\n"
        "plan={plan_id}; hash_context={hash_context}\n"
        "task_card_hash={task_card_hash}\n"
        "pipeline_spec_hash={pipeline_spec_hash}; hash_schema={hash_schema}\n"
        "catalog={catalog}; type={type_id}; cv_mode={cv_mode}\n"
        "markup_ref={markup_ref}\n"
        "candidate_ref={candidate_ref}\n"
        "markup_refs_ref={markup_refs_ref}\n"
        "source_artifact_ref={source_artifact_ref}\n"
        "evidence_refs={evidence_refs}; missing_artifacts={missing}\n"
        "artifact_status={artifact_status}\n"
        "blockers={blockers}",
    ).format(
        state=summary.get("state") or "unknown",
        target_kind=summary.get("target_kind") or "unknown",
        target_ref=summary.get("target_ref") or "unknown",
        selection_source=summary.get("selection_source") or "unknown",
        candidate_id=summary.get("markup_candidate_id") or "none",
        plan_id=summary.get("plan_id") or "none",
        hash_context=summary.get("hash_context_state") or "missing",
        task_card_hash=summary.get("task_card_hash") or "none",
        pipeline_spec_hash=summary.get("pipeline_spec_hash") or "none",
        hash_schema=summary.get("pipeline_spec_hash_schema") or "none",
        catalog=summary.get("type_catalog_id") or "none",
        type_id=summary.get("type_id") or "none",
        cv_mode=summary.get("cv_mode") or "none",
        markup_ref=_candidate_apply_markup_ref_text(
            _mapping(summary.get("markup_ref"))
        ),
        candidate_ref=_review_target_ref_text(
            _mapping(summary.get("markup_candidate_ref"))
        ),
        markup_refs_ref=summary.get("markup_refs_ref") or "none",
        source_artifact_ref=summary.get("source_artifact_ref") or "none",
        evidence_refs=int(summary.get("evidence_ref_count") or 0),
        missing=int(summary.get("artifact_missing_count") or 0),
        artifact_status=status_text,
        blockers=",".join(blockers) or "none",
    )
    return "\n".join(
        (
            details_text,
            _canonical_evidence_artifact_health_detail_text(summary),
        )
    )


def _canonical_evidence_details_with_artifact_text(
    summary: Mapping[str, Any],
    artifact: Mapping[str, Any],
) -> str:
    base_text = _canonical_evidence_details_text(summary)
    if not artifact:
        return base_text
    return "\n\n".join(
        (
            base_text,
            _canonical_evidence_selected_artifact_text(artifact),
        )
    )


def _canonical_evidence_artifact_preview_pixmap(
    artifact: Mapping[str, Any],
    *,
    element_bounds: Mapping[str, Any] | None = None,
) -> QPixmap | None:
    if str(artifact.get("status") or "").strip() != "present":
        return None
    metadata = _mapping(artifact.get("metadata"))
    if str(metadata.get("preview_kind") or "").strip() != "image":
        return None
    resolved_path = str(artifact.get("resolved_path") or "").strip()
    if not resolved_path:
        return None
    pixmap = QPixmap(resolved_path)
    if pixmap.isNull():
        return None
    scaled = pixmap.scaled(
        _EVIDENCE_IMAGE_PREVIEW_MAX_WIDTH,
        _EVIDENCE_IMAGE_PREVIEW_MAX_HEIGHT,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return _canonical_evidence_overlay_bounds(scaled, artifact, element_bounds)


def _canonical_evidence_overlay_bounds(
    pixmap: QPixmap,
    artifact: Mapping[str, Any],
    element_bounds: Mapping[str, Any] | None,
) -> QPixmap:
    rect = _canonical_evidence_scaled_bounds_rect(
        pixmap,
        artifact,
        element_bounds,
    )
    if rect is None:
        return pixmap
    painted = QPixmap(pixmap)
    painter = QPainter(painted)
    try:
        pen = QPen(QColor(_EVIDENCE_IMAGE_PREVIEW_BOUNDS_COLOR))
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawRect(*rect)
    finally:
        painter.end()
    return painted


def _canonical_evidence_scaled_bounds_rect(
    pixmap: QPixmap,
    artifact: Mapping[str, Any],
    element_bounds: Mapping[str, Any] | None,
) -> tuple[int, int, int, int] | None:
    bounds = _mapping(element_bounds)
    if not bounds:
        return None
    metadata = _mapping(artifact.get("metadata"))
    image_width = _float_or_none(metadata.get("image_width"))
    image_height = _float_or_none(metadata.get("image_height"))
    if not image_width or not image_height or image_width <= 0 or image_height <= 0:
        return None
    x1 = _float_or_none(bounds.get("x1"))
    y1 = _float_or_none(bounds.get("y1"))
    x2 = _float_or_none(bounds.get("x2"))
    y2 = _float_or_none(bounds.get("y2"))
    if None in (x1, y1, x2, y2):
        return None
    left = max(0.0, min(float(x1), image_width))
    top = max(0.0, min(float(y1), image_height))
    right = max(0.0, min(float(x2), image_width))
    bottom = max(0.0, min(float(y2), image_height))
    if right <= left or bottom <= top:
        return None
    scale_x = pixmap.width() / image_width
    scale_y = pixmap.height() / image_height
    px_left = max(0, min(pixmap.width() - 1, round(left * scale_x)))
    px_top = max(0, min(pixmap.height() - 1, round(top * scale_y)))
    px_right = max(0, min(pixmap.width() - 1, round(right * scale_x) - 1))
    px_bottom = max(0, min(pixmap.height() - 1, round(bottom * scale_y) - 1))
    if px_right <= px_left or px_bottom <= px_top:
        return None
    return (
        int(px_left),
        int(px_top),
        int(px_right - px_left),
        int(px_bottom - px_top),
    )


def _canonical_evidence_artifact_preview_text(
    artifact: Mapping[str, Any],
) -> str:
    if not artifact:
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No visual preview for selected artifact",
        )
    status = str(artifact.get("status") or "unknown").strip()
    metadata = _mapping(artifact.get("metadata"))
    preview_kind = str(metadata.get("preview_kind") or "none").strip()
    if status != "present":
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "No visual preview: artifact status={status}",
        ).format(status=status or "unknown")
    if preview_kind == "image_error":
        return QCoreApplication.translate(
            "IndustrialCvWorkspace",
            "Image preview unavailable: {reason}",
        ).format(reason=str(metadata.get("preview_error") or "unknown"))
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "No visual preview for selected artifact: {kind}",
    ).format(kind=preview_kind or "none")


def _canonical_evidence_selected_artifact_text(
    artifact: Mapping[str, Any],
) -> str:
    return QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "selected_artifact={kind}\n"
        "status={status}; exists={exists}\n"
        "artifact_ref={artifact_ref}\n"
        "resolved_path={resolved_path}\n"
        "metadata={metadata}\n"
        "candidate={candidate_id}; decision={decision_id}",
    ).format(
        kind=artifact.get("kind") or "artifact",
        status=artifact.get("status") or "unknown",
        exists=artifact.get("exists"),
        artifact_ref=artifact.get("artifact_ref") or "none",
        resolved_path=artifact.get("resolved_path") or "none",
        metadata=_compact_json(_mapping(artifact.get("metadata"))),
        candidate_id=artifact.get("markup_candidate_id") or "none",
        decision_id=artifact.get("decision_id") or "none",
    )


def _canonical_evidence_package_text(summary: Mapping[str, Any]) -> str:
    blockers = [
        str(item)
        for item in list(summary.get("blockers") or [])
        if str(item or "").strip()
    ]
    rows = _canonical_evidence_artifact_rows(summary)
    total = len(rows)
    present = len([item for item in rows if item.get("status") == "present"])
    missing = len([item for item in rows if item.get("status") == "missing"])
    not_checked = len([item for item in rows if item.get("status") == "not_checked"])
    package_text = QCoreApplication.translate(
        "IndustrialCvWorkspace",
        "state={state}; target={target_kind}:{target_ref}; candidate={candidate_id}; "
        "run={run_id}; plan={plan_id}; hash_context={hash_context}; "
        "package={package_ref}; source={source_ref}; "
        "artifacts={present}/{total} present; missing={missing}; "
        "not_checked={not_checked}; metadata={metadata_previews}; "
        "preview_errors={preview_errors}; preview_skipped={preview_skipped}; "
        "blockers={blockers}",
    ).format(
        state=summary.get("state") or "unknown",
        target_kind=summary.get("target_kind") or "unknown",
        target_ref=summary.get("target_ref") or "unknown",
        candidate_id=summary.get("markup_candidate_id") or "none",
        run_id=summary.get("run_id") or "none",
        plan_id=summary.get("plan_id") or "none",
        hash_context=summary.get("hash_context_state") or "missing",
        package_ref=summary.get("markup_refs_ref") or "none",
        source_ref=summary.get("source_artifact_ref") or "none",
        present=present,
        total=total,
        missing=missing,
        not_checked=not_checked,
        metadata_previews=int(summary.get("artifact_metadata_preview_count") or 0),
        preview_errors=int(summary.get("artifact_preview_error_count") or 0),
        preview_skipped=int(summary.get("artifact_preview_skipped_count") or 0),
        blockers=",".join(blockers) or "none",
    )
    return "; ".join(
        (
            package_text,
            _canonical_evidence_artifact_health_package_text(summary),
        )
    )


def _canonical_evidence_artifact_health_package_text(
    summary: Mapping[str, Any],
) -> str:
    return (
        f"health={_canonical_evidence_artifact_health_value(summary)}; "
        f"reason={_canonical_evidence_artifact_health_reason(summary)}; "
        f"issues={_canonical_evidence_artifact_issue_total(summary)}"
    )


def _canonical_evidence_artifact_health_detail_text(
    summary: Mapping[str, Any],
) -> str:
    return (
        "artifact_health="
        f"{_canonical_evidence_artifact_health_value(summary)}; "
        "artifact_health_reason="
        f"{_canonical_evidence_artifact_health_reason(summary)}; "
        "artifact_issue_total="
        f"{_canonical_evidence_artifact_issue_total(summary)}; "
        "artifact_issue_counts="
        f"{_canonical_evidence_artifact_issue_counts_text(summary)}"
    )


def _canonical_evidence_artifact_health_value(summary: Mapping[str, Any]) -> str:
    value = str(summary.get("artifact_health") or "").strip()
    return value or "unknown"


def _canonical_evidence_artifact_health_reason(summary: Mapping[str, Any]) -> str:
    value = str(summary.get("artifact_health_reason") or "").strip()
    return value or "unknown"


def _canonical_evidence_artifact_issue_total(summary: Mapping[str, Any]) -> int:
    return _canonical_evidence_non_negative_int(summary.get("artifact_issue_total"))


def _canonical_evidence_non_negative_int(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _canonical_evidence_artifact_issue_counts_text(
    summary: Mapping[str, Any],
) -> str:
    issue_counts: dict[str, int] = {}
    for key, value in _mapping(summary.get("artifact_issue_counts")).items():
        issue_name = str(key or "").strip()
        issue_count = _canonical_evidence_non_negative_int(value)
        if issue_name and issue_count > 0:
            issue_counts[issue_name] = issue_count
    return _compact_json(issue_counts) if issue_counts else "none"


def _canonical_evidence_artifact_rows(
    summary: Mapping[str, Any],
) -> list[dict[str, Any]]:
    rows = [
        dict(item)
        for item in list(summary.get("artifact_statuses") or [])
        if isinstance(item, Mapping)
    ]
    if rows:
        return rows
    return [
        {
            "kind": str(item.get("kind") or "artifact"),
            "artifact_ref": str(item.get("artifact_ref") or ""),
            "status": "not_checked",
            "markup_candidate_id": str(item.get("markup_candidate_id") or ""),
        }
        for item in list(summary.get("evidence_refs") or [])
        if isinstance(item, Mapping)
    ]


def _canonical_evidence_artifact_status_text(status: Mapping[str, Any]) -> str:
    kind = str(status.get("kind") or "artifact").strip()
    artifact_ref = str(status.get("artifact_ref") or "none").strip()
    state = str(status.get("status") or "unknown").strip()
    return f"{kind}:{state}:{artifact_ref}"


def _candidate_apply_geometry_text(element: Mapping[str, Any]) -> str:
    feature_geometry = element.get("geometry")
    if isinstance(feature_geometry, Mapping):
        feature_bbox = feature_geometry.get("bbox")
        if isinstance(feature_bbox, Mapping):
            x = feature_bbox.get("x")
            y = feature_bbox.get("y")
            width = feature_bbox.get("w", feature_bbox.get("width"))
            height = feature_bbox.get("h", feature_bbox.get("height"))
            if None not in (x, y, width, height):
                try:
                    return (
                        f"{int(x)},{int(y)},"
                        f"{int(x) + int(width)},{int(y) + int(height)}"
                    )
                except (TypeError, ValueError):
                    return _compact_json(feature_bbox)
    bbox = element.get("bounding_box")
    if isinstance(bbox, Mapping):
        x1 = bbox.get("x1", bbox.get("x"))
        y1 = bbox.get("y1", bbox.get("y"))
        width = bbox.get("width", bbox.get("w"))
        height = bbox.get("height", bbox.get("h"))
        if None not in (x1, y1, width, height):
            try:
                x2 = int(x1) + int(width)
                y2 = int(y1) + int(height)
                return f"{int(x1)},{int(y1)},{x2},{y2}"
            except (TypeError, ValueError):
                return _compact_json(bbox)
    values = [
        str(element.get(key)).strip()
        for key in ("x1", "y1", "x2", "y2")
        if element.get(key) is not None
    ]
    if len(values) == 4 and all(values):
        return ",".join(values)
    geometry = element.get("geometry_data")
    if isinstance(geometry, Mapping):
        return _compact_json(geometry)
    return "unknown"
