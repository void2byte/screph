from __future__ import annotations

from typing import Any

from .adapters.mcap_writer import (
    build_ground_robotics_mcap_replay_preflight,
    ground_robotics_mcap_writer_capability_report,
    require_ground_robotics_mcap_writer_backend,
)
from .domain.exports import (
    GroundRoboticsExportManifest,
    GroundRoboticsExportProjectionManifest,
)
from .store_artifacts import (
    _resolve_run_ref,
    _read_jsonl_objects,
    _tum_line,
    _kitti_pose_line,
    _trajectory_coordinate_contract,
    _validate_occupancy_metadata_for_nav2,
    _nav2_map_yaml,
    _point_xyz_rgb,
    _pcd_ascii,
    _build_metrics_report,
    _metrics_report_markdown,
    _attach_export_artifact_integrity,
    _validate_mcap_replay_artifact,
    _build_export_projection_manifest,
    _ensure_export_projection_manifest,
    _review_decision_ref,
    _normalize_export_formats,
    _write_json_atomic,
    _read_json_object,
    _relative,
    _safe_filename,
)
from .store_helpers import _write_text_atomic


class GroundRoboticsExportMixin:
    def write_tum_trajectory_export(self, *, run_id: str) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        run_root = (self.root / run_ref).parent
        trajectory_ref = str(
            dict(run_payload.get("artifact_refs") or {}).get("trajectory") or ""
        ).strip()
        if not trajectory_ref:
            raise ValueError("Ground robotics TUM export requires trajectory artifact.")
        trajectory_path = _resolve_run_ref(
            trajectory_ref,
            run_ref=run_ref,
            root=self.root,
        )
        rows = _read_jsonl_objects(trajectory_path)
        if not rows:
            raise ValueError("Ground robotics TUM export trajectory artifact is empty.")
        lines = [_tum_line(row) for row in rows]
        export_path = run_root / "exports" / "trajectory.tum"
        sidecar_path = run_root / "exports" / "trajectory_tum_sidecar.json"
        _write_text_atomic(export_path, "\n".join(lines) + "\n")
        _write_json_atomic(
            sidecar_path,
            {
                "schema_version": "ground-robotics-tum-trajectory-sidecar.v1",
                "cv_mode": "ground_robotics",
                "run_id": str(run_payload.get("run_id") or ""),
                "source_artifact_ref": trajectory_ref,
                "row_count": len(lines),
                "coordinate_contract": _trajectory_coordinate_contract(rows),
                "review_state_preserved_in_export_manifest": True,
                "covariance_preserved_in_sidecar": any(
                    isinstance(row.get("covariance"), (dict, list)) for row in rows
                ),
            },
        )
        artifact_ref = _relative(export_path, self.root)
        sidecar_ref = _relative(sidecar_path, self.root)
        return {
            "artifact_key": "tum_trajectory",
            "artifact_ref": artifact_ref,
            "artifact_role": "pose_trajectory",
            "format": "tum",
            "media_type": "text/plain",
            "metric_export": True,
            "frame_id": str(rows[0].get("frame_id") or "map"),
            "timestamp_policy": "source_timestamp",
            "transform_ref": str(
                rows[0].get("transform_ref")
                or rows[0].get("transform_snapshot_ref")
                or dict(run_payload.get("artifact_refs") or {}).get("transform_tree")
                or "calibration/transform_tree.json"
            ),
            "source_artifact_ref": trajectory_ref,
            "sidecar_ref": sidecar_ref,
            "review_required": True,
        }

    def write_kitti_pose_export(self, *, run_id: str) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        run_root = (self.root / run_ref).parent
        trajectory_ref = str(
            dict(run_payload.get("artifact_refs") or {}).get("trajectory") or ""
        ).strip()
        if not trajectory_ref:
            raise ValueError(
                "Ground robotics KITTI export requires trajectory artifact."
            )
        trajectory_path = _resolve_run_ref(
            trajectory_ref,
            run_ref=run_ref,
            root=self.root,
        )
        rows = _read_jsonl_objects(trajectory_path)
        if not rows:
            raise ValueError(
                "Ground robotics KITTI export trajectory artifact is empty."
            )
        lines = [_kitti_pose_line(row) for row in rows]
        export_path = run_root / "exports" / "poses_kitti.txt"
        sidecar_path = run_root / "exports" / "poses_kitti_sidecar.json"
        _write_text_atomic(export_path, "\n".join(lines) + "\n")
        _write_json_atomic(
            sidecar_path,
            {
                "schema_version": "ground-robotics-kitti-pose-sidecar.v1",
                "cv_mode": "ground_robotics",
                "run_id": str(run_payload.get("run_id") or ""),
                "source_artifact_ref": trajectory_ref,
                "row_count": len(lines),
                "coordinate_contract": _trajectory_coordinate_contract(rows),
                "pose_format": "row_major_3x4",
                "timestamp_policy": "source_timestamp_sidecar",
                "review_state_preserved_in_export_manifest": True,
                "covariance_preserved_in_sidecar": any(
                    isinstance(row.get("covariance"), (dict, list)) for row in rows
                ),
            },
        )
        artifact_ref = _relative(export_path, self.root)
        sidecar_ref = _relative(sidecar_path, self.root)
        return {
            "artifact_key": "kitti_poses",
            "artifact_ref": artifact_ref,
            "artifact_role": "pose_trajectory_kitti",
            "format": "kitti_pose",
            "media_type": "text/plain",
            "metric_export": True,
            "frame_id": str(rows[0].get("frame_id") or "map"),
            "timestamp_policy": "source_timestamp_sidecar",
            "transform_ref": str(
                rows[0].get("transform_ref")
                or rows[0].get("transform_snapshot_ref")
                or dict(run_payload.get("artifact_refs") or {}).get("transform_tree")
                or "calibration/transform_tree.json"
            ),
            "source_artifact_ref": trajectory_ref,
            "sidecar_ref": sidecar_ref,
            "review_required": True,
        }

    def write_nav2_map_export(self, *, run_id: str) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        run_root = (self.root / run_ref).parent
        occupancy_ref = str(
            dict(run_payload.get("artifact_refs") or {}).get("occupancy_grid") or ""
        ).strip()
        if not occupancy_ref:
            raise ValueError(
                "Ground robotics Nav2 export requires occupancy_grid artifact."
            )
        occupancy_path = _resolve_run_ref(
            occupancy_ref,
            run_ref=run_ref,
            root=self.root,
        )
        occupancy = _read_json_object(occupancy_path)
        _validate_occupancy_metadata_for_nav2(occupancy)
        export_dir = run_root / "exports" / "nav2_map"
        yaml_path = export_dir / "map.yaml"
        sidecar_path = export_dir / "map_sidecar.json"
        yaml_text = _nav2_map_yaml(occupancy)
        _write_text_atomic(yaml_path, yaml_text)
        _write_json_atomic(
            sidecar_path,
            {
                "schema_version": "ground-robotics-nav2-map-sidecar.v1",
                "cv_mode": "ground_robotics",
                "run_id": str(run_payload.get("run_id") or ""),
                "source_artifact_ref": occupancy_ref,
                "frame_id": str(occupancy.get("frame_id") or ""),
                "unknown_policy": str(occupancy.get("unknown_policy") or ""),
                "unknown_preserved": True,
                "review_state_preserved_in_export_manifest": True,
                "occupancy_metadata": occupancy,
            },
        )
        artifact_ref = _relative(yaml_path, self.root)
        sidecar_ref = _relative(sidecar_path, self.root)
        return {
            "artifact_key": "nav2_map_yaml",
            "artifact_ref": artifact_ref,
            "artifact_role": "nav_msgs_occupancy_grid_projection",
            "format": "nav2_map_yaml",
            "media_type": "application/x-yaml",
            "metric_export": True,
            "frame_id": str(occupancy.get("frame_id") or ""),
            "timestamp_policy": str(
                occupancy.get("timestamp_policy")
                or occupancy.get("timestamp")
                or "source_timestamp"
            ),
            "transform_ref": str(
                occupancy.get("transform_ref")
                or occupancy.get("transform_snapshot_ref")
                or dict(run_payload.get("artifact_refs") or {}).get("transform_tree")
                or "calibration/transform_tree.json"
            ),
            "source_artifact_ref": occupancy_ref,
            "sidecar_ref": sidecar_ref,
            "review_required": True,
        }

    def write_pcd_pointcloud_export(
        self,
        *,
        run_id: str,
        artifact_key: str = "pointclouds",
    ) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        run_root = (self.root / run_ref).parent
        normalized_key = str(artifact_key or "pointclouds").strip()
        pointcloud_ref = str(
            dict(run_payload.get("artifact_refs") or {}).get(normalized_key) or ""
        ).strip()
        if not pointcloud_ref:
            raise ValueError("Ground robotics PCD export requires pointcloud artifact.")
        pointcloud_path = _resolve_run_ref(
            pointcloud_ref,
            run_ref=run_ref,
            root=self.root,
        )
        rows = _read_jsonl_objects(pointcloud_path)
        if not rows:
            raise ValueError("Ground robotics PCD export pointcloud artifact is empty.")
        points = [_point_xyz_rgb(row) for row in rows]
        first = rows[0]
        export_path = run_root / "exports" / _safe_filename(f"{normalized_key}.pcd")
        sidecar_path = (
            run_root
            / "exports"
            / _safe_filename(f"{normalized_key}_pcd_sidecar.json")
        )
        _write_text_atomic(export_path, _pcd_ascii(points))
        _write_json_atomic(
            sidecar_path,
            {
                "schema_version": "ground-robotics-pcd-pointcloud-sidecar.v1",
                "cv_mode": "ground_robotics",
                "run_id": str(run_payload.get("run_id") or ""),
                "source_artifact_ref": pointcloud_ref,
                "point_count": len(points),
                "frame_id": str(first.get("frame_id") or ""),
                "transform_ref": str(
                    first.get("transform_ref")
                    or first.get("transform_snapshot_ref")
                    or dict(run_payload.get("artifact_refs") or {}).get(
                        "transform_tree"
                    )
                    or "calibration/transform_tree.json"
                ),
                "timestamp_policy": "source_timestamp",
                "uncertainty_preserved_in_sidecar": any(
                    "uncertainty" in row or "covariance" in row for row in rows
                ),
                "review_state_preserved_in_export_manifest": True,
            },
        )
        artifact_ref = _relative(export_path, self.root)
        sidecar_ref = _relative(sidecar_path, self.root)
        return {
            "artifact_key": f"{normalized_key}_pcd",
            "artifact_ref": artifact_ref,
            "artifact_role": "processed_pointcloud_pcd",
            "format": "pcd",
            "media_type": "application/vnd.pcd",
            "metric_export": True,
            "frame_id": str(first.get("frame_id") or ""),
            "timestamp_policy": "source_timestamp",
            "transform_ref": str(
                first.get("transform_ref")
                or first.get("transform_snapshot_ref")
                or dict(run_payload.get("artifact_refs") or {}).get("transform_tree")
                or "calibration/transform_tree.json"
            ),
            "source_artifact_ref": pointcloud_ref,
            "sidecar_ref": sidecar_ref,
            "review_required": True,
        }

    def write_metrics_report_export(self, *, run_id: str) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        run_root = (self.root / run_ref).parent
        artifact_refs = dict(run_payload.get("artifact_refs") or {})
        report = _build_metrics_report(
            run_payload,
            run_ref=run_ref,
            root=self.root,
        )
        json_path = run_root / "exports" / "metrics_report.json"
        markdown_path = run_root / "exports" / "metrics_report.md"
        _write_json_atomic(json_path, report)
        _write_text_atomic(markdown_path, _metrics_report_markdown(report))
        artifact_ref = _relative(json_path, self.root)
        markdown_ref = _relative(markdown_path, self.root)
        return {
            "artifact_key": "metrics_report",
            "artifact_ref": artifact_ref,
            "artifact_role": "ground_robotics_metrics_report",
            "format": "json",
            "media_type": "application/json",
            "source_artifact_refs": [
                str(value)
                for value in artifact_refs.values()
                if str(value or "").strip()
            ],
            "markdown_ref": markdown_ref,
            "review_required": False,
        }

    def write_mcap_replay_export(self, *, run_id: str) -> dict[str, Any]:
        backend = require_ground_robotics_mcap_writer_backend(self.mcap_writer_backend)
        run_ref, run_payload = self._find_run_payload(run_id)
        artifact = backend.write_mcap_replay(
            run_payload=dict(run_payload),
            run_ref=run_ref,
            root=self.root,
        )
        return _validate_mcap_replay_artifact(artifact, root=self.root)

    def preflight_mcap_replay_export(self, *, run_id: str) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        backend = self.mcap_writer_backend
        capability = ground_robotics_mcap_writer_capability_report(backend)
        preflight = None
        if backend is not None:
            preflight_replay = getattr(backend, "preflight_replay", None)
            if callable(preflight_replay):
                payload = preflight_replay(
                    run_payload=dict(run_payload),
                    run_ref=run_ref,
                )
                if not isinstance(payload, dict):
                    raise TypeError(
                        "Ground robotics MCAP writer preflight_replay() must "
                        "return an object."
                    )
                preflight = dict(payload)
        if preflight is None:
            preflight = build_ground_robotics_mcap_replay_preflight(
                run_payload=dict(run_payload),
                run_ref=run_ref,
                implemented_serializers=(),
            ).to_dict()
        return {
            "run_id": str(run_payload.get("run_id") or run_id),
            "run_ref": run_ref,
            "capability": capability,
            "preflight": preflight,
            "available": bool(capability.get("available", False))
            and bool(preflight.get("available", False)),
        }

    def build_export_manifest_draft_for_run(
        self,
        *,
        run_id: str,
        formats: tuple[str, ...] | list[str] = (
            "tum",
            "kitti",
            "nav2",
            "pcd",
            "metrics",
        ),
        require_review: bool | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> GroundRoboticsExportManifest:
        run_ref, run_payload = self._find_run_payload(run_id)
        requested_formats = _normalize_export_formats(formats)
        artifacts = [
            self._build_export_artifact_for_format(
                run_id=str(run_payload.get("run_id") or run_id),
                export_format=item,
            )
            for item in requested_formats
        ]
        if not artifacts:
            raise ValueError(
                "Ground robotics export manifest draft requires artifacts."
            )
        markup_refs_ref = self._markup_refs_ref_for_source(
            str(run_payload.get("source_id") or "")
        )
        review_required = (
            any(bool(item.get("review_required", False)) for item in artifacts)
            if require_review is None
            else bool(require_review)
        )
        review_refs = (
            self._accepted_review_refs_for_source(
                str(run_payload.get("source_id") or "")
            )
            if review_required
            else ()
        )
        if review_required and not review_refs:
            raise ValueError(
                "review_required: Ground robotics export manifest draft requires "
                "accepted review decision refs before export."
            )
        manifest = self.read_manifest()
        return GroundRoboticsExportManifest(
            session_id=self.session_id,
            run_id=str(run_payload.get("run_id") or ""),
            run_ref=run_ref,
            plan_ref=str(run_payload.get("plan_ref") or ""),
            sensor_bundle_ref=str(run_payload.get("source_bundle_ref") or ""),
            source_refs=tuple(
                str(item)
                for item in list(manifest.get("source_bundle_refs") or [])
                if str(item or "").strip()
            ),
            artifacts=tuple(artifacts),
            review_required=review_required,
            review_decision_refs=review_refs,
            markup_refs_ref=markup_refs_ref,
            type_catalog_id="ground_robotics",
            publishes_control=False,
            metadata={
                **dict(metadata or {}),
                "requested_formats": list(requested_formats),
                "generated_by": "GroundRoboticsMarkupStore.build_export_manifest_draft_for_run",
            },
        )

    def _build_export_artifact_for_format(
        self,
        *,
        run_id: str,
        export_format: str,
    ) -> dict[str, Any]:
        if export_format == "tum":
            return self.write_tum_trajectory_export(run_id=run_id)
        if export_format == "kitti":
            return self.write_kitti_pose_export(run_id=run_id)
        if export_format == "nav2":
            return self.write_nav2_map_export(run_id=run_id)
        if export_format == "pcd":
            return self.write_pcd_pointcloud_export(run_id=run_id)
        if export_format == "metrics":
            return self.write_metrics_report_export(run_id=run_id)
        if export_format == "mcap":
            return self.write_mcap_replay_export(run_id=run_id)
        raise ValueError(f"Unsupported Ground Robotics export format: {export_format}")

    def _accepted_review_refs_for_source(self, source_id: str) -> tuple[str, ...]:
        normalized = str(source_id or "").strip()
        refs = [
            _review_decision_ref(decision.decision_id)
            for decision in self.list_review_decisions()
            if decision.source_id == normalized and decision.decision == "accepted"
        ]
        return tuple(dict.fromkeys(refs))

    def write_export_manifest(
        self,
        export: GroundRoboticsExportManifest | dict[str, Any],
    ) -> str:
        draft = (
            export
            if isinstance(export, GroundRoboticsExportManifest)
            else GroundRoboticsExportManifest.from_dict(dict(export))
        )
        self._ensure()
        self._validate_export_manifest_for_write(draft)
        export_ref = _relative(self._export_manifest_path(), self.root)
        artifact_rows = _attach_export_artifact_integrity(
            draft.artifacts,
            root=self.root,
        )
        metadata = dict(draft.metadata or {})
        metadata["projection_manifest_ref"] = _relative(
            self._export_projection_manifest_path(),
            self.root,
        )
        metadata["projection_policy"] = {
            "canonical_schema": "screph_ground_robotics_internal",
            "external_formats_are_projections": True,
            "review_state_preserved_in_sidecar": True,
            "publishes_control": False,
        }
        resolved = GroundRoboticsExportManifest.from_dict(
            {
                **draft.to_dict(),
                "artifacts": artifact_rows,
                "metadata": metadata,
            }
        )
        projection = _build_export_projection_manifest(
            resolved,
            export_manifest_ref=export_ref,
        )
        export_path = self._export_manifest_path()
        payload = resolved.to_dict()
        if export_path.exists():
            existing = GroundRoboticsExportManifest.from_dict(
                _read_json_object(export_path)
            )
            if existing.to_dict() != payload:
                raise FileExistsError(
                    "Ground robotics export manifest already exists with "
                    "different content."
                )
            _ensure_export_projection_manifest(
                self._export_projection_manifest_path(),
                projection,
            )
        else:
            _ensure_export_projection_manifest(
                self._export_projection_manifest_path(),
                projection,
            )
            _write_json_atomic(export_path, payload)
        return _relative(export_path, self.root)

    def read_export_manifest(self) -> GroundRoboticsExportManifest:
        return GroundRoboticsExportManifest.from_dict(
            _read_json_object(self._export_manifest_path())
        )

    def read_export_projection_manifest(self) -> GroundRoboticsExportProjectionManifest:
        return GroundRoboticsExportProjectionManifest.from_dict(
            _read_json_object(self._export_projection_manifest_path())
        )
