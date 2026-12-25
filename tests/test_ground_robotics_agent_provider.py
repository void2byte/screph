from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.ground_robotics.agent_provider import (
    GroundRoboticsCvAgentProvider,
)
from screen_selector.cv.ground_robotics.adapters import ROS2_PROHIBITED_CAPABILITIES
from screen_selector.cv.ground_robotics.domain.markup import (
    map_ground_robotics_evidence_to_markup_refs,
)


def _sensor_context():
    return {
        "cv_mode": "ground_robotics",
        "sensor_bundle_ref": "sources/robot_run_assistant/sensor_bundle.json",
        "streams": [
            {
                "stream_id": "front_rgb",
                "kind": "rgb",
                "frame_id": "camera_front",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_rgb.index.json",
            },
            {
                "stream_id": "front_depth",
                "kind": "depth",
                "frame_id": "camera_front_depth",
                "clock_domain": "robot_clock",
                "artifact_ref": "artifacts/front_depth.index.json",
            },
        ],
        "time_contract": {
            "clock_domains": ["robot_clock"],
            "sync_status": "ok",
            "max_delta_ns": 2500000,
        },
        "transform_contract": {
            "required_frames": ["base_link", "odom", "map", "camera_front"],
            "missing_edges": [],
            "stale_edges": [],
            "source_ref": "artifacts/tf_tree.json",
            "max_age_ms": 100,
        },
        "calibration_status": "valid",
        "robot_geometry_ref": "artifacts/robot_geometry.json",
        "depth_scale_type": "metric",
        "artifact_refs": {
            "tf": "artifacts/tf_tree.json",
            "calibration": "artifacts/calibration.json",
        },
    }


def _ros2_contract():
    return {
        "adapter_id": "ros2-readonly-assistant",
        "capabilities": ["subscribe_sensor", "read_service_snapshot"],
        "forbidden_capabilities": sorted(ROS2_PROHIBITED_CAPABILITIES),
        "topic_allowlist": [
            {
                "name": "/camera/front/image_raw",
                "message_type": "sensor_msgs/msg/Image",
            }
        ],
        "service_allowlist": [
            {
                "name": "/global_costmap/get_costmap",
                "message_type": "nav2_msgs/srv/GetCostmap",
            }
        ],
        "action_allowlist": [],
        "side_effects": "none",
    }


def _ground_robotics_plan():
    return {
        "schema_version": "ground-robot-cv-plan.v1",
        "cv_mode": "ground_robotics",
        "plan_id": "ground-plan-assistant",
        "mission_id": "mission-assistant",
        "sensor_bundle_ref": "sources/robot_run_assistant/sensor_bundle.json",
        "control_policy": "no_direct_control",
        "review_policy": "required_before_external_export",
        "actions": [
            {
                "action_id": "analyze-traversability",
                "action_type": "analyze_traversability",
                "source_bundle_ref": "sources/robot_run_assistant/sensor_bundle.json",
                "side_effects": [],
                "steps": [
                    {
                        "step_id": "gray",
                        "step_type": "preprocess_grayscale",
                        "params": {},
                    },
                    {
                        "step_id": "clahe",
                        "step_type": "preprocess_clahe",
                        "params": {},
                    },
                ],
            }
        ],
    }


def _ground_robotics_export_draft():
    return {
        "schema_version": "ground-robotics-cv-export-manifest.v1",
        "session_id": "ground-session-assistant",
        "run_id": "ground-run-assistant",
        "run_ref": "runs/ground-run-assistant/run.json",
        "plan_ref": "plans/ground-plan-agent.json",
        "sensor_bundle_ref": "sources/robot_run_assistant/sensor_bundle.json",
        "source_refs": ["sources/robot_run_assistant/sensor_bundle.json"],
        "artifacts": [
            {
                "artifact_key": "mcap_replay",
                "artifact_ref": "exports/ground-run-assistant/replay.mcap",
                "artifact_role": "mcap_replay",
                "format": "mcap",
                "media_type": "application/mcap",
            },
            {
                "artifact_key": "occupancy_grid",
                "artifact_ref": "exports/ground-run-assistant/map.yaml",
                "artifact_role": "nav_msgs_occupancy_grid_projection",
                "format": "nav2_map_yaml",
                "media_type": "application/x-yaml",
            },
        ],
        "review_required": True,
        "review_decision_refs": ["review/decisions.jsonl#ground-review-001"],
        "markup_refs_ref": "artifacts/markup_refs.json",
        "type_catalog_id": "ground_robotics",
        "publishes_control": False,
        "metadata": {
            "projection_manifest_ref": "exports/projection_manifest.json",
        },
    }


def _assert_ground_robotics_workflow_blocked(outcome, kind: str) -> None:
    assert outcome.status == "blocked"
    assert outcome.payload["kind"] == kind
    assert outcome.payload["blocked_reason"] == "ground_robotics_mode_deferred"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.ground_robotics.workflow_not_ready"
    )


def _markup_package():
    return map_ground_robotics_evidence_to_markup_refs(
        {
            "obstacles": [
                {
                    "obstacle_id": "obs_assistant",
                    "frame_id": "frame_1",
                    "bbox": {"x": 4, "y": 6, "w": 12, "h": 14},
                }
            ]
        },
        source_id="robot_run_assistant",
        artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
    )


def test_ground_robotics_provider_snapshot_exposes_catalog_and_markup_summary():
    provider = GroundRoboticsCvAgentProvider()
    package = _markup_package()
    plan = _ground_robotics_plan()

    snapshot = provider.build_snapshot(markup_refs=package, plan=plan)

    assert provider.cv_mode == "ground_robotics"
    assert snapshot["cv_mode"] == "ground_robotics"
    assert snapshot["markup_type_catalog"]["catalog_id"] == "ground_robotics"
    assert snapshot["pipeline"]["step_types"] == [
        "preprocess_grayscale",
        "preprocess_clahe",
    ]
    assert snapshot["pipeline"]["validation_codes"] == []
    assert snapshot["ground_robotics"]["plan"]["plan_id"] == "ground-plan-assistant"
    assert snapshot["ground_robotics"]["plan"]["action_count"] == 1
    assert snapshot["ground_robotics"]["markup"]["candidate_count"] == 1
    assert snapshot["ground_robotics"]["markup"]["by_evidence_kind"] == {
        "obstacle": 1
    }
    assert "cv.ground_robotics.prepare_markup_promotion_patch" in {
        item["kind"] for item in provider.action_catalog
    }
    assert "cv.ground_robotics.validate_sensor_contracts" in {
        item["kind"] for item in provider.action_catalog
    }
    assert "cv.ground_robotics.create_plan_draft" in {
        item["kind"] for item in provider.action_catalog
    }
    assert "cv.ground_robotics.patch_plan_draft" in {
        item["kind"] for item in provider.action_catalog
    }
    assert "cv.ground_robotics.prepare_export_draft" in {
        item["kind"] for item in provider.action_catalog
    }
    assert "cv.ground_robotics.publish_cmd_vel" in provider.forbidden_actions


def test_ground_robotics_provider_snapshot_exposes_export_projection_ref():
    provider = GroundRoboticsCvAgentProvider()

    snapshot = provider.build_snapshot(export=_ground_robotics_export_draft())

    assert snapshot["ground_robotics"]["export"]["artifact_count"] == 2
    assert snapshot["ground_robotics"]["export"]["projection_manifest_ref"] == (
        "exports/projection_manifest.json"
    )


def test_ground_robotics_provider_snapshot_exposes_mcap_preflight_summary():
    provider = GroundRoboticsCvAgentProvider()

    snapshot = provider.build_snapshot(
        mcap_preflight={
            "run_id": "ground-run-assistant",
            "run_ref": "runs/ground-run-assistant/run.json",
            "available": False,
            "capability": {
                "backend_id": "ground_robotics_mcap_writer_scaffold",
                "reason": "mcap_schema_channel_serialization_not_implemented",
            },
            "preflight": {
                "channels": [
                    {"topic": "/tf", "schema_name": "tf2_msgs/TFMessage"},
                    {"topic": "/map", "schema_name": "nav_msgs/msg/OccupancyGrid"},
                ],
                "missing_serializers": ["trajectory", "occupancy_grid"],
            },
        }
    )

    summary = snapshot["ground_robotics"]["mcap_preflight"]
    assert summary["available"] is False
    assert summary["backend_id"] == "ground_robotics_mcap_writer_scaffold"
    assert summary["channel_count"] == 2
    assert summary["missing_serializers"] == ["trajectory", "occupancy_grid"]


def test_ground_robotics_provider_snapshot_redacts_sensor_context():
    provider = GroundRoboticsCvAgentProvider()
    sensor_context = {
        **_sensor_context(),
        "raw_images": [{"bytes": "not-for-assistant"}],
        "point_cloud": [[1, 2, 3]],
    }

    snapshot = provider.build_snapshot(sensor_context=sensor_context)

    ground = snapshot["ground_robotics"]
    assert ground["sensor_bundle_ref"] == (
        "sources/robot_run_assistant/sensor_bundle.json"
    )
    assert ground["stream_summary"][0] == {
        "stream_id": "front_rgb",
        "kind": "rgb",
        "frame_id": "camera_front",
        "clock_domain": "robot_clock",
        "artifact_ref": "artifacts/front_rgb.index.json",
    }
    assert ground["artifact_refs"] == [
        "artifacts/tf_tree.json",
        "artifacts/calibration.json",
    ]
    assert "raw_images" not in ground
    assert "point_cloud" not in ground


def test_ground_robotics_provider_validate_sensor_contracts_accepts_redacted_context():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_sensor_contracts",
            payload={"sensor_context": _sensor_context()},
        )
    )

    validation = outcome.payload["validation"]
    assert outcome.status == "preview"
    assert outcome.diagnostics == ()
    assert validation["status"] == "ok"
    assert validation["stream_count"] == 2
    assert validation["calibration_status"] == "valid"


def test_ground_robotics_provider_validate_sensor_contracts_accepts_ros2_allowlist():
    provider = GroundRoboticsCvAgentProvider()
    sensor_context = {
        **_sensor_context(),
        "ros2_adapter_contract": _ros2_contract(),
        "ros2_topics": [
            {
                "name": "/camera/front/image_raw",
                "message_type": "sensor_msgs/msg/Image",
            }
        ],
        "nav2_requests": [
            {
                "service": "/global_costmap/get_costmap",
                "message_type": "nav2_msgs/srv/GetCostmap",
                "evidence_ref": "sources/nav2/global_costmap_snapshot.json",
            }
        ],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_sensor_contracts",
            payload={"sensor_context": sensor_context},
        )
    )

    validation = outcome.payload["validation"]
    assert outcome.status == "preview"
    assert outcome.diagnostics == ()
    assert validation["status"] == "ok"


def test_ground_robotics_provider_validate_sensor_contracts_blocks_ros2_violations():
    provider = GroundRoboticsCvAgentProvider()
    sensor_context = {
        **_sensor_context(),
        "ros2_adapter_contract": _ros2_contract(),
        "ros2_topics": [
            {
                "name": "/camera/rear/image_raw",
                "message_type": "sensor_msgs/msg/Image",
            },
            {
                "name": "/camera/front/image_raw",
                "message_type": "sensor_msgs/msg/CompressedImage",
            },
        ],
        "nav2_requests": [
            {
                "service": "/global_costmap/get_costmap",
                "message_type": "nav2_msgs/srv/GetCostmap",
            }
        ],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_sensor_contracts",
            payload={"sensor_context": sensor_context},
        )
    )

    validation = outcome.payload["validation"]
    codes = [item["code"] for item in validation["diagnostics"]]
    assert outcome.status == "blocked"
    assert "topic_not_allowlisted" in codes
    assert "message_type_mismatch" in codes
    assert "evidence_ref_required" in codes


def test_ground_robotics_provider_validate_sensor_contracts_blocks_control_contract():
    provider = GroundRoboticsCvAgentProvider()
    contract = _ros2_contract()
    contract["capabilities"] = ["subscribe_sensor", "publish_control"]
    sensor_context = {
        **_sensor_context(),
        "ros2_adapter_contract": contract,
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_sensor_contracts",
            payload={"sensor_context": sensor_context},
        )
    )

    validation = outcome.payload["validation"]
    assert outcome.status == "blocked"
    assert validation["diagnostics"][0]["code"] == "control_output_prohibited"
    assert "publish_control" in validation["diagnostics"][0]["details"]["message"]


def test_ground_robotics_provider_create_plan_draft_validates_plan():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.create_plan_draft",
            payload={"draft_plan": _ground_robotics_plan()},
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.create_plan_draft",
    )


def test_ground_robotics_provider_rejects_plan_draft_for_different_sensor_context():
    provider = GroundRoboticsCvAgentProvider()
    plan = _ground_robotics_plan()
    plan["sensor_bundle_ref"] = "sources/other_robot/sensor_bundle.json"
    plan["actions"][0]["source_bundle_ref"] = "sources/other_robot/sensor_bundle.json"

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.create_plan_draft",
            payload={
                "draft_plan": plan,
                "sensor_context": _sensor_context(),
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.create_plan_draft",
    )


def test_ground_robotics_provider_blocks_invalid_plan_draft_apply():
    provider = GroundRoboticsCvAgentProvider()
    plan = _ground_robotics_plan()
    plan["actions"][0]["side_effects"] = ["ros_publish:/cmd_vel"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.ground_robotics.create_plan_draft",
            expected_context_revision=provider.build_snapshot()["context_revision"],
            payload={"draft_plan": plan},
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.create_plan_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_returns_typed_payload():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={"export_draft": _ground_robotics_export_draft()},
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_requires_review_refs():
    provider = GroundRoboticsCvAgentProvider()
    draft = _ground_robotics_export_draft()
    draft["review_decision_refs"] = []

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={"export_draft": draft},
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_blocks_missing_mcap_backend():
    provider = GroundRoboticsCvAgentProvider()
    draft = _ground_robotics_export_draft()
    draft["metadata"]["requested_formats"] = ["mcap"]

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={
                "export_draft": draft,
                "requested_formats": ("mcap",),
                "mcap_writer_backend_available": False,
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_rejects_sensor_mismatch():
    provider = GroundRoboticsCvAgentProvider()
    draft = _ground_robotics_export_draft()
    draft["sensor_bundle_ref"] = "sources/other_robot/sensor_bundle.json"
    draft["source_refs"] = ["sources/other_robot/sensor_bundle.json"]

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={
                "export_draft": draft,
                "sensor_context": _sensor_context(),
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_requires_sensor_source_ref():
    provider = GroundRoboticsCvAgentProvider()
    draft = _ground_robotics_export_draft()
    draft["source_refs"] = ["sources/other_robot/sensor_bundle.json"]

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={
                "export_draft": draft,
                "sensor_context": _sensor_context(),
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_rejects_run_ref_mismatch():
    provider = GroundRoboticsCvAgentProvider()
    draft = _ground_robotics_export_draft()
    draft["run_ref"] = "runs/other-run/run.json"

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            payload={
                "export_draft": draft,
                "run": {
                    "cv_mode": "ground_robotics",
                    "run_id": "ground-run-assistant",
                    "run_ref": "runs/ground-run-assistant/run.json",
                    "plan_ref": "plans/ground-plan-agent.json",
                    "artifact_refs": {"markup_refs": "artifacts/markup_refs.json"},
                },
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_prepare_export_draft_blocks_control_artifact():
    provider = GroundRoboticsCvAgentProvider()
    draft = _ground_robotics_export_draft()
    draft["artifacts"].append(
        {
            "artifact_key": "cmd_vel_projection",
            "artifact_ref": "exports/cmd_vel.jsonl",
            "artifact_role": "control_command",
            "format": "ros_twist",
            "topic": "/cmd_vel",
        }
    )

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_export_draft",
            expected_context_revision=provider.build_snapshot()[
                "context_revision"
            ],
            payload={"export_draft": draft},
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_export_draft",
    )


def test_ground_robotics_provider_validate_sensor_contracts_blocks_raw_payload():
    provider = GroundRoboticsCvAgentProvider()
    sensor_context = {
        **_sensor_context(),
        "raw_images": [{"bytes": "not-for-assistant"}],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_sensor_contracts",
            payload={"sensor_context": sensor_context},
        )
    )

    validation = outcome.payload["validation"]
    codes = {item["code"] for item in validation["diagnostics"]}
    assert outcome.status == "blocked"
    assert "raw_sensor_payload_prohibited" in codes
    assert outcome.diagnostics[0]["severity"] == "error"


def test_ground_robotics_provider_validate_transform_contract_blocks_stale_edges():
    provider = GroundRoboticsCvAgentProvider()
    sensor_context = _sensor_context()
    sensor_context["transform_contract"] = {
        **sensor_context["transform_contract"],
        "stale_edges": ["odom->base_link"],
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_transform_contract",
            payload={"sensor_context": sensor_context},
        )
    )

    validation = outcome.payload["validation"]
    assert outcome.status == "blocked"
    assert validation["status"] == "blocked"
    assert validation["stale_edges"] == ["odom->base_link"]
    assert {item["code"] for item in validation["diagnostics"]} == {
        "transform_stale"
    }


def test_ground_robotics_provider_validate_transform_contract_requires_contract():
    provider = GroundRoboticsCvAgentProvider()
    sensor_context = _sensor_context()
    sensor_context.pop("transform_contract")

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_transform_contract",
            payload={"sensor_context": sensor_context},
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.ground_robotics.transform_contract_invalid"
    )
    assert "transform_contract" in outcome.diagnostics[0]["message"]


def test_ground_robotics_provider_explain_traversability_preserves_unknown_cells():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.explain_traversability",
            payload={
                "run": {
                    "cv_mode": "ground_robotics",
                    "run_id": "ground_run_traversability",
                    "artifact_refs": {
                        "traversability": "artifacts/traversability.jsonl",
                    },
                    "outputs": {
                        "traversability": [
                            {
                                "cell_id": "free_1",
                                "class": "traversable",
                                "artifact_ref": "artifacts/traversability.jsonl",
                            },
                            {"cell_id": "blocked_1", "class": "blocked"},
                            {"cell_id": "unknown_1", "class": "unknown"},
                        ],
                        "unknown_policy": "preserve_unknown",
                        "traversability_constraints": {
                            "max_slope_deg": 18,
                            "max_step_height_m": 0.12,
                            "robot_geometry_ref": "artifacts/robot_geometry.json",
                            "raw_grid": [[0, 1]],
                        },
                    },
                }
            },
        )
    )

    summary = outcome.payload["traversability_summary"]
    assert outcome.status == "preview"
    assert summary["count"] == 3
    assert summary["traversable_count"] == 1
    assert summary["blocked_count"] == 1
    assert summary["unknown_count"] == 1
    assert summary["unknown_policy"] == "preserve_unknown"
    assert "raw_grid" not in summary["constraints"]
    assert summary["artifact_refs"] == ["artifacts/traversability.jsonl"]


def test_ground_robotics_provider_explain_localization_summarizes_pose_state():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.explain_localization",
            payload={
                "run": {
                    "cv_mode": "ground_robotics",
                    "run_id": "ground_run_localization",
                    "localization_state": "tracking",
                    "artifact_refs": {
                        "trajectory": "artifacts/trajectory.jsonl",
                        "pose_graph": "artifacts/pose_graph.json",
                    },
                    "outputs": {
                        "localization": {
                            "tracking_status": "tracking",
                            "scale_status": "metric",
                            "poses": [{"pose_id": "p1"}, {"pose_id": "p2"}],
                            "loop_closures": [{"id": "lc1"}],
                            "relocalization_events": [{"id": "reloc1"}],
                            "uncertainty_status": "bounded",
                        }
                    },
                    "diagnostics": [{"code": "localization_drift_warning"}],
                }
            },
        )
    )

    summary = outcome.payload["localization_summary"]
    assert outcome.status == "preview"
    assert summary["state"] == "tracking"
    assert summary["scale_status"] == "metric"
    assert summary["pose_count"] == 2
    assert summary["loop_closure_count"] == 1
    assert summary["relocalization_count"] == 1
    assert summary["artifact_refs"] == [
        "artifacts/trajectory.jsonl",
        "artifacts/pose_graph.json",
    ]
    assert outcome.payload["diagnostic_codes"] == ["localization_drift_warning"]


def test_ground_robotics_provider_explain_map_returns_redacted_map_summary():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.explain_map",
            payload={
                "run": {
                    "cv_mode": "ground_robotics",
                    "run_id": "ground_run_map",
                    "map_state": "ready",
                    "artifact_refs": {"map": "artifacts/map.json"},
                    "outputs": {
                        "map_summary": {
                            "map_id": "map_1",
                            "frame_id": "map",
                            "resolution": 0.05,
                            "unknown_policy": "preserve_unknown",
                            "unknown_cell_count": 42,
                            "free_cell_count": 100,
                            "occupied_cell_count": 8,
                            "raw_cells": [0, -1, 100],
                        }
                    },
                }
            },
        )
    )

    summary = outcome.payload["map_summary"]
    assert outcome.status == "preview"
    assert summary["state"] == "ready"
    assert summary["frame_id"] == "map"
    assert summary["unknown_policy"] == "preserve_unknown"
    assert summary["unknown_cell_count"] == 42
    assert summary["artifact_refs"] == ["artifacts/map.json"]
    assert "raw_cells" not in summary


def test_ground_robotics_provider_explain_traversability_blocks_missing_output():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.explain_traversability",
            payload={"run": {"cv_mode": "ground_robotics", "run_id": "empty"}},
        )
    )

    assert outcome.status == "blocked"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.ground_robotics.traversability_unavailable"
    )


def test_ground_robotics_provider_summarize_run_returns_read_only_summary():
    provider = GroundRoboticsCvAgentProvider()
    package = _markup_package()
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_summary",
        "source_id": "robot_run_assistant",
        "artifact_ref": package.refs[0].source_artifact_ref,
        "markup_candidate_id": package.refs[0].markup_candidate_id,
        "decision": "accepted",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.summarize_run",
            payload={
                "run": {
                    "cv_mode": "ground_robotics",
                    "run_id": "ground_run_001",
                    "status": "needs_review",
                    "source_id": "robot_run_assistant",
                    "artifact_refs": {
                        "obstacles": "artifacts/obstacles.jsonl",
                        "map": "artifacts/map.json",
                    },
                    "diagnostics": [{"code": "tf_stale"}],
                    "outputs": {
                        "obstacles": [{"obstacle_id": "obs_1"}],
                        "tracks": [{"track_id": "track_1"}],
                        "traversability": [{"cell_id": "cell_1"}],
                    },
                },
                "markup_refs": package.to_dict(),
                "review": review,
            },
        )
    )

    summary = outcome.payload["run_summary"]
    assert outcome.status == "preview"
    assert summary["run_id"] == "ground_run_001"
    assert summary["status"] == "needs_review"
    assert summary["artifact_count"] == 2
    assert summary["diagnostic_count"] == 1
    assert summary["obstacle_count"] == 1
    assert summary["track_count"] == 1
    assert summary["traversability_count"] == 1
    assert summary["markup_candidate_count"] == 1
    assert summary["review_state"] == "accepted"


def test_ground_robotics_provider_summarize_run_rejects_wrong_cv_mode():
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.summarize_run",
            payload={
                "run": {
                    "cv_mode": "uav",
                    "run_id": "wrong_mode",
                    "status": "done",
                }
            },
        )
    )

    assert outcome.status == "failed"
    assert outcome.diagnostics[0]["code"] == (
        "agent.cv.ground_robotics.context_missing"
    )
    assert "cv_mode" in outcome.diagnostics[0]["message"]


def test_ground_robotics_provider_create_review_draft_validates_markup_refs():
    provider = GroundRoboticsCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_agent_draft",
        "source_id": "robot_run_assistant",
        "artifact_ref": ref.source_artifact_ref,
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.create_review_draft",
            payload={
                "markup_refs": package.to_dict(),
                "review_draft": review,
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.create_review_draft",
    )


def test_ground_robotics_provider_create_review_draft_rejects_markup_mismatch():
    provider = GroundRoboticsCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_assistant_mismatch",
        "source_id": "other_source",
        "artifact_ref": ref.source_artifact_ref,
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
    }

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.create_review_draft",
            payload={
                "markup_refs": package.to_dict(),
                "review_draft": review,
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.create_review_draft",
    )


def test_ground_robotics_provider_prepare_markup_promotion_patch_returns_project_patch():
    provider = GroundRoboticsCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_assistant",
        "source_id": "robot_run_assistant",
        "artifact_ref": ref.source_artifact_ref,
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "accepted",
        "notes": "Promote obstacle.",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "markup_refs": package.to_dict(),
                "markup_refs_ref": "sources/robot_run_assistant/artifacts/markup_refs.json",
                "review_decision": review,
                "element_id": "ground_obstacle_001",
            },
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_markup_promotion_patch",
    )


def test_ground_robotics_provider_prepare_markup_promotion_patch_rejects_unaccepted_review():
    provider = GroundRoboticsCvAgentProvider()
    package = _markup_package()
    ref = package.refs[0]
    review = {
        "schema_version": "ground-robotics-review-decision.v1",
        "decision_id": "review_ground_rejected",
        "source_id": "robot_run_assistant",
        "artifact_ref": ref.source_artifact_ref,
        "markup_candidate_id": ref.markup_candidate_id,
        "decision": "rejected",
    }
    revision = provider.build_snapshot(
        markup_refs=package,
        review=review,
    )["context_revision"]

    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.ground_robotics.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={"markup_refs": package.to_dict(), "review_decision": review},
        )
    )

    _assert_ground_robotics_workflow_blocked(
        outcome,
        "cv.ground_robotics.prepare_markup_promotion_patch",
    )
