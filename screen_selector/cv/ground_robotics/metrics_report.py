from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifact_io import _read_json_object, _read_jsonl_objects, _resolve_run_ref
from .trajectory_codecs import _timestamp_seconds


def _build_metrics_report(
    run_payload: dict[str, Any],
    *,
    run_ref: str,
    root: Path,
) -> dict[str, Any]:
    artifact_refs = dict(run_payload.get("artifact_refs") or {})
    diagnostics_ref = str(artifact_refs.get("diagnostics") or "").strip()
    diagnostics = (
        _read_jsonl_objects(
            _resolve_run_ref(diagnostics_ref, run_ref=run_ref, root=root)
        )
        if diagnostics_ref
        else []
    )
    trajectory_rows = _optional_jsonl_artifact(
        artifact_refs,
        "trajectory",
        run_ref=run_ref,
        root=root,
    )
    pointcloud_rows = _optional_jsonl_artifact(
        artifact_refs,
        "pointclouds",
        run_ref=run_ref,
        root=root,
    )
    occupancy = _optional_json_artifact(
        artifact_refs,
        "occupancy_grid",
        run_ref=run_ref,
        root=root,
    )
    return {
        "schema_version": "ground-robotics-metrics-report.v1",
        "cv_mode": "ground_robotics",
        "run_id": str(run_payload.get("run_id") or ""),
        "run_ref": run_ref,
        "status": str(run_payload.get("status") or ""),
        "artifact_refs": {
            key: str(value)
            for key, value in artifact_refs.items()
            if str(value or "").strip()
        },
        "counts": {
            "diagnostics": len(diagnostics),
            "trajectory_poses": len(trajectory_rows),
            "pointcloud_points": len(pointcloud_rows),
            "obstacles": len(
                _optional_jsonl_artifact(
                    artifact_refs,
                    "obstacles",
                    run_ref=run_ref,
                    root=root,
                )
            ),
            "tracks": len(
                _optional_jsonl_artifact(
                    artifact_refs,
                    "tracks",
                    run_ref=run_ref,
                    root=root,
                )
            ),
        },
        "diagnostic_codes": _diagnostic_codes(diagnostics),
        "trajectory": _trajectory_metrics_summary(trajectory_rows),
        "occupancy_grid": _occupancy_metrics_summary(occupancy),
        "evo_evaluation": _evo_evaluation_summary(run_payload, artifact_refs),
        "training_performed_by_screph": False,
    }


def _optional_jsonl_artifact(
    artifact_refs: dict[str, Any],
    key: str,
    *,
    run_ref: str,
    root: Path,
) -> list[dict[str, Any]]:
    ref = str(artifact_refs.get(key) or "").strip()
    if not ref:
        return []
    return _read_jsonl_objects(_resolve_run_ref(ref, run_ref=run_ref, root=root))


def _optional_json_artifact(
    artifact_refs: dict[str, Any],
    key: str,
    *,
    run_ref: str,
    root: Path,
) -> dict[str, Any]:
    ref = str(artifact_refs.get(key) or "").strip()
    if not ref:
        return {}
    return _read_json_object(_resolve_run_ref(ref, run_ref=run_ref, root=root))


def _diagnostic_codes(rows: list[dict[str, Any]]) -> list[str]:
    codes = []
    for row in rows:
        code = str(row.get("code") or row.get("error_code") or "").strip()
        if code:
            codes.append(code)
    return sorted(dict.fromkeys(codes))


def _trajectory_metrics_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"available": False, "pose_count": 0}
    timestamps = [_timestamp_seconds(row) for row in rows]
    return {
        "available": True,
        "pose_count": len(rows),
        "frame_id": str(rows[0].get("frame_id") or "map"),
        "child_frame_id": str(rows[0].get("child_frame_id") or "base_link"),
        "start_time_s": min(timestamps),
        "end_time_s": max(timestamps),
        "duration_s": max(timestamps) - min(timestamps),
        "has_covariance": any(
            isinstance(row.get("covariance"), (dict, list)) for row in rows
        ),
    }


def _occupancy_metrics_summary(payload: dict[str, Any]) -> dict[str, Any]:
    if not payload:
        return {"available": False}
    return {
        "available": True,
        "frame_id": str(payload.get("frame_id") or ""),
        "resolution": payload.get("resolution"),
        "unknown_policy": str(payload.get("unknown_policy") or ""),
        "unknown_preserved": str(payload.get("unknown_policy") or "")
        in {"preserve_unknown", "unknown_is_unknown"},
    }


def _evo_evaluation_summary(
    run_payload: dict[str, Any],
    artifact_refs: dict[str, Any],
) -> dict[str, Any]:
    metadata = dict(run_payload.get("metadata") or {})
    reference_ref = str(
        metadata.get("reference_trajectory_ref")
        or artifact_refs.get("reference_trajectory")
        or ""
    ).strip()
    evaluator = dict(metadata.get("evo_evaluator") or {})
    if not reference_ref:
        return {
            "status": "not_run_missing_reference",
            "metrics": {},
            "required_reference": "reference_trajectory_ref",
        }
    if not evaluator:
        return {
            "status": "not_run_missing_evaluator_config",
            "reference_trajectory_ref": reference_ref,
            "metrics": {},
        }
    return {
        "status": "declared_external_evaluator_required",
        "reference_trajectory_ref": reference_ref,
        "evaluator": evaluator,
        "metrics": {},
    }


def _metrics_report_markdown(report: dict[str, Any]) -> str:
    counts = dict(report.get("counts") or {})
    trajectory = dict(report.get("trajectory") or {})
    occupancy = dict(report.get("occupancy_grid") or {})
    evo = dict(report.get("evo_evaluation") or {})
    return (
        "# Ground Robotics Metrics Report\n\n"
        f"- run_id: {report.get('run_id')}\n"
        f"- status: {report.get('status')}\n"
        f"- diagnostics: {counts.get('diagnostics', 0)}\n"
        f"- trajectory_poses: {counts.get('trajectory_poses', 0)}\n"
        f"- pointcloud_points: {counts.get('pointcloud_points', 0)}\n"
        f"- obstacles: {counts.get('obstacles', 0)}\n"
        f"- tracks: {counts.get('tracks', 0)}\n"
        f"- trajectory_available: {bool(trajectory.get('available'))}\n"
        f"- occupancy_unknown_policy: {occupancy.get('unknown_policy', '')}\n"
        f"- evo_status: {evo.get('status', '')}\n"
    )
