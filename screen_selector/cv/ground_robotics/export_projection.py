from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifact_io import (
    _read_json_object,
    _resolve_store_ref,
    _safe_filename,
    _sha256_file,
    _write_json_atomic,
)
from .domain.exports import (
    GroundRoboticsExportManifest,
    GroundRoboticsExportProjectionManifest,
)


def _review_ids_from_export(export: GroundRoboticsExportManifest) -> set[str]:
    refs = set(export.review_decision_refs)
    if export.review_decision_ref:
        refs.add(export.review_decision_ref)
    ids: set[str] = set()
    for ref in refs:
        text = str(ref or "").strip()
        if not text:
            continue
        if "#" in text:
            decision_id = text.rsplit("#", 1)[1].strip()
        elif "/" not in text and "\\" not in text:
            decision_id = text
        else:
            decision_id = ""
        if decision_id:
            ids.add(decision_id)
    return ids


def _control_like_export_artifact(
    artifacts: tuple[dict[str, Any], ...],
) -> dict[str, Any] | None:
    prohibited = (
        "cmd_vel",
        "motor",
        "actuator",
        "nav_goal",
        "path_execution",
        "execute_path",
        "control",
        "trajectory_command",
        "twist",
    )
    for artifact in artifacts:
        haystack = " ".join(
            str(artifact.get(key) or "").lower()
            for key in (
                "artifact_key",
                "artifact_role",
                "format",
                "media_type",
                "topic",
                "message_type",
            )
        )
        if any(token in haystack for token in prohibited):
            return {
                key: artifact.get(key)
                for key in (
                    "artifact_key",
                    "artifact_role",
                    "format",
                    "media_type",
                    "topic",
                    "message_type",
                )
                if key in artifact
            }
    return None


def _attach_export_artifact_integrity(
    artifacts: tuple[dict[str, Any], ...],
    *,
    root: Path,
) -> tuple[dict[str, Any], ...]:
    rows: list[dict[str, Any]] = []
    for artifact in artifacts:
        row = dict(artifact)
        artifact_ref = str(row.get("artifact_ref") or row.get("ref") or "").strip()
        if not artifact_ref:
            raise ValueError("Ground robotics export artifact is missing artifact_ref.")
        _validate_metric_export_provenance(row)
        path = _resolve_store_ref(artifact_ref, root=root)
        if not path.exists() or not path.is_file():
            raise ValueError(
                "Ground robotics export artifact_ref does not resolve to an "
                f"existing file: {artifact_ref}"
            )
        sha256 = _sha256_file(path)
        size_bytes = path.stat().st_size
        expected_sha = str(row.get("sha256") or "").strip()
        if expected_sha and expected_sha != sha256:
            raise ValueError(
                "Ground robotics export artifact sha256 does not match file "
                f"content: {artifact_ref}"
            )
        expected_size = row.get("size_bytes")
        if expected_size not in (None, "") and int(expected_size) != size_bytes:
            raise ValueError(
                "Ground robotics export artifact size_bytes does not match file "
                f"size: {artifact_ref}"
            )
        row["artifact_ref"] = artifact_ref
        row["sha256"] = sha256
        row["size_bytes"] = size_bytes
        sidecar_integrity = _export_sidecar_integrity(row, root=root)
        if sidecar_integrity:
            row["sidecar_integrity"] = sidecar_integrity
        rows.append(row)
    return tuple(rows)


def _validate_mcap_replay_artifact(
    artifact: Any,
    *,
    root: Path,
) -> dict[str, Any]:
    if not isinstance(artifact, dict):
        raise ValueError(
            "Ground robotics MCAP writer backend must return an artifact object."
        )
    row = dict(artifact)
    artifact_ref = str(row.get("artifact_ref") or row.get("ref") or "").strip()
    if not artifact_ref:
        raise ValueError(
            "Ground robotics MCAP writer backend returned no artifact_ref."
        )
    path = _resolve_store_ref(artifact_ref, root=root)
    if not path.exists() or not path.is_file():
        raise ValueError(
            "Ground robotics MCAP writer backend returned artifact_ref that does "
            f"not resolve to an existing file: {artifact_ref}"
        )
    if path.stat().st_size <= 0:
        raise ValueError(
            "Ground robotics MCAP writer backend returned an empty replay file: "
            f"{artifact_ref}"
        )
    row.setdefault("artifact_key", "mcap_replay")
    row.setdefault("artifact_role", "mcap_replay")
    row.setdefault("format", "mcap")
    row.setdefault("media_type", "application/mcap")
    if str(row.get("format") or "").strip().lower() != "mcap":
        raise ValueError(
            "Ground robotics MCAP writer backend returned non-MCAP format."
        )
    control_artifact = _control_like_export_artifact((row,))
    if control_artifact is not None:
        raise ValueError(
            "control_action_prohibited: Ground robotics MCAP writer backend "
            f"returned a prohibited control-like artifact: {control_artifact}."
        )
    row["artifact_ref"] = artifact_ref
    row["review_required"] = bool(row.get("review_required", True))
    return row


def _export_sidecar_integrity(
    artifact: dict[str, Any],
    *,
    root: Path,
) -> dict[str, dict[str, Any]]:
    integrity: dict[str, dict[str, Any]] = {}
    expected = dict(artifact.get("sidecar_integrity") or {})
    for field_name in ("sidecar_ref", "markdown_ref"):
        ref = str(artifact.get(field_name) or "").strip()
        if not ref:
            continue
        path = _resolve_store_ref(ref, root=root)
        if not path.exists() or not path.is_file():
            raise ValueError(
                "Ground robotics export sidecar ref does not resolve to an "
                f"existing file: {field_name}={ref}"
            )
        sha256 = _sha256_file(path)
        size_bytes = path.stat().st_size
        expected_row = dict(expected.get(field_name) or {})
        expected_sha = str(expected_row.get("sha256") or "").strip()
        if expected_sha and expected_sha != sha256:
            raise ValueError(
                "Ground robotics export sidecar sha256 does not match file "
                f"content: {field_name}={ref}"
            )
        expected_size = expected_row.get("size_bytes")
        if expected_size not in (None, "") and int(expected_size) != size_bytes:
            raise ValueError(
                "Ground robotics export sidecar size_bytes does not match file "
                f"size: {field_name}={ref}"
            )
        integrity[field_name] = {
            "ref": ref,
            "sha256": sha256,
            "size_bytes": size_bytes,
        }
    return integrity


def _build_export_projection_manifest(
    export: GroundRoboticsExportManifest,
    *,
    export_manifest_ref: str,
) -> GroundRoboticsExportProjectionManifest:
    return GroundRoboticsExportProjectionManifest(
        session_id=export.session_id,
        run_id=export.run_id,
        export_manifest_ref=export_manifest_ref,
        artifacts=export.artifacts,
        format_mappings=tuple(
            _format_mapping_for_artifact(artifact) for artifact in export.artifacts
        ),
        review_decision_refs=tuple(_review_decision_refs(export)),
        publishes_control=False,
        created_at=export.created_at,
        metadata={
            "canonical_schema": "screph_ground_robotics_internal",
            "external_formats_are_projections": True,
            "run_ref": export.run_ref,
            "plan_ref": export.plan_ref,
            "sensor_bundle_ref": export.sensor_bundle_ref,
            "source_refs": export.source_refs,
            "markup_refs_ref": export.markup_refs_ref,
            "known_sidecars": tuple(
                dict.fromkeys(
                    ref
                    for ref in (
                        "review/decisions.jsonl",
                        export.markup_refs_ref,
                        *tuple(_review_decision_refs(export)),
                    )
                    if str(ref or "").strip()
                )
            ),
            "hard_rules": (
                "no_control_outputs",
                "metric_exports_require_frame_time_transform_provenance",
                "unknown_occupancy_not_converted_to_free_space",
            ),
        },
    )


def _ensure_export_projection_manifest(
    path: Path,
    projection: GroundRoboticsExportProjectionManifest,
) -> None:
    payload = projection.to_dict()
    if path.exists():
        existing = GroundRoboticsExportProjectionManifest.from_dict(
            _read_json_object(path)
        )
        if existing.to_dict() != payload:
            raise FileExistsError(
                "Ground robotics export projection manifest already exists "
                "with different content."
            )
        return
    _write_json_atomic(path, payload)


def _format_mapping_for_artifact(artifact: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(
        str(artifact.get(key) or "").lower()
        for key in (
            "artifact_key",
            "artifact_role",
            "format",
            "media_type",
            "message_type",
        )
    )
    internal_output = "GroundRoboticsArtifact"
    primary_export = str(artifact.get("format") or artifact.get("artifact_role") or "")
    secondary_export = ""
    lossy_fields: list[str] = []
    sidecar_required = True
    if "mcap" in text:
        internal_output = "RawSensorBundle"
        primary_export = "MCAP"
        secondary_export = "rosbag2"
        lossy_fields = ["review_state", "uncertainty", "markup_refs"]
    elif "occupancy" in text or "nav_msgs" in text:
        internal_output = "OccupancyGrid2D"
        primary_export = "nav_msgs/OccupancyGrid"
        secondary_export = "Nav2 map image/YAML"
        lossy_fields = ["uncertainty", "review_state"]
    elif "trajectory" in text or "pose" in text or "tum" in text or "kitti" in text:
        internal_output = "PoseTrajectory"
        primary_export = "TUM" if "tum" in text else "KITTI/MCAP Odometry"
        secondary_export = "evo-compatible sidecars"
        lossy_fields = ["covariance", "review_state"]
    elif "pointcloud" in text or "point_cloud" in text or "pcd" in text:
        internal_output = "PointCloudFrame"
        primary_export = "PCD"
        secondary_export = "PLY"
        lossy_fields = ["uncertainty", "review_state"]
    elif "detection" in text or "track" in text or "openlabel" in text:
        internal_output = "DetectionOrTrack"
        primary_export = "internal JSONL/OpenLABEL"
        secondary_export = "KITTI/MOT/TrackEval"
        lossy_fields = ["review_state", "uncertainty"]
    return {
        "artifact_key": str(artifact.get("artifact_key") or ""),
        "artifact_ref": str(artifact.get("artifact_ref") or ""),
        "internal_output": internal_output,
        "primary_export": primary_export,
        "secondary_export": secondary_export,
        "lossy_fields": lossy_fields,
        "screph_sidecar_required": sidecar_required,
    }


def _review_decision_refs(export: GroundRoboticsExportManifest) -> tuple[str, ...]:
    refs = []
    if export.review_decision_ref:
        refs.append(export.review_decision_ref)
    refs.extend(export.review_decision_refs)
    return tuple(dict.fromkeys(ref for ref in refs if str(ref or "").strip()))


def _review_decision_ref(decision_id: str) -> str:
    return f"review/decisions.jsonl#{_safe_filename(decision_id)}"


def _normalize_export_formats(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    if values in (None, ""):
        raise ValueError("Ground robotics export formats are required.")
    if isinstance(values, (str, bytes)) or not isinstance(values, (tuple, list)):
        raise ValueError("Ground robotics export formats must be a list.")
    aliases = {
        "tum_trajectory": "tum",
        "kitti_pose": "kitti",
        "kitti_poses": "kitti",
        "nav2_map": "nav2",
        "nav2_map_yaml": "nav2",
        "pointcloud_pcd": "pcd",
        "pointclouds_pcd": "pcd",
        "metrics_report": "metrics",
        "mcap_replay": "mcap",
    }
    formats: list[str] = []
    for value in values:
        text = str(value or "").strip().lower()
        if not text:
            continue
        formats.append(aliases.get(text, text))
    return tuple(dict.fromkeys(formats))


def _validate_metric_export_provenance(artifact: dict[str, Any]) -> None:
    if not _metric_export_requested(artifact):
        return
    provenance = artifact.get("provenance")
    provenance_map = provenance if isinstance(provenance, dict) else {}
    frame_id = str(
        artifact.get("frame_id") or provenance_map.get("frame_id") or ""
    ).strip()
    timestamp_policy = str(
        artifact.get("timestamp_policy")
        or artifact.get("timestamp")
        or provenance_map.get("timestamp_policy")
        or provenance_map.get("timestamp")
        or ""
    ).strip()
    transform_ref = str(
        artifact.get("transform_ref")
        or artifact.get("transform_snapshot_ref")
        or provenance_map.get("transform_ref")
        or provenance_map.get("transform_snapshot_ref")
        or ""
    ).strip()
    if not frame_id or not timestamp_policy or not transform_ref:
        key = str(artifact.get("artifact_key") or artifact.get("artifact_ref") or "")
        raise ValueError(
            "Ground robotics metric export requires frame_id, timestamp_policy "
            f"and transform_ref provenance: {key}"
        )


def _metric_export_requested(artifact: dict[str, Any]) -> bool:
    if bool(artifact.get("metric_export", False)):
        return True
    haystack = " ".join(
        str(artifact.get(key) or "").lower()
        for key in (
            "artifact_key",
            "artifact_role",
            "format",
            "media_type",
            "message_type",
        )
    )
    tokens = (
        "tum",
        "kitti",
        "trajectory",
        "pose",
        "odometry",
        "occupancy",
        "elevation",
        "pointcloud",
        "point_cloud",
        "pcd",
        "depth",
        "map_yaml",
        "nav_msgs/occupancygrid",
    )
    return any(token in haystack for token in tokens)
