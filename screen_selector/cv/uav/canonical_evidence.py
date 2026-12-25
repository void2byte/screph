from __future__ import annotations

import logging
import math
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from .geometry import (
    normalized_bounds as _normalized_bounds,
    to_mapping as _to_mapping,
)

from screen_selector.cv.app_mode import AppMode

logger = logging.getLogger(__name__)


def _current_uav_inputs(panel: object) -> object:
    source_import = getattr(panel, "uav_cv_source_import", None) or getattr(
        panel, "uav_source_import", None
    )
    return (
        getattr(panel, "uav_cv_input_bundle", None)
        or getattr(panel, "uav_input_bundle", None)
        or getattr(source_import, "inputs", None)
    )


def _promotion_preview_canvas(panel: object) -> object | None:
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
    return None


def _current_uav_plan(panel: object) -> object:
    return getattr(panel, "uav_cv_plan", None) or getattr(panel, "uav_plan", None)


def _selected_uav_markup_element_id(panel: object) -> str:
    explicit = str(
        getattr(panel, "uav_cv_selected_markup_element_id", None)
        or getattr(panel, "uav_selected_markup_element_id", None)
        or ""
    ).strip()
    if explicit:
        return explicit
    canvas = _promotion_preview_canvas(panel)
    subject = getattr(canvas, "selection_subject", None)
    return str(getattr(subject, "id", "") or "").strip()


def _selected_uav_markup_target(panel: object) -> tuple[str, str]:
    explicit_group = str(
        getattr(panel, "uav_cv_selected_markup_group_id", None)
        or getattr(panel, "uav_selected_markup_group_id", None)
        or ""
    ).strip()
    if explicit_group:
        return "group", explicit_group
    explicit_feature = str(
        getattr(panel, "uav_cv_selected_markup_feature_id", None)
        or getattr(panel, "uav_selected_markup_feature_id", None)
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
    element_id = _selected_uav_markup_element_id(panel)
    return ("element", element_id) if element_id else ("", "")


def _lookup_uav_canvas_target(
    panel: object,
    *,
    target_kind: str,
    target_ref: str,
) -> object | None:
    canvas = _promotion_preview_canvas(panel)
    if canvas is None:
        return None
    if target_kind == "element":
        for owner in (
            canvas,
            getattr(canvas, "element_controller", None),
            getattr(canvas, "graph_manager", None),
        ):
            if owner is None:
                continue
            getter = getattr(owner, "get_element_by_id", None)
            if callable(getter):
                target = getter(target_ref)
                if target is not None:
                    return target
            for attr in ("elements_cache", "elements_data", "elements"):
                mapping = getattr(owner, attr, None)
                if isinstance(mapping, Mapping) and target_ref in mapping:
                    return mapping[target_ref]
        return None
    if target_kind == "group":
        for attr in ("markup_groups_map", "markup_groups_cache"):
            mapping = getattr(canvas, attr, None)
            if isinstance(mapping, Mapping) and target_ref in mapping:
                return mapping[target_ref]
    elif target_kind == "feature":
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


def _uav_canonical_markup_evidence_summary(
    panel: object,
    *,
    promotion_summary: Mapping[str, Any],
) -> dict[str, Any]:
    target_kind, target_ref = _selected_uav_markup_target(panel)
    selection_source = "selection"
    if not target_ref:
        target_kind = str(promotion_summary.get("target_kind") or "").strip()
        target_ref = str(promotion_summary.get("target_ref") or "").strip()
        selection_source = "latest_apply"
    if not target_ref:
        return {
            "available": False,
            "state": "missing",
            "blockers": ["target_ref_missing"],
        }
    target = _lookup_uav_canvas_target(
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
            "selection_source": selection_source,
            "blockers": ["target_missing"],
            "artifact_statuses": [],
            "source_preview": {},
        }

    properties = _uav_canonical_target_properties(target)
    markup_ref = _mapping(properties.get("markup_ref"))
    candidate_ref = _mapping(properties.get("markup_candidate_ref"))
    evidence_refs = _uav_evidence_refs(properties)
    markup_refs_ref = str(
        properties.get("markup_refs_ref") or properties.get("mode_package_ref") or ""
    ).strip()
    artifact_statuses = [
        _uav_evidence_artifact_status(
            panel,
            item,
            markup_refs_ref=markup_refs_ref,
        )
        for item in evidence_refs
    ]
    status_counts: dict[str, int] = {}
    for item in artifact_statuses:
        status = str(item.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    issue_counts = {
        key: count
        for key, count in {
            "missing": int(status_counts.get("missing") or 0),
            "invalid_ref": int(status_counts.get("invalid_ref") or 0),
            "unreadable": int(status_counts.get("unreadable") or 0),
        }.items()
        if count
    }
    artifact_health, artifact_health_reason = _uav_evidence_artifact_health(
        status_counts
    )
    geometry = _mapping(properties.get("geometry"))
    frame_id = str(properties.get("frame_id") or "").strip()
    action_id = str(properties.get("action_id") or "").strip()
    source_preview = _uav_canonical_source_preview(
        panel,
        target=target,
        properties=properties,
        frame_id=frame_id,
        action_id=action_id,
    )
    cv_mode = str(properties.get("cv_mode") or "").strip()
    type_catalog_id = str(
        getattr(target, "type_catalog_id", "")
        or properties.get("type_catalog_id")
        or ""
    ).strip()
    blockers: list[str] = []
    if cv_mode != AppMode.UAV.value:
        blockers.append("cv_mode_mismatch")
    if type_catalog_id != "uav":
        blockers.append("type_catalog_mismatch")
    if not markup_ref:
        blockers.append("markup_ref_missing")
    if not evidence_refs:
        blockers.append("evidence_refs_missing")
    if status_counts.get("invalid_ref"):
        blockers.append("artifact_invalid_ref")
    if status_counts.get("missing"):
        blockers.append("artifact_missing")
    if not source_preview.get("available"):
        blockers.append("source_preview_unavailable")
    state = (
        "unlinked"
        if {"markup_ref_missing", "evidence_refs_missing"}.intersection(blockers)
        else "degraded" if blockers else "linked"
    )
    review = _mapping(properties.get("review"))
    return {
        "available": True,
        "state": state,
        "target_kind": target_kind,
        "target_ref": target_ref,
        "element_id": target_ref if target_kind == "element" else "",
        "feature_id": target_ref if target_kind == "feature" else "",
        "selection_source": selection_source,
        "cv_mode": cv_mode,
        "type_namespace": str(
            getattr(target, "type_namespace", "")
            or properties.get("type_namespace")
            or ""
        ),
        "type_catalog_id": type_catalog_id,
        "type_id": str(
            getattr(target, "type_id", "") or properties.get("type_id") or ""
        ),
        "markup_ref": dict(markup_ref),
        "markup_candidate_ref": dict(candidate_ref),
        "markup_candidate_id": str(properties.get("markup_candidate_id") or ""),
        "run_id": str(properties.get("run_id") or ""),
        "action_id": action_id,
        "frame_id": frame_id,
        "evidence_kind": str(properties.get("evidence_kind") or ""),
        "evidence_id": str(properties.get("evidence_id") or ""),
        "decision_id": str(review.get("decision_id") or ""),
        "geometry_space": str(geometry.get("space") or ""),
        "canonical_bounds": _uav_canonical_target_bounds(target),
        "markup_refs_ref": markup_refs_ref,
        "evidence_refs": evidence_refs,
        "evidence_ref_count": len(evidence_refs),
        "artifact_statuses": artifact_statuses,
        "artifact_status_counts": status_counts,
        "artifact_missing_count": int(status_counts.get("missing") or 0),
        "artifact_invalid_ref_count": int(status_counts.get("invalid_ref") or 0),
        "artifact_issue_counts": issue_counts,
        "artifact_issue_total": sum(issue_counts.values()),
        "artifact_health": artifact_health,
        "artifact_health_reason": artifact_health_reason,
        "source_preview": source_preview,
        "blockers": blockers,
    }


def _uav_canonical_target_properties(target: object) -> dict[str, Any]:
    if isinstance(target, Mapping):
        value = target.get("properties")
    else:
        value = getattr(target, "properties", None)
    return dict(value) if isinstance(value, Mapping) else {}


def _uav_evidence_refs(properties: Mapping[str, Any]) -> list[dict[str, Any]]:
    value = properties.get("evidence_refs")
    if isinstance(value, Mapping):
        return [dict(value)]
    return [dict(item) for item in list(value or []) if isinstance(item, Mapping)]


def _uav_canonical_source_preview(
    panel: object,
    *,
    target: object,
    properties: Mapping[str, Any],
    frame_id: str,
    action_id: str,
) -> dict[str, Any]:
    candidate_bounds = _uav_canonical_target_bounds(target)
    source_ref = ""
    roi_bounds: dict[str, float] = {}
    blockers: list[str] = []
    if not frame_id:
        blockers.append("frame_id_missing")
    else:
        try:
            source_ref, roi_bounds, source_blockers = _uav_recorded_preview_source(
                panel, properties=properties, frame_id=frame_id, action_id=action_id
            )
            blockers.extend(source_blockers)
        except Exception:
            logger.exception("uav_workspace.canonical_evidence_source_lookup_failed")
            blockers.append("source_frame_lookup_failed")
    if not candidate_bounds or not all(
        math.isfinite(v) for v in candidate_bounds.values()
    ):
        blockers.append("canonical_geometry_missing")
    return {
        "available": not blockers,
        "state": "ready" if not blockers else "degraded",
        "candidate_id": str(properties.get("markup_candidate_id") or ""),
        # The shared preview widget resolves any nonempty source_ref, even
        # when available=False. Never hand it an unverified image or overlay.
        "source_ref": source_ref if not blockers else "",
        "type_id": str(
            getattr(target, "type_id", "") or properties.get("type_id") or ""
        ),
        "evidence_kind": str(properties.get("evidence_kind") or ""),
        "candidate_bounds": candidate_bounds if not blockers else {},
        "roi_bounds": roi_bounds if not blockers else {},
        "overlay_available": not blockers,
        "blockers": blockers,
    }


def _uav_canonical_target_bounds(target: object) -> dict[str, float]:
    try:
        x1 = float(getattr(target, "x1"))
        y1 = float(getattr(target, "y1"))
        x2 = float(getattr(target, "x2"))
        y2 = float(getattr(target, "y2"))
    except (AttributeError, TypeError, ValueError):
        geometry = getattr(target, "geometry", None)
        bbox = getattr(geometry, "bbox", None)
        if not isinstance(bbox, Mapping):
            return {}
        return _normalized_bounds(
            {
                "x": bbox.get("x", 0.0),
                "y": bbox.get("y", 0.0),
                "width": bbox.get("w", bbox.get("width", 0.0)),
                "height": bbox.get("h", bbox.get("height", 0.0)),
            }
        )
    return _normalized_bounds({"x": x1, "y": y1, "width": x2 - x1, "height": y2 - y1})


def _uav_recorded_preview_source(
    panel: object,
    *,
    properties: Mapping[str, Any],
    frame_id: str,
    action_id: str,
) -> tuple[str, dict[str, float], list[str]]:
    from .domain.sources import UavInputBundle

    # Use the loaded run named by the canonical target, never the current plan.
    run = _to_mapping(
        getattr(panel, "uav_cv_run", None) or getattr(panel, "uav_run", None)
    )
    run_id = str(properties.get("run_id") or "").strip()
    if not run_id or run_id != str(run.get("run_id") or ""):
        return "", {}, ["source_run_mismatch"]
    output = _mapping(_mapping(run.get("outputs")).get(action_id))
    if not action_id or not output:
        return "", {}, ["source_action_missing"]
    source = _mapping(output.get("source"))
    source_ref = str(source.get("source_ref") or "").strip()
    if not source_ref or not source.get("content_hash"):
        return "", {}, ["source_provenance_missing"]
    if frame_id != source.get("frame_id"):
        return "", {}, ["source_frame_identity_mismatch"]
    inputs = _current_uav_inputs(panel)
    if inputs is None:
        return "", {}, ["source_frame_missing"]
    if not isinstance(inputs, UavInputBundle):
        raise TypeError("UAV preview inputs must be a UavInputBundle.")
    frame = inputs.get(source_ref)
    if frame is None:
        return "", {}, ["source_frame_missing"]
    actual = frame.provenance()
    if source.get("content_hash") != actual["content_hash"]:
        return "", {}, ["source_content_mismatch"]
    # Moving a source may change paths/metadata, not frame/time or pixels.
    if any(
        source.get(key) != actual[key]
        for key in (
            "source_ref", "frame_id", "frame_index", "timestamp_ms", "shape", "dtype"
        )
    ):
        return "", {}, ["source_frame_identity_mismatch"]
    try:
        roi_bounds = _uav_recorded_roi_bounds(output, source_shape=actual["shape"])
    except ValueError:
        return "", {}, ["source_roi_invalid"]
    return source_ref, roi_bounds, []


def _uav_recorded_roi_bounds(
    output: Mapping[str, Any], *, source_shape: list[int]
) -> dict[str, float]:
    uav = _mapping(_mapping(output.get("data")).get("uav"))
    preprocessing = uav.get("preprocessing", {})
    if not uav or not isinstance(preprocessing, Mapping):
        raise ValueError("UAV recorded preprocessing is unavailable.")
    if "roi" not in preprocessing:
        return {}
    roi = _mapping(preprocessing["roi"])
    bounds = _normalized_bounds(roi)
    if (
        not {"x", "y", "width", "height"}.issubset(roi)
        or not bounds
        or not all(math.isfinite(v) for v in bounds.values())
        or roi.get("space") != "frame_px"
        or roi.get("source_shape") != source_shape
    ):
        raise ValueError("UAV recorded ROI has no valid source-frame geometry.")
    height, width = source_shape
    if (
        bounds["x"] < 0
        or bounds["y"] < 0
        or bounds["x"] + bounds["width"] > width
        or bounds["y"] + bounds["height"] > height
    ):
        raise ValueError("UAV recorded ROI is outside its source frame.")
    return bounds


def _uav_evidence_artifact_status(
    panel: object,
    ref: Mapping[str, Any],
    *,
    markup_refs_ref: str,
) -> dict[str, Any]:
    raw_ref = str(ref.get("artifact_ref") or "").strip()
    kind = str(ref.get("kind") or "artifact").strip() or "artifact"
    status = "no_artifact_ref"
    metadata: dict[str, Any] = {}
    artifact_ref = raw_ref
    if raw_ref:
        try:
            artifact_ref = _uav_root_relative_artifact_ref(
                panel,
                raw_ref,
                markup_refs_ref=markup_refs_ref,
            )
        except ValueError:
            status = "invalid_ref"
            metadata = {"suffix": Path(raw_ref).suffix.lower()}
        else:
            root = _uav_evidence_store_root(panel)
            if root is None:
                status = "not_checked"
            else:
                path = (root / artifact_ref).resolve()
                try:
                    path.relative_to(root)
                except ValueError:
                    status = "invalid_ref"
                else:
                    status = "present" if path.is_file() else "missing"
                    metadata = {"suffix": path.suffix.lower()}
                    if status == "present":
                        try:
                            metadata["byte_size"] = int(path.stat().st_size)
                        except OSError:
                            status = "unreadable"
    return {
        "kind": kind,
        "artifact_ref": artifact_ref,
        "status": status,
        "metadata": metadata,
        "markup_candidate_id": str(ref.get("markup_candidate_id") or ""),
        "decision_id": str(ref.get("decision_id") or ""),
    }


def _uav_root_relative_artifact_ref(
    panel: object,
    artifact_ref: str,
    *,
    markup_refs_ref: str,
) -> str:
    normalized = str(artifact_ref or "").replace("\\", "/").strip()
    posix = PurePosixPath(normalized)
    if (
        not normalized
        or posix.is_absolute()
        or Path(normalized).is_absolute()
        or any(part == ".." for part in posix.parts)
        or any(":" in part for part in posix.parts)
    ):
        raise ValueError("UAV evidence artifact ref must stay inside the store root.")
    if len(posix.parts) >= 2 and posix.parts[0] == "runs":
        return posix.as_posix()
    run_ref = str(
        _mapping(getattr(panel, "uav_cv_stored_run", None)).get("run_ref") or ""
    ).strip()
    if run_ref:
        return (PurePosixPath(run_ref).parent / posix).as_posix()
    markup_posix = PurePosixPath(str(markup_refs_ref or "").replace("\\", "/"))
    if len(markup_posix.parts) >= 3 and markup_posix.parts[0] == "runs":
        return (markup_posix.parent.parent / posix).as_posix()
    return posix.as_posix()


def _uav_evidence_store_root(panel: object) -> Path | None:
    value = getattr(panel, "uav_cv_store_root", None) or getattr(
        panel,
        "uav_store_root",
        None,
    )
    return Path(value).resolve() if value else None


def _uav_evidence_artifact_health(
    status_counts: Mapping[str, int],
) -> tuple[str, str]:
    if status_counts.get("invalid_ref"):
        return "blocked", "invalid_ref"
    if status_counts.get("missing") or status_counts.get("unreadable"):
        return "blocked", "missing"
    checked = int(status_counts.get("present") or 0)
    if checked and checked == sum(int(value) for value in status_counts.values()):
        return "ok", "none"
    if status_counts.get("not_checked"):
        return "warning", "store_unavailable"
    return "warning", "no_artifacts"


def _uav_source_image(panel: object, source_ref: str):
    from screen_selector.cv.uav.domain.sources import UavInputBundle

    inputs = _current_uav_inputs(panel)
    if inputs is None:
        return None
    if not isinstance(inputs, UavInputBundle):
        raise TypeError("UAV preview inputs must be a UavInputBundle.")
    frame = inputs.get(source_ref)
    return frame.image if frame is not None else None


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}
