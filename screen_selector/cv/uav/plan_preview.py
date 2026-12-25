from __future__ import annotations

import json
from typing import Any, Mapping, Protocol

import numpy as np

from .geometry import normalized_bounds, to_mapping


class UavImageResolver(Protocol):
    def __call__(self, source_ref: str) -> np.ndarray | None: ...


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def build_uav_plan_dry_run_source_preview(
    image_resolver: UavImageResolver,
    dry_run: Mapping[str, Any],
    *,
    selected_candidate_id: str,
) -> dict[str, Any]:
    if not dry_run:
        return {}
    candidates = [
        dict(item)
        for item in list(dry_run.get("candidates") or [])
        if isinstance(item, Mapping)
    ]
    candidate = next(
        (
            item
            for item in candidates
            if str(item.get("markup_candidate_id") or "").strip()
            == selected_candidate_id
        ),
        candidates[0] if candidates else {},
    )
    plan = _mapping(dry_run.get("plan"))
    actions = [
        dict(item)
        for item in list(plan.get("actions") or [])
        if isinstance(item, Mapping)
    ]
    action_id = str(candidate.get("action_id") or "").strip()
    action = next(
        (
            item
            for item in actions
            if str(item.get("action_id") or "").strip() == action_id
        ),
        actions[0] if not candidate and len(actions) == 1 else {},
    )
    # frame_id is provenance, not a bundle key. An existing candidate must
    # resolve through its action; only an empty result may use the sole action.
    source_ref = str(action.get("source_ref") or "").strip()
    image = image_resolver(source_ref) if source_ref else None
    geometry = _mapping(candidate.get("geometry"))
    candidate_bounds = _geometry_bounds(geometry)
    roi_bounds = normalized_bounds(action.get("roi"))
    blockers: list[str] = []
    if not source_ref:
        blockers.append("source_ref_missing")
    elif image is None:
        blockers.append("source_frame_missing")
    candidate_id = str(candidate.get("markup_candidate_id") or "").strip()
    if candidate_id and not candidate_bounds:
        blockers.append("candidate_geometry_missing")
    return {
        "available": image is not None,
        "state": "blocked" if image is None else "ready",
        "candidate_id": candidate_id,
        "evidence_kind": str(candidate.get("evidence_kind") or ""),
        "type_id": str(candidate.get("type_id") or ""),
        "action_id": str(action.get("action_id") or ""),
        "source_ref": source_ref,
        "source_shape": list(image.shape) if image is not None else [],
        "candidate_bounds": candidate_bounds,
        "roi_bounds": roi_bounds,
        "overlay_available": bool(candidate_bounds),
        "blockers": blockers,
    }


def build_uav_plan_dry_run_temporal_preview(
    image_resolver: UavImageResolver,
    dry_run: Mapping[str, Any],
    *,
    selected_candidate_id: str,
) -> dict[str, Any]:
    contract = _mapping(dry_run.get("temporal_preview"))
    if not contract.get("available"):
        return {}
    reference_ref = str(contract.get("reference_frame_ref") or "").strip()
    current_ref = str(contract.get("current_frame_ref") or "").strip()
    current_preview = build_uav_plan_dry_run_source_preview(
        image_resolver,
        dry_run,
        selected_candidate_id=selected_candidate_id,
    )
    current_preview["source_ref"] = current_ref
    current_image = image_resolver(current_ref) if current_ref else None
    current_preview["available"] = current_image is not None
    current_preview["source_shape"] = (
        list(current_image.shape) if current_image is not None else []
    )
    current_blockers = [
        str(item)
        for item in list(current_preview.get("blockers") or [])
        if str(item) not in {"source_ref_missing", "source_frame_missing"}
    ]
    if not current_ref:
        current_blockers.append("source_ref_missing")
    elif current_image is None:
        current_blockers.append("source_frame_missing")
    current_preview["blockers"] = current_blockers
    current_preview["state"] = "blocked" if current_blockers else "ready"

    reference_image = image_resolver(reference_ref) if reference_ref else None
    reference_blockers = []
    if not reference_ref:
        reference_blockers.append("source_ref_missing")
    elif reference_image is None:
        reference_blockers.append("source_frame_missing")
    reference_preview = {
        "available": reference_image is not None,
        "state": "blocked" if reference_blockers else "ready",
        "candidate_id": "",
        "evidence_kind": "temporal_reference",
        "type_id": "REFERENCE_FRAME",
        "action_id": str(current_preview.get("action_id") or ""),
        "source_ref": reference_ref,
        "source_shape": (
            list(reference_image.shape) if reference_image is not None else []
        ),
        "candidate_bounds": {},
        "roi_bounds": _mapping(current_preview.get("roi_bounds")),
        "overlay_available": False,
        "blockers": reference_blockers,
    }
    blockers = [
        *(f"reference:{item}" for item in reference_blockers),
        *(f"current:{item}" for item in current_blockers),
    ]
    return {
        "available": True,
        "kind": "frame_pair",
        "state": "blocked" if blockers else str(contract.get("state") or "ready"),
        "reference_frame_ref": reference_ref,
        "current_frame_ref": current_ref,
        "reference_timestamp_ms": contract.get("reference_timestamp_ms"),
        "current_timestamp_ms": contract.get("current_timestamp_ms"),
        "delta_ms": contract.get("delta_ms"),
        "change_candidate_count": int(contract.get("change_candidate_count") or 0),
        "reference_preview": reference_preview,
        "current_preview": current_preview,
        "blockers": blockers,
        "review_authority": False,
        "apply_authority": False,
    }


def _geometry_bounds(value: Mapping[str, Any]) -> dict[str, float]:
    bbox = value.get("bbox")
    if value.get("schema_version") == "screph.geometry.v1":
        from screen_selector.selector.domain.geometry import GeometryV1

        bounds = GeometryV1.from_payload(value).bounds
        return {
            "x": bounds.left,
            "y": bounds.top,
            "width": bounds.width,
            "height": bounds.height,
        }
    return normalized_bounds(bbox)


def build_uav_plan_dry_run_diff(
    active_plan: object,
    dry_run: Mapping[str, Any],
) -> dict[str, Any]:
    proposed = _mapping(dry_run.get("plan"))
    if not proposed:
        return {"available": False, "state": "missing", "rows": []}
    active = to_mapping(active_plan)
    rows = _uav_plan_diff_rows(active, proposed)
    state = "create" if not active else "replace" if rows else "unchanged"
    return {
        "available": True,
        "state": state,
        "active_plan_id": str(active.get("plan_id") or ""),
        "proposed_plan_id": str(proposed.get("plan_id") or ""),
        "active_action_count": len(list(active.get("actions") or [])),
        "proposed_action_count": len(list(proposed.get("actions") or [])),
        "parameter_change_count": len(rows),
        "rows": rows[:24],
        "rows_truncated": len(rows) > 24,
    }


def _uav_plan_diff_rows(
    active: Mapping[str, Any],
    proposed: Mapping[str, Any],
) -> list[dict[str, str]]:
    before = _uav_plan_diff_values(active)
    after = _uav_plan_diff_values(proposed)
    rows = []
    for path in sorted(set(before) | set(after)):
        before_value = before.get(path, "")
        after_value = after.get(path, "")
        if before_value == after_value:
            continue
        rows.append(
            {
                "path": path,
                "before": before_value,
                "after": after_value,
            }
        )
    return rows


def _uav_plan_diff_values(plan: Mapping[str, Any]) -> dict[str, str]:
    if not plan:
        return {}
    values = {
        "plan.cv_mode": _bounded_diff_value(plan.get("cv_mode")),
        "plan.mission_id": _bounded_diff_value(plan.get("mission_id")),
    }
    source = _mapping(plan.get("source_bundle"))
    for key in ("source_id", "source_kind", "frame_index_ref"):
        values[f"source.{key}"] = _bounded_diff_value(source.get(key))
    metadata = _mapping(plan.get("metadata"))
    values["metadata.preset_id"] = _bounded_diff_value(metadata.get("preset_id"))
    for action_index, raw_action in enumerate(list(plan.get("actions") or [])):
        if not isinstance(raw_action, Mapping):
            continue
        action = dict(raw_action)
        prefix = f"action[{action_index}]"
        for key in ("action_id", "action_type", "source_ref", "roi", "params"):
            values[f"{prefix}.{key}"] = _bounded_diff_value(action.get(key))
        for step_index, raw_step in enumerate(list(action.get("steps") or [])):
            if not isinstance(raw_step, Mapping):
                continue
            step = dict(raw_step)
            step_prefix = f"{prefix}.step[{step_index}]"
            for key in ("step_id", "step_type", "enabled", "params"):
                values[f"{step_prefix}.{key}"] = _bounded_diff_value(step.get(key))
    return values


def _bounded_diff_value(value: object) -> str:
    try:
        text = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= 160 else f"{text[:157]}..."
