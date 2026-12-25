from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .domain.plans import GroundRobotCvPlan
from .domain.review import GroundRoboticsReviewDecision
from .domain.runs import GroundRoboticsCvRun
from .store_artifacts import _relative, _safe_filename, _write_json_atomic


def _latest_accepted_review_for_candidate(
    decisions: tuple[GroundRoboticsReviewDecision, ...],
    *,
    source_id: str,
    markup_candidate_id: str,
) -> GroundRoboticsReviewDecision | None:
    candidate_id = str(markup_candidate_id or "").strip()
    for decision in reversed(decisions):
        if decision.source_id != source_id:
            continue
        if decision.markup_candidate_id != candidate_id:
            continue
        # Append order, not timestamps, determines the current decision.
        # A later rejection/rework revokes the previous acceptance for this pair.
        return decision if decision.decision == "accepted" else None
    return None


def _coerce_plan(
    value: GroundRobotCvPlan | dict[str, Any] | None,
) -> GroundRobotCvPlan | None:
    if value is None:
        return None
    if isinstance(value, GroundRobotCvPlan):
        return value
    if isinstance(value, dict):
        return GroundRobotCvPlan.from_dict(dict(value))
    raise TypeError(
        "Ground robotics persisted plan must be a GroundRobotCvPlan or mapping."
    )


def _validate_plan_sensor_bundle_for_run(
    plan_payload: dict[str, Any],
    run: GroundRoboticsCvRun,
) -> None:
    expected_ref = str(run.source_bundle_ref or "").strip()
    if not expected_ref:
        return
    refs: list[tuple[str, str]] = []
    plan_ref = str(plan_payload.get("sensor_bundle_ref") or "").strip()
    if plan_ref:
        refs.append(("plan", plan_ref))
    for action in list(plan_payload.get("actions") or []):
        if not isinstance(action, Mapping):
            continue
        action_ref = str(action.get("source_bundle_ref") or "").strip()
        if action_ref:
            refs.append((f"action:{action.get('action_id') or ''}", action_ref))
    mismatches = [f"{scope}={ref!r}" for scope, ref in refs if ref != expected_ref]
    if mismatches:
        raise ValueError(
            "Ground robotics persisted plan sensor_bundle_ref does not match run "
            f"source_bundle_ref {expected_ref!r}: {', '.join(mismatches)}."
        )


def _contains_raw_sensor_payload(payload: Mapping[str, Any]) -> bool:
    prohibited = {
        "raw_images",
        "images",
        "depth_frames",
        "point_cloud",
        "point_clouds",
        "imu_samples",
        "odometry_samples",
        "tf_samples",
        "payload",
        "data",
    }
    return any(str(key) in prohibited for key in payload)


def _minimal_plan_payload(run: GroundRoboticsCvRun) -> dict[str, Any]:
    return {
        "schema_version": "ground-robot-cv-plan.v1",
        "cv_mode": "ground_robotics",
        "plan_id": run.plan_id,
        "sensor_bundle_ref": run.source_bundle_ref,
        "review_policy": "required_before_external_export",
        "control_policy": "no_direct_control",
        "actions": [],
        "metadata": {
            "created_from_run_persistence": True,
            "run_id": run.run_id,
        },
    }


def _materialize_run_artifacts(
    run: GroundRoboticsCvRun,
    *,
    artifacts_dir: Path,
    run_root: Path,
) -> dict[str, str]:
    artifact_refs: dict[str, str] = {}
    evidence = _evidence_payload_for_markup(run.outputs)
    for key, rows in _artifact_rows_for_outputs(evidence).items():
        path = artifacts_dir / _artifact_filename_for_key(key)
        _write_jsonl_atomic(path, rows)
        artifact_refs[key] = _relative(path, run_root)
    scalar_artifacts = _scalar_artifacts_for_outputs(run.outputs)
    for key, payload in scalar_artifacts.items():
        path = artifacts_dir / _artifact_json_filename_for_key(key)
        _write_json_atomic(path, payload)
        artifact_refs[key] = _relative(path, run_root)
    return artifact_refs


def _evidence_payload_for_markup(outputs: dict[str, Any]) -> dict[str, Any]:
    payload = dict(outputs or {})
    nested = payload.get("ground_robotics")
    if isinstance(nested, dict):
        payload = {**payload, **dict(nested)}
    return payload


def _artifact_rows_for_outputs(
    payload: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    keys = (
        "obstacles",
        "detections",
        "tracks",
        "traversable_areas",
        "non_traversable_areas",
        "hazards",
        "landmarks",
        "path_corridors",
        "depth_regions",
        "sensor_artifacts",
        "map_regions",
        "poses",
        "pointclouds",
        "point_clouds",
    )
    rows: dict[str, list[dict[str, Any]]] = {}
    for key in keys:
        values = [
            dict(item)
            for item in list(payload.get(key) or [])
            if isinstance(item, dict)
        ]
        if values:
            rows[key] = values
    trajectory = payload.get("trajectory")
    if isinstance(trajectory, list):
        values = [dict(item) for item in trajectory if isinstance(item, dict)]
        if values:
            rows["trajectory"] = values
    return rows


def _scalar_artifacts_for_outputs(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    artifacts: dict[str, dict[str, Any]] = {}
    for key in ("occupancy_grid", "elevation_map", "semantic_map", "map_summary"):
        value = payload.get(key)
        if isinstance(value, dict) and value:
            artifacts[key] = dict(value)
    trajectory = payload.get("trajectory")
    if isinstance(trajectory, dict) and trajectory:
        artifacts["trajectory"] = dict(trajectory)
    return artifacts


def _artifact_filename_for_key(key: str) -> str:
    if key == "poses":
        return "poses.jsonl"
    if key == "trajectory":
        return "trajectory.jsonl"
    return _safe_filename(f"{key}.jsonl")


def _artifact_json_filename_for_key(key: str) -> str:
    if key in {"occupancy_grid", "elevation_map", "semantic_map"}:
        return f"{_safe_filename(key)}/metadata.json"
    return _safe_filename(f"{key}.json")


def _root_relative_run_ref(ref: str, *, run_ref: str, root: Path) -> str:
    text = str(ref or "").strip()
    if not text:
        return ""
    path = Path(text)
    if path.is_absolute():
        return _relative(path, root)
    run_path = root / run_ref
    return _relative((run_path.parent / path).resolve(), root)


def _append_unique(
    existing: tuple[str, ...], additions: tuple[str, ...]
) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            item for item in (*existing, *additions) if str(item or "").strip()
        )
    )


def _write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(
        json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows
    )
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
