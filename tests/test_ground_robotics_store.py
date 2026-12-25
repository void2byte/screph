import hashlib
import json
from types import SimpleNamespace

import pytest

from screen_selector.cv.ground_robotics.domain.markup import (
    map_ground_robotics_evidence_to_markup_refs,
)
from screen_selector.cv.ground_robotics.domain.review import (
    GroundRoboticsReviewDecision,
)
from screen_selector.cv.ground_robotics.domain.runs import GroundRoboticsCvRun
from screen_selector.cv.ground_robotics.store import GroundRoboticsMarkupStore
from screen_selector.cv.ground_robotics.adapters import (
    GroundRoboticsMcapWriterScaffold,
    ROS2_PROHIBITED_CAPABILITIES,
    build_ground_robotics_readonly_live_sensor_context,
)
from screen_selector.cv.panel.ground_robotics_workspace import (
    apply_ground_robotics_cv_export_draft,
    ground_robotics_workspace_snapshot,
    list_ground_robotics_cv_sensor_context_evidence,
    preflight_ground_robotics_cv_mcap_replay_export,
    prepare_ground_robotics_cv_markup_promotion_patch,
    prepare_ground_robotics_cv_export_draft,
    persist_ground_robotics_cv_sensor_context_evidence,
    select_ground_robotics_cv_sensor_context_evidence,
)


@pytest.fixture(autouse=True)
def _enable_ground_robotics_dev_workspace(monkeypatch):
    monkeypatch.setenv("SCREPH_GROUND_ROBOTICS_ENABLE_DEV_WORKSPACE", "1")


def _package(source_id: str = "robot_store_run"):
    return map_ground_robotics_evidence_to_markup_refs(
        {
            "obstacles": [
                {
                    "obstacle_id": "obs_store",
                    "frame_id": "frame_1",
                    "bbox": {"x": 8, "y": 10, "w": 18, "h": 20},
                }
            ]
        },
        source_id=source_id,
        artifact_refs={"obstacles": "artifacts/obstacles.jsonl"},
    )


def test_ground_robotics_workspace_mutations_require_dev_workspace_flag(monkeypatch):
    monkeypatch.delenv("SCREPH_GROUND_ROBOTICS_ENABLE_DEV_WORKSPACE", raising=False)

    with pytest.raises(RuntimeError, match="ground_robotics_mode_deferred"):
        prepare_ground_robotics_cv_export_draft(SimpleNamespace())


def _accepted_review(
    *,
    decision_id: str = "review_ground_store",
    source_id: str = "robot_store_run",
) -> GroundRoboticsReviewDecision:
    return GroundRoboticsReviewDecision(
        decision_id=decision_id,
        source_id=source_id,
        artifact_ref="artifacts/obstacles.jsonl",
        markup_candidate_id=f"ground_robotics:{source_id}:obstacle:obs_store",
        decision="accepted",
        notes="checked",
    )


def _export_draft(
    *,
    session_id: str,
    markup_refs_ref: str,
    review_id: str = "review_ground_store",
) -> dict:
    return {
        "schema_version": "ground-robotics-cv-export-manifest.v1",
        "session_id": session_id,
        "run_id": "run_ground_store",
        "run_ref": "runs/run_ground_store/run.json",
        "plan_ref": "plans/ground-plan-workspace.json",
        "sensor_bundle_ref": "sources/robot_store_run/sensor_bundle.json",
        "source_refs": ["sources/robot_store_run/sensor_bundle.json"],
        "artifacts": [
            {
                "artifact_key": "mcap_replay",
                "artifact_ref": "exports/run_ground_store/replay.mcap",
                "artifact_role": "mcap_replay",
                "format": "mcap",
                "media_type": "application/mcap",
            }
        ],
        "review_required": True,
        "review_decision_refs": [f"review/decisions.jsonl#{review_id}"],
        "markup_refs_ref": markup_refs_ref,
        "type_catalog_id": "ground_robotics",
        "publishes_control": False,
    }


def _write_export_artifact(
    store: GroundRoboticsMarkupStore,
    draft: dict,
    *,
    artifact_index: int = 0,
    content: bytes = b"ground robotics replay",
) -> None:
    artifact = draft["artifacts"][artifact_index]
    artifact_path = store.root / artifact["artifact_ref"]
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_bytes(content)


def _persist_export_sensor_context(
    store: GroundRoboticsMarkupStore,
    *,
    source_id: str = "robot_store_run",
) -> str:
    return store.persist_sensor_context_evidence(
        source_id=source_id,
        sensor_context={
            "cv_mode": "ground_robotics",
            "source_id": source_id,
            "sensor_bundle_ref": f"sources/{source_id}/sensor_bundle.json",
            "streams": [],
            "time_contract": {"clock_domains": ["robot_clock"], "sync_status": "ok"},
            "transform_contract": {
                "required_frames": ["base_link", "odom", "map"],
                "missing_edges": [],
                "stale_edges": [],
            },
            "calibration_status": "valid",
        },
    )


class _FakeMcapWriterBackend:
    def __init__(
        self,
        *,
        content: bytes = b"mcap replay",
        artifact_overrides: dict | None = None,
    ) -> None:
        self.content = content
        self.artifact_overrides = dict(artifact_overrides or {})
        self.calls = []

    def write_mcap_replay(self, *, run_payload: dict, run_ref: str, root):
        self.calls.append(
            {
                "run_id": run_payload.get("run_id"),
                "run_ref": run_ref,
                "root": root,
            }
        )
        artifact_ref = "runs/run_ground_store/exports/replay.mcap"
        path = root / artifact_ref
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.content)
        artifact = {
            "artifact_key": "mcap_replay",
            "artifact_ref": artifact_ref,
            "artifact_role": "mcap_replay",
            "format": "mcap",
            "media_type": "application/mcap",
            "review_required": True,
        }
        artifact.update(self.artifact_overrides)
        return artifact


def _plan_draft() -> dict:
    return {
        "schema_version": "ground-robot-cv-plan.v1",
        "cv_mode": "ground_robotics",
        "plan_id": "ground-plan-workspace",
        "sensor_bundle_ref": "sources/robot_store_run/sensor_bundle.json",
        "control_policy": "no_direct_control",
        "actions": [
            {
                "action_id": "inspect-traversability",
                "action_type": "inspect_traversability",
                "steps": [
                    {"step_id": "gray", "step_type": "preprocess_grayscale"},
                    {"step_id": "morph", "step_type": "morph"},
                ],
            }
        ],
    }


def _run_payload() -> dict:
    return {
        "schema_version": "ground-robotics-cv-run.v1",
        "cv_mode": "ground_robotics",
        "run_id": "run_ground_store",
        "plan_id": "ground-plan-workspace",
        "source_id": "robot_store_run",
        "status": "needs_review",
        "source_bundle_ref": "sources/robot_store_run/sensor_bundle.json",
        "inputs": [{"source_ref": "frame_1", "timestamp_ns": 1000}],
        "outputs": {
            "obstacles": [
                {
                    "obstacle_id": "obs_store",
                    "frame_id": "camera_front",
                    "bbox": {"x": 8, "y": 10, "w": 18, "h": 20},
                }
            ],
            "tracks": [{"track_id": "track_store", "frame_id": "camera_front"}],
            "trajectory": [
                {
                    "timestamp_ns": 1000,
                    "frame_id": "map",
                    "child_frame_id": "base_link",
                    "transform_ref": "calibration/transform_tree.json",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 0.0,
                    "qx": 0.0,
                    "qy": 0.0,
                    "qz": 0.0,
                    "qw": 1.0,
                }
            ],
            "occupancy_grid": {
                "frame_id": "map",
                "resolution": 0.05,
                "origin": {"x": 0.0, "y": 0.0, "yaw": 0.0},
                "unknown_policy": "preserve_unknown",
                "transform_ref": "calibration/transform_tree.json",
            },
            "pointclouds": [
                {
                    "point_id": "pt_1",
                    "frame_id": "lidar",
                    "timestamp_ns": 1000,
                    "transform_ref": "calibration/transform_tree.json",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "rgb": {"r": 255, "g": 128, "b": 0},
                },
                {
                    "point_id": "pt_2",
                    "frame_id": "lidar",
                    "timestamp_ns": 1000,
                    "transform_ref": "calibration/transform_tree.json",
                    "x": 4.0,
                    "y": 5.0,
                    "z": 6.0,
                },
            ],
        },
        "diagnostics": [{"code": "needs_review"}],
        "traces": [{"step_id": "detect", "status": "completed"}],
        "sync_groups": [{"group_id": "sync_1", "status": "ok"}],
    }


def _live_sensor_context() -> dict:
    return build_ground_robotics_readonly_live_sensor_context(
        {
            "source_id": "robot_store_run",
            "sensor_bundle_ref": "sources/robot_store_run/sensor_bundle.json",
            "ros2_adapter_contract": {
                "adapter_id": "ros2-readonly-store",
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
            },
            "streams": [
                {
                    "stream_id": "front_rgb",
                    "kind": "rgb",
                    "frame_id": "camera_front",
                    "clock_domain": "robot_clock",
                    "artifact_ref": "artifacts/front_rgb.index.json",
                    "topic": "/camera/front/image_raw",
                    "message_type": "sensor_msgs/msg/Image",
                }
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
            "nav2_requests": [
                {
                    "service": "/global_costmap/get_costmap",
                    "message_type": "nav2_msgs/srv/GetCostmap",
                    "evidence_ref": "sources/nav2/global_costmap_snapshot.json",
                }
            ],
        }
    )


def test_ground_robotics_store_persists_markup_refs_and_manifest(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_store",
    )
    package = _package()

    stored = store.persist_markup_refs(package)
    loaded = store.read_markup_refs(source_id="robot_store_run")
    manifest = store.read_manifest()

    assert stored.source_id == "robot_store_run"
    assert stored.markup_refs_ref == (
        "sources/robot_store_run/artifacts/markup_refs.json"
    )
    assert loaded.to_dict() == package.to_dict()
    assert manifest["schema_version"] == "ground-robotics-session.v1"
    assert manifest["cv_mode"] == "ground_robotics"
    assert manifest["sources"] == ["robot_store_run"]
    assert manifest["markup_refs_by_source"] == {
        "robot_store_run": stored.markup_refs_ref
    }


def test_ground_robotics_store_review_append_is_append_only(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_review",
    )
    stored = store.persist_markup_refs(_package())
    markup_path = store.root / stored.markup_refs_ref
    markup_before = markup_path.read_bytes()
    decision = GroundRoboticsReviewDecision(
        decision_id="review_ground_store",
        source_id="robot_store_run",
        artifact_ref="artifacts/obstacles.jsonl",
        markup_candidate_id="ground_robotics:robot_store_run:obstacle:obs_store",
        decision="accepted",
        notes="checked",
    )

    resolved = store.append_review_decision(decision)
    decisions_path = store.root / "review" / "decisions.jsonl"
    rows = [
        json.loads(line)
        for line in decisions_path.read_text(encoding="utf-8").splitlines()
    ]

    assert resolved.decision_id == decision.decision_id
    assert resolved.metadata["review_target"]["target_kind"] == "markup_candidate_ref"
    assert resolved.metadata["review_target"]["target_ref"] == (
        "ground_robotics:robot_store_run:obstacle:obs_store"
    )
    assert resolved.metadata["review_target"]["artifact_ref"] == (
        "artifacts/obstacles.jsonl"
    )
    assert resolved.metadata["review_target"]["source_ref"] == "robot_store_run"
    assert rows[0]["decision_id"] == "review_ground_store"
    assert rows[0]["metadata"]["review_target"]["target_kind"] == (
        "markup_candidate_ref"
    )
    assert store.list_review_decisions() == (resolved,)
    assert markup_path.read_bytes() == markup_before


def test_ground_robotics_store_rejects_unknown_review_artifact(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_review_invalid",
    )
    store.persist_markup_refs(_package())

    with pytest.raises(ValueError, match="artifact_ref does not belong"):
        store.append_review_decision(
            GroundRoboticsReviewDecision(
                decision_id="review_ground_bad_artifact",
                source_id="robot_store_run",
                artifact_ref="artifacts/other.jsonl",
                markup_candidate_id="ground_robotics:robot_store_run:obstacle:obs_store",
                decision="accepted",
            )
        )


def test_ground_robotics_store_builds_promotion_patch_after_accepted_review(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_promote",
    )
    store.persist_markup_refs(_package())
    candidate_id = "ground_robotics:robot_store_run:obstacle:obs_store"

    with pytest.raises(ValueError, match="requires an accepted review decision"):
        store.build_markup_promotion_patch(
            source_id="robot_store_run",
            markup_candidate_id=candidate_id,
        )

    store.append_review_decision(
        GroundRoboticsReviewDecision(
            decision_id="review_ground_promote",
            source_id="robot_store_run",
            artifact_ref="artifacts/obstacles.jsonl",
            markup_candidate_id=candidate_id,
            decision="accepted",
            notes="Promote obstacle.",
        )
    )

    patch = store.build_markup_promotion_patch(
        source_id="robot_store_run",
        markup_candidate_id=candidate_id,
        element_id="ground_store_obstacle",
    )

    assert patch["schema_version"] == "ground-robotics-markup-promotion.v1"
    assert patch["markup_refs_ref"] == (
        "sources/robot_store_run/artifacts/markup_refs.json"
    )
    assert patch["element_id"] == "ground_store_obstacle"
    assert patch["markup_candidate_id"] == candidate_id
    assert patch["decision_id"] == "review_ground_promote"
    element = patch["operations"][0]["payload"]
    assert element["id"] == "ground_store_obstacle"
    assert element["type_catalog_id"] == "ground_robotics"
    assert element["type_id"] == "OBSTACLE"
    assert element["description_human"] == "Promote obstacle."
    assert element["properties"]["markup_refs_ref"] == (
        "sources/robot_store_run/artifacts/markup_refs.json"
    )
    assert element["properties"]["mode_package_ref"] == (
        "sources/robot_store_run/artifacts/markup_refs.json"
    )


def test_ground_robotics_workspace_prepares_promotion_from_persisted_store(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace",
    )
    stored = store.persist_markup_refs(_package())
    candidate_id = "ground_robotics:robot_store_run:obstacle:obs_store"
    store.append_review_decision(
        GroundRoboticsReviewDecision(
            decision_id="review_ground_workspace",
            source_id="robot_store_run",
            artifact_ref="artifacts/obstacles.jsonl",
            markup_candidate_id=candidate_id,
            decision="accepted",
            notes="Promote workspace obstacle.",
        )
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace",
    )

    patch = prepare_ground_robotics_cv_markup_promotion_patch(panel)

    assert patch["markup_refs_ref"] == stored.markup_refs_ref
    assert patch["markup_candidate_id"] == candidate_id
    assert patch["decision_id"] == "review_ground_workspace"
    element = patch["operations"][0]["payload"]
    assert element["properties"]["markup_refs_ref"] == (
        stored.markup_refs_ref
    )
    assert element["properties"]["mode_package_ref"] == (
        stored.markup_refs_ref
    )
    assert panel.ground_robotics_cv_markup_refs["source_id"] == "robot_store_run"
    assert panel.ground_robotics_cv_review_decision["decision"] == "accepted"


def test_ground_robotics_workspace_snapshot_includes_plan_surface():
    panel = SimpleNamespace(ground_robotics_cv_plan=_plan_draft())

    snapshot = ground_robotics_workspace_snapshot(panel)

    assert snapshot["plan"]["available"] is True
    assert snapshot["plan"]["plan_id"] == "ground-plan-workspace"
    assert snapshot["plan"]["action_count"] == 1
    assert snapshot["plan"]["step_count"] == 2
    assert snapshot["plan"]["validation_codes"] == []


def test_ground_robotics_store_persists_live_sensor_context_evidence(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_live_context",
    )
    sensor_context = _live_sensor_context()

    ref = store.persist_sensor_context_evidence(
        source_id="robot_store_run",
        sensor_context=sensor_context,
    )
    loaded = store.read_sensor_context_evidence(source_id="robot_store_run")
    manifest = store.read_manifest()

    assert ref == "sources/robot_store_run/sensor_bundle.json"
    assert loaded == sensor_context
    assert loaded["source_kind"] == "ros2_readonly_live"
    assert loaded["nav2_requests"][0]["evidence_ref"] == (
        "sources/nav2/global_costmap_snapshot.json"
    )
    assert manifest["source_bundle_refs"] == [ref]
    assert manifest["sources"] == ["robot_store_run"]
    assert manifest["markup_refs_by_source"] == {}


def test_ground_robotics_store_reads_latest_sensor_context_evidence(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_live_context_latest",
    )
    first = {**_live_sensor_context(), "source_id": "robot_store_run_a"}
    first["sensor_bundle_ref"] = "sources/robot_store_run_a/sensor_bundle.json"
    second = {**_live_sensor_context(), "source_id": "robot_store_run_b"}
    second["sensor_bundle_ref"] = "sources/robot_store_run_b/sensor_bundle.json"

    store.persist_sensor_context_evidence(
        source_id="robot_store_run_a",
        sensor_context=first,
    )
    latest_ref = store.persist_sensor_context_evidence(
        source_id="robot_store_run_b",
        sensor_context=second,
    )

    source_id, ref, payload = store.latest_sensor_context_evidence()
    assert source_id == "robot_store_run_b"
    assert ref == latest_ref
    assert payload == second


def test_ground_robotics_store_lists_sensor_context_evidence(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_live_context_list",
    )
    first = {**_live_sensor_context(), "source_id": "robot_store_run_a"}
    first["sensor_bundle_ref"] = "sources/robot_store_run_a/sensor_bundle.json"
    second = {**_live_sensor_context(), "source_id": "robot_store_run_b"}
    second["sensor_bundle_ref"] = "sources/robot_store_run_b/sensor_bundle.json"
    store.persist_sensor_context_evidence(
        source_id="robot_store_run_a",
        sensor_context=first,
    )
    store.persist_sensor_context_evidence(
        source_id="robot_store_run_b",
        sensor_context=second,
    )

    rows = store.list_sensor_context_evidence()

    assert [item["source_id"] for item in rows] == [
        "robot_store_run_a",
        "robot_store_run_b",
    ]
    assert rows[0]["sensor_bundle_ref"] == (
        "sources/robot_store_run_a/sensor_bundle.json"
    )
    assert rows[0]["stream_count"] == 1


def test_ground_robotics_store_sensor_context_evidence_is_immutable(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_live_context_immutable",
    )
    sensor_context = _live_sensor_context()
    store.persist_sensor_context_evidence(
        source_id="robot_store_run",
        sensor_context=sensor_context,
    )
    changed = {**sensor_context, "calibration_status": "invalid"}

    with pytest.raises(FileExistsError, match="different content"):
        store.persist_sensor_context_evidence(
            source_id="robot_store_run",
            sensor_context=changed,
        )


def test_ground_robotics_store_sensor_context_evidence_rejects_raw_payload(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_live_context_raw",
    )
    sensor_context = {**_live_sensor_context(), "raw_images": [{"bytes": "no"}]}

    with pytest.raises(ValueError, match="raw_sensor_payload_prohibited"):
        store.persist_sensor_context_evidence(
            source_id="robot_store_run",
            sensor_context=sensor_context,
        )


def test_ground_robotics_store_reuses_live_sensor_context_for_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_live_context_run",
    )
    sensor_context = _live_sensor_context()
    source_ref = store.persist_sensor_context_evidence(
        source_id="robot_store_run",
        sensor_context=sensor_context,
    )

    stored = store.persist_run(
        _run_payload(),
        plan=_plan_draft(),
        source_bundle=sensor_context,
    )
    persisted_run = store.read_run(run_id="run_ground_store")

    assert stored.source_bundle_ref == source_ref
    assert persisted_run["source_bundle_ref"] == source_ref
    assert store.read_manifest()["source_bundle_refs"] == [source_ref]


def test_ground_robotics_workspace_persists_sensor_context_evidence(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_live_context",
    )
    class _Bridge:
        def __init__(self) -> None:
            self.payloads = []

        def publish_ground_robotics_context_updated(self, payload):
            self.payloads.append(payload)

    bridge = _Bridge()
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_live_context",
        ai_agent_cv_signal_bridge=bridge,
    )

    result = persist_ground_robotics_cv_sensor_context_evidence(
        panel,
        _live_sensor_context(),
    )
    snapshot = ground_robotics_workspace_snapshot(panel)

    assert result["source_id"] == "robot_store_run"
    assert result["sensor_bundle_ref"] == "sources/robot_store_run/sensor_bundle.json"
    assert panel.ground_robotics_cv_sensor_context_ref == result["sensor_bundle_ref"]
    assert snapshot["sensor"]["available"] is True
    assert snapshot["sensor"]["source_kind"] == "ros2_readonly_live"
    assert snapshot["sensor"]["stream_count"] == 1
    assert snapshot["sensor"]["sync_status"] == "ok"
    assert store.read_sensor_context_evidence(source_id="robot_store_run") == (
        result["sensor_context"]
    )
    assert bridge.payloads == [
        {
            "source_id": "robot_store_run",
            "sensor_bundle_ref": "sources/robot_store_run/sensor_bundle.json",
            "sensor_context_ref": "sources/robot_store_run/sensor_bundle.json",
            "update_reason": "sensor_context_evidence_persisted",
        }
    ]


def test_ground_robotics_workspace_builds_and_persists_live_context_source(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_live_source",
    )
    source_payload = _live_sensor_context()
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_live_source",
        ground_robotics_cv_live_context_source={
            "source_id": source_payload["source_id"],
            "sensor_bundle_ref": source_payload["sensor_bundle_ref"],
            "ros2_adapter_contract": source_payload["ros2_adapter_contract"],
            "streams": source_payload["streams"],
            "time_contract": source_payload["time_contract"],
            "transform_contract": source_payload["transform_contract"],
            "calibration_status": source_payload["calibration_status"],
            "robot_geometry_ref": source_payload["robot_geometry_ref"],
            "depth_scale_type": source_payload["depth_scale_type"],
            "artifact_refs": source_payload["artifact_refs"],
            "nav2_requests": source_payload["nav2_requests"],
        },
    )

    result = persist_ground_robotics_cv_sensor_context_evidence(panel)
    snapshot = ground_robotics_workspace_snapshot(panel)

    assert result["sensor_bundle_ref"] == "sources/robot_store_run/sensor_bundle.json"
    assert panel.ground_robotics_cv_sensor_context["source_kind"] == (
        "ros2_readonly_live"
    )
    assert snapshot["sensor"]["sensor_bundle_ref"] == result["sensor_bundle_ref"]


def test_ground_robotics_workspace_restores_latest_sensor_context_without_source_id(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_restore_latest",
    )
    sensor_context = _live_sensor_context()
    source_ref = store.persist_sensor_context_evidence(
        source_id="robot_store_run",
        sensor_context=sensor_context,
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_restore_latest",
    )

    snapshot = ground_robotics_workspace_snapshot(panel)

    assert snapshot["sensor"]["available"] is True
    assert snapshot["sensor"]["sensor_bundle_ref"] == source_ref
    assert panel.ground_robotics_cv_source_id == "robot_store_run"
    assert panel.ground_robotics_cv_sensor_context_ref == source_ref


def test_ground_robotics_workspace_requires_source_selection_for_multiple_contexts(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_requires_source_selection",
    )
    first = {**_live_sensor_context(), "source_id": "robot_store_run_a"}
    first["sensor_bundle_ref"] = "sources/robot_store_run_a/sensor_bundle.json"
    second = {**_live_sensor_context(), "source_id": "robot_store_run_b"}
    second["sensor_bundle_ref"] = "sources/robot_store_run_b/sensor_bundle.json"
    store.persist_sensor_context_evidence(
        source_id="robot_store_run_a",
        sensor_context=first,
    )
    store.persist_sensor_context_evidence(
        source_id="robot_store_run_b",
        sensor_context=second,
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_requires_source_selection",
    )

    snapshot = ground_robotics_workspace_snapshot(panel)

    assert snapshot["sensor"]["available"] is False
    assert "source_id is required" in snapshot["sensor"]["error"]
    assert snapshot["sensor"]["candidate_count"] == 2
    assert not hasattr(panel, "ground_robotics_cv_source_id")


def test_ground_robotics_workspace_lists_and_selects_sensor_context(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_select_source",
    )
    first = {**_live_sensor_context(), "source_id": "robot_store_run_a"}
    first["sensor_bundle_ref"] = "sources/robot_store_run_a/sensor_bundle.json"
    second = {**_live_sensor_context(), "source_id": "robot_store_run_b"}
    second["sensor_bundle_ref"] = "sources/robot_store_run_b/sensor_bundle.json"
    store.persist_sensor_context_evidence(
        source_id="robot_store_run_a",
        sensor_context=first,
    )
    selected_ref = store.persist_sensor_context_evidence(
        source_id="robot_store_run_b",
        sensor_context=second,
    )

    class _Bridge:
        def __init__(self) -> None:
            self.payloads = []

        def publish_ground_robotics_context_updated(self, payload):
            self.payloads.append(payload)

    bridge = _Bridge()
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_select_source",
        ai_agent_cv_signal_bridge=bridge,
    )

    rows = list_ground_robotics_cv_sensor_context_evidence(panel)
    result = select_ground_robotics_cv_sensor_context_evidence(
        panel,
        source_id="robot_store_run_b",
    )

    assert [item["source_id"] for item in rows] == [
        "robot_store_run_a",
        "robot_store_run_b",
    ]
    assert result["sensor_bundle_ref"] == selected_ref
    assert panel.ground_robotics_cv_source_id == "robot_store_run_b"
    assert ground_robotics_workspace_snapshot(panel)["sensor"]["source_id"] == (
        "robot_store_run_b"
    )
    assert bridge.payloads == [
        {
            "source_id": "robot_store_run_b",
            "sensor_bundle_ref": selected_ref,
            "sensor_context_ref": selected_ref,
            "update_reason": "sensor_context_evidence_selected",
        }
    ]


def test_ground_robotics_store_persists_run_layout_and_markup_refs(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_run",
    )
    run = GroundRoboticsCvRun.from_dict(_run_payload())

    stored = store.persist_run(
        run,
        plan=_plan_draft(),
        source_bundle={
            "schema_version": "ground-robotics-sensor-bundle.v1",
            "cv_mode": "ground_robotics",
            "source_id": "robot_store_run",
            "streams": [{"stream_id": "front_rgb", "kind": "rgb"}],
        },
    )
    manifest = store.read_manifest()
    persisted_run = store.read_run(run_id="run_ground_store")
    markup_refs = store.read_markup_refs(source_id="robot_store_run")

    assert stored.run_ref == "runs/run_ground_store/run.json"
    assert stored.plan_ref == "plans/ground-plan-workspace.json"
    assert stored.source_bundle_ref == "sources/robot_store_run/sensor_bundle.json"
    assert stored.trace_ref == "runs/run_ground_store/trace.json"
    assert stored.diagnostics_ref == "runs/run_ground_store/diagnostics.jsonl"
    assert stored.sync_groups_ref == "runs/run_ground_store/sync_groups.jsonl"
    assert stored.markup_refs_ref == "runs/run_ground_store/artifacts/markup_refs.json"
    assert manifest["plans"] == [stored.plan_ref]
    assert manifest["runs"] == [stored.run_ref]
    assert manifest["source_bundle_refs"] == [stored.source_bundle_ref]
    assert manifest["markup_refs_by_source"] == {
        "robot_store_run": stored.markup_refs_ref
    }
    assert persisted_run["artifact_refs"]["obstacles"] == "artifacts/obstacles.jsonl"
    assert persisted_run["artifact_refs"]["tracks"] == "artifacts/tracks.jsonl"
    assert persisted_run["artifact_refs"]["trajectory"] == "artifacts/trajectory.jsonl"
    assert persisted_run["artifact_refs"]["occupancy_grid"] == (
        "artifacts/occupancy_grid/metadata.json"
    )
    assert persisted_run["artifact_refs"]["pointclouds"] == "artifacts/pointclouds.jsonl"
    assert markup_refs.refs[0].markup_candidate_id == (
        "ground_robotics:robot_store_run:obstacle:obs_store"
    )
    assert markup_refs.refs[0].source_artifact_ref == "artifacts/obstacles.jsonl"
    assert (store.root / stored.run_ref).exists()
    assert (store.root / stored.trace_ref).exists()
    assert (store.root / stored.diagnostics_ref).exists()
    assert (store.root / stored.sync_groups_ref).exists()


def test_ground_robotics_store_run_persistence_is_immutable(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_run_immutable",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    with pytest.raises(FileExistsError, match="already exists"):
        store.persist_run(_run_payload(), plan=_plan_draft())


def test_ground_robotics_store_persist_run_rejects_plan_sensor_bundle_mismatch(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_run_plan_sensor_mismatch",
    )
    plan = _plan_draft()
    plan["sensor_bundle_ref"] = "sources/other_robot/sensor_bundle.json"
    plan["actions"][0]["source_bundle_ref"] = "sources/other_robot/sensor_bundle.json"

    with pytest.raises(ValueError, match="plan sensor_bundle_ref"):
        store.persist_run(_run_payload(), plan=plan)


def test_ground_robotics_store_exports_persisted_run_artifact(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_run_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_run_export")
    )
    draft = _export_draft(
        session_id="session_ground_run_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"][0].update(
        {
            "artifact_key": "obstacles",
            "artifact_ref": "runs/run_ground_store/artifacts/obstacles.jsonl",
            "artifact_role": "obstacle_evidence_jsonl",
            "format": "jsonl",
            "media_type": "application/x-ndjson",
        }
    )

    export_ref = store.write_export_manifest(draft)
    export = store.read_export_manifest()

    assert export_ref == "exports/export_manifest.json"
    assert export.artifacts[0]["artifact_ref"] == (
        "runs/run_ground_store/artifacts/obstacles.jsonl"
    )
    assert export.artifacts[0]["sha256"]


def test_ground_robotics_store_writes_tum_trajectory_export_from_persisted_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_tum_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_tum_export")
    )

    artifact = store.write_tum_trajectory_export(run_id="run_ground_store")
    draft = _export_draft(
        session_id="session_ground_tum_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"] = [artifact]
    export_ref = store.write_export_manifest(draft)
    export = store.read_export_manifest()
    tum_path = store.root / artifact["artifact_ref"]
    sidecar_path = store.root / artifact["sidecar_ref"]
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))

    assert export_ref == "exports/export_manifest.json"
    assert artifact["artifact_ref"] == "runs/run_ground_store/exports/trajectory.tum"
    assert tum_path.read_text(encoding="utf-8") == (
        "0.000001000 1.000000000 2.000000000 0.000000000 "
        "0.000000000 0.000000000 0.000000000 1.000000000\n"
    )
    assert sidecar["schema_version"] == "ground-robotics-tum-trajectory-sidecar.v1"
    assert sidecar["source_artifact_ref"] == "artifacts/trajectory.jsonl"
    assert export.artifacts[0]["sha256"] == hashlib.sha256(
        tum_path.read_bytes()
    ).hexdigest()
    assert export.artifacts[0]["sidecar_integrity"]["sidecar_ref"] == {
        "ref": artifact["sidecar_ref"],
        "sha256": hashlib.sha256(sidecar_path.read_bytes()).hexdigest(),
        "size_bytes": sidecar_path.stat().st_size,
    }
    assert store.read_export_projection_manifest().format_mappings[0][
        "internal_output"
    ] == "PoseTrajectory"


def test_ground_robotics_store_writes_kitti_pose_export_from_persisted_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_kitti_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_kitti_export")
    )

    artifact = store.write_kitti_pose_export(run_id="run_ground_store")
    draft = _export_draft(
        session_id="session_ground_kitti_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"] = [artifact]
    store.write_export_manifest(draft)
    kitti_path = store.root / artifact["artifact_ref"]
    sidecar_path = store.root / artifact["sidecar_ref"]
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))

    assert artifact["artifact_ref"] == "runs/run_ground_store/exports/poses_kitti.txt"
    assert kitti_path.read_text(encoding="utf-8") == (
        "1.000000000 0.000000000 0.000000000 1.000000000 "
        "0.000000000 1.000000000 0.000000000 2.000000000 "
        "0.000000000 0.000000000 1.000000000 0.000000000\n"
    )
    assert sidecar["schema_version"] == "ground-robotics-kitti-pose-sidecar.v1"
    assert sidecar["source_artifact_ref"] == "artifacts/trajectory.jsonl"
    assert sidecar["pose_format"] == "row_major_3x4"
    assert store.read_export_projection_manifest().format_mappings[0][
        "internal_output"
    ] == "PoseTrajectory"


def test_ground_robotics_store_kitti_export_requires_nonzero_quaternion(tmp_path):
    payload = _run_payload()
    payload["outputs"]["trajectory"][0]["qw"] = 0.0
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_kitti_invalid",
    )
    store.persist_run(payload, plan=_plan_draft())

    with pytest.raises(ValueError, match="non-zero quaternion"):
        store.write_kitti_pose_export(run_id="run_ground_store")


def test_ground_robotics_store_writes_nav2_map_export_from_persisted_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_nav2_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_nav2_export")
    )

    artifact = store.write_nav2_map_export(run_id="run_ground_store")
    draft = _export_draft(
        session_id="session_ground_nav2_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"] = [artifact]
    store.write_export_manifest(draft)
    yaml_path = store.root / artifact["artifact_ref"]
    sidecar_path = store.root / artifact["sidecar_ref"]
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))

    assert artifact["artifact_ref"] == "runs/run_ground_store/exports/nav2_map/map.yaml"
    assert "resolution: 0.050000000" in yaml_path.read_text(encoding="utf-8")
    assert "origin: [0.000000000, 0.000000000, 0.000000000]" in yaml_path.read_text(
        encoding="utf-8"
    )
    assert sidecar["schema_version"] == "ground-robotics-nav2-map-sidecar.v1"
    assert sidecar["unknown_preserved"] is True
    assert sidecar["source_artifact_ref"] == "artifacts/occupancy_grid/metadata.json"
    assert store.read_export_projection_manifest().format_mappings[0][
        "internal_output"
    ] == "OccupancyGrid2D"


def test_ground_robotics_store_nav2_export_requires_unknown_preservation(tmp_path):
    payload = _run_payload()
    payload["outputs"]["occupancy_grid"]["unknown_policy"] = "unknown_as_free"
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_nav2_invalid",
    )
    store.persist_run(payload, plan=_plan_draft())

    with pytest.raises(ValueError, match="unknown occupancy preservation"):
        store.write_nav2_map_export(run_id="run_ground_store")


def test_ground_robotics_store_writes_pcd_pointcloud_export_from_persisted_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_pcd_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_pcd_export")
    )

    artifact = store.write_pcd_pointcloud_export(run_id="run_ground_store")
    draft = _export_draft(
        session_id="session_ground_pcd_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"] = [artifact]
    store.write_export_manifest(draft)
    pcd_path = store.root / artifact["artifact_ref"]
    sidecar_path = store.root / artifact["sidecar_ref"]
    pcd_text = pcd_path.read_text(encoding="utf-8")
    sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))

    assert artifact["artifact_ref"] == "runs/run_ground_store/exports/pointclouds.pcd"
    assert "FIELDS x y z rgb" in pcd_text
    assert "POINTS 2" in pcd_text
    assert "1.000000000 2.000000000 3.000000000 16744448" in pcd_text
    assert sidecar["schema_version"] == "ground-robotics-pcd-pointcloud-sidecar.v1"
    assert sidecar["source_artifact_ref"] == "artifacts/pointclouds.jsonl"
    assert sidecar["frame_id"] == "lidar"
    assert store.read_export_projection_manifest().format_mappings[0][
        "internal_output"
    ] == "PointCloudFrame"


def test_ground_robotics_store_pcd_export_requires_xyz_points(tmp_path):
    payload = _run_payload()
    del payload["outputs"]["pointclouds"][0]["z"]
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_pcd_invalid",
    )
    store.persist_run(payload, plan=_plan_draft())

    with pytest.raises(ValueError, match="requires x, y and z"):
        store.write_pcd_pointcloud_export(run_id="run_ground_store")


def test_ground_robotics_store_writes_metrics_report_export_from_persisted_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_metrics_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())

    artifact = store.write_metrics_report_export(run_id="run_ground_store")
    draft = _export_draft(
        session_id="session_ground_metrics_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id="",
    )
    draft["review_required"] = False
    draft["review_decision_refs"] = []
    draft["artifacts"] = [artifact]
    store.write_export_manifest(draft)
    report_path = store.root / artifact["artifact_ref"]
    markdown_path = store.root / artifact["markdown_ref"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    markdown = markdown_path.read_text(encoding="utf-8")

    assert artifact["artifact_ref"] == "runs/run_ground_store/exports/metrics_report.json"
    assert artifact["markdown_ref"] == "runs/run_ground_store/exports/metrics_report.md"
    assert store.read_export_manifest().artifacts[0]["sidecar_integrity"][
        "markdown_ref"
    ] == {
        "ref": artifact["markdown_ref"],
        "sha256": hashlib.sha256(markdown_path.read_bytes()).hexdigest(),
        "size_bytes": markdown_path.stat().st_size,
    }
    assert report["schema_version"] == "ground-robotics-metrics-report.v1"
    assert report["counts"]["diagnostics"] == 1
    assert report["counts"]["trajectory_poses"] == 1
    assert report["counts"]["pointcloud_points"] == 2
    assert report["counts"]["obstacles"] == 1
    assert report["trajectory"]["duration_s"] == 0.0
    assert report["occupancy_grid"]["unknown_preserved"] is True
    assert report["evo_evaluation"]["status"] == "not_run_missing_reference"
    assert report["training_performed_by_screph"] is False
    assert "- evo_status: not_run_missing_reference" in markdown
    assert store.read_export_projection_manifest().format_mappings[0][
        "internal_output"
    ] == "GroundRoboticsArtifact"


def test_ground_robotics_store_mcap_export_requires_backend(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_mcap_missing_backend",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    with pytest.raises(RuntimeError, match="requires an explicit writer backend"):
        store.write_mcap_replay_export(run_id="run_ground_store")

    assert not (store.root / "runs" / "run_ground_store" / "exports" / "replay.mcap").exists()


def test_ground_robotics_store_mcap_export_uses_explicit_backend(tmp_path):
    backend = _FakeMcapWriterBackend()
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_mcap_backend",
        mcap_writer_backend=backend,
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_mcap_backend")
    )

    artifact = store.write_mcap_replay_export(run_id="run_ground_store")
    draft = _export_draft(
        session_id="session_ground_mcap_backend",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"] = [artifact]
    export_ref = store.write_export_manifest(draft)
    replay_path = store.root / artifact["artifact_ref"]
    export = store.read_export_manifest()

    assert export_ref == "exports/export_manifest.json"
    assert backend.calls == [
        {
            "run_id": "run_ground_store",
            "run_ref": "runs/run_ground_store/run.json",
            "root": store.root,
        }
    ]
    assert replay_path.read_bytes() == b"mcap replay"
    assert export.artifacts[0]["sha256"] == hashlib.sha256(
        replay_path.read_bytes()
    ).hexdigest()
    assert store.read_export_projection_manifest().format_mappings[0][
        "primary_export"
    ] == "MCAP"


def test_ground_robotics_store_mcap_export_rejects_empty_backend_file(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_mcap_empty_backend",
        mcap_writer_backend=_FakeMcapWriterBackend(content=b""),
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    with pytest.raises(ValueError, match="empty replay file"):
        store.write_mcap_replay_export(run_id="run_ground_store")


def test_ground_robotics_store_mcap_export_rejects_unavailable_scaffold(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_mcap_scaffold",
        mcap_writer_backend=GroundRoboticsMcapWriterScaffold(),
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    with pytest.raises(RuntimeError, match="serialization_not_implemented"):
        store.write_mcap_replay_export(run_id="run_ground_store")


def test_ground_robotics_store_mcap_preflight_reports_schema_channel_plan(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_mcap_preflight",
        mcap_writer_backend=GroundRoboticsMcapWriterScaffold(),
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    report = store.preflight_mcap_replay_export(run_id="run_ground_store")

    assert report["available"] is False
    assert report["capability"]["reason"] == (
        "mcap_schema_channel_serialization_not_implemented"
    )
    assert report["preflight"]["run_id"] == "run_ground_store"
    assert "sensor_stream:/screph/ground_robotics/sensors/frame_1" in (
        report["preflight"]["missing_serializers"]
    )
    assert "trajectory" in report["preflight"]["missing_serializers"]
    assert "diagnostics" not in report["preflight"]["missing_serializers"]
    assert "/tf" in {item["topic"] for item in report["preflight"]["channels"]}
    assert "/screph/ground_robotics/sensors/frame_1" in {
        item["topic"] for item in report["preflight"]["channels"]
    }
    assert "/screph/ground_robotics/sensor_bundle" not in {
        item["topic"] for item in report["preflight"]["channels"]
    }
    assert "/map" in {item["topic"] for item in report["preflight"]["channels"]}
    diagnostics_channel = next(
        item
        for item in report["preflight"]["channels"]
        if item["topic"] == "/screph/ground_robotics/diagnostics"
    )
    assert diagnostics_channel["message_encoding"] == "json"
    trajectory_channel = next(
        item
        for item in report["preflight"]["channels"]
        if item["topic"] == "/screph/ground_robotics/trajectory"
    )
    assert trajectory_channel["message_encoding"] == "cdr"
    assert trajectory_channel["schema_name"] == "nav_msgs/msg/Odometry"


def test_ground_robotics_store_export_manifest_rejects_sidecar_integrity_mismatch(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_sidecar_integrity_mismatch",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_sidecar_mismatch")
    )
    artifact = store.write_tum_trajectory_export(run_id="run_ground_store")
    artifact["sidecar_integrity"] = {
        "sidecar_ref": {
            "ref": artifact["sidecar_ref"],
            "sha256": "0" * 64,
            "size_bytes": 1,
        }
    }
    draft = _export_draft(
        session_id="session_ground_export_sidecar_integrity_mismatch",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"] = [artifact]

    with pytest.raises(ValueError, match="sidecar sha256"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_builds_export_manifest_draft_for_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_builder",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_builder")
    )

    draft = store.build_export_manifest_draft_for_run(
        run_id="run_ground_store",
        formats=("tum", "kitti", "nav2", "pcd", "metrics"),
    )
    export_ref = store.write_export_manifest(draft)
    export = store.read_export_manifest()

    assert export_ref == "exports/export_manifest.json"
    assert draft.markup_refs_ref == stored.markup_refs_ref
    assert draft.review_required is True
    assert draft.review_decision_refs == (
        f"review/decisions.jsonl#{review.decision_id}",
    )
    assert [item["artifact_key"] for item in draft.artifacts] == [
        "tum_trajectory",
        "kitti_poses",
        "nav2_map_yaml",
        "pointclouds_pcd",
        "metrics_report",
    ]
    assert all((store.root / item["artifact_ref"]).exists() for item in draft.artifacts)
    assert export.metadata["requested_formats"] == [
        "tum",
        "kitti",
        "nav2",
        "pcd",
        "metrics",
    ]


def test_ground_robotics_store_builds_metrics_only_export_without_review(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_builder_metrics",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    draft = store.build_export_manifest_draft_for_run(
        run_id="run_ground_store",
        formats=("metrics_report",),
        require_review=False,
    )

    assert draft.review_required is False
    assert draft.review_decision_refs == ()
    assert [item["artifact_key"] for item in draft.artifacts] == ["metrics_report"]


def test_ground_robotics_store_export_builder_rejects_unknown_format(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_builder_bad_format",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    with pytest.raises(ValueError, match="Unsupported Ground Robotics export format"):
        store.build_export_manifest_draft_for_run(
            run_id="run_ground_store",
            formats=("openlabel",),
            require_review=False,
        )


def test_ground_robotics_store_export_builder_surfaces_mcap_backend_blocker(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_builder_mcap",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())

    with pytest.raises(RuntimeError, match="requires an explicit writer backend"):
        store.build_export_manifest_draft_for_run(
            run_id="run_ground_store",
            formats=("mcap_replay",),
            require_review=False,
        )


def test_ground_robotics_store_writes_terminal_export_manifest(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export")
    )
    draft = _export_draft(
        session_id="session_ground_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    _write_export_artifact(store, draft)

    export_ref = store.write_export_manifest(draft)
    loaded = store.read_export_manifest()
    projection = store.read_export_projection_manifest()
    artifact_path = store.root / draft["artifacts"][0]["artifact_ref"]

    assert export_ref == "exports/export_manifest.json"
    assert loaded.run_id == "run_ground_store"
    assert loaded.markup_refs_ref == stored.markup_refs_ref
    assert loaded.review_decision_refs == (
        "review/decisions.jsonl#review_ground_export",
    )
    assert loaded.publishes_control is False
    assert loaded.artifacts[0]["sha256"] == hashlib.sha256(
        artifact_path.read_bytes()
    ).hexdigest()
    assert loaded.artifacts[0]["size_bytes"] == artifact_path.stat().st_size
    assert loaded.metadata["projection_manifest_ref"] == (
        "exports/projection_manifest.json"
    )
    assert projection.export_manifest_ref == "exports/export_manifest.json"
    assert projection.review_decision_refs == (
        "review/decisions.jsonl#review_ground_export",
    )
    assert projection.metadata["run_ref"] == "runs/run_ground_store/run.json"
    assert projection.metadata["plan_ref"] == "plans/ground-plan-workspace.json"
    assert projection.metadata["sensor_bundle_ref"] == (
        "sources/robot_store_run/sensor_bundle.json"
    )
    assert projection.metadata["source_refs"] == [
        "sources/robot_store_run/sensor_bundle.json",
    ]
    assert projection.metadata["markup_refs_ref"] == stored.markup_refs_ref
    assert projection.metadata["known_sidecars"] == [
        "review/decisions.jsonl",
        stored.markup_refs_ref,
        "review/decisions.jsonl#review_ground_export",
    ]
    assert projection.artifacts[0]["artifact_key"] == "mcap_replay"
    assert projection.format_mappings[0]["primary_export"] == "MCAP"
    assert projection.publishes_control is False
    assert (store.root / export_ref).exists()
    assert (store.root / "exports" / "projection_manifest.json").exists()


def test_ground_robotics_store_export_manifest_rejects_mismatched_projection_sidecar(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_projection_mismatch",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_projection_mismatch")
    )
    draft = _export_draft(
        session_id="session_ground_export_projection_mismatch",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    _write_export_artifact(store, draft)
    store.write_export_manifest(draft)

    projection_path = store.root / "exports" / "projection_manifest.json"
    projection_payload = json.loads(projection_path.read_text(encoding="utf-8"))
    projection_payload["metadata"]["sensor_bundle_ref"] = (
        "sources/other_robot/sensor_bundle.json"
    )
    projection_path.write_text(
        json.dumps(projection_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    with pytest.raises(FileExistsError, match="projection manifest"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_requires_known_sensor_bundle_ref(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_unknown_sensor_bundle",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_unknown_sensor_bundle")
    )
    draft = _export_draft(
        session_id="session_ground_export_unknown_sensor_bundle",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["sensor_bundle_ref"] = "sources/other_robot/sensor_bundle.json"
    draft["source_refs"] = ["sources/other_robot/sensor_bundle.json"]
    _write_export_artifact(store, draft)

    with pytest.raises(ValueError, match="sensor_bundle_ref is not known"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_source_refs_include_sensor_bundle(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_source_refs_missing_sensor",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    _persist_export_sensor_context(store, source_id="robot_store_run_secondary")
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_source_refs")
    )
    draft = _export_draft(
        session_id="session_ground_export_source_refs_missing_sensor",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["source_refs"] = ["sources/robot_store_run_secondary/sensor_bundle.json"]
    _write_export_artifact(store, draft)

    with pytest.raises(ValueError, match="source_refs must include sensor_bundle_ref"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_run_ref_matches_persisted_run(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_run_ref_mismatch",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_run_ref_mismatch")
    )
    draft = _export_draft(
        session_id="session_ground_export_run_ref_mismatch",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["run_ref"] = "runs/other_run/run.json"
    _write_export_artifact(store, draft)

    with pytest.raises(ValueError, match="run_ref does not match"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_requires_persisted_run_id(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_unknown_run",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_unknown_run")
    )
    draft = _export_draft(
        session_id="session_ground_export_unknown_run",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["run_id"] = "missing_run"
    draft["run_ref"] = "runs/missing_run/run.json"
    _write_export_artifact(store, draft)

    with pytest.raises(ValueError, match="unknown run_id"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_plan_ref_matches_persisted_run(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_plan_ref_mismatch",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_plan_ref_mismatch")
    )
    draft = _export_draft(
        session_id="session_ground_export_plan_ref_mismatch",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["plan_ref"] = "plans/other_plan.json"
    _write_export_artifact(store, draft)

    with pytest.raises(ValueError, match="plan_ref does not match"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_requires_existing_artifacts(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_missing_artifact",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_missing_artifact")
    )
    draft = _export_draft(
        session_id="session_ground_export_missing_artifact",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )

    with pytest.raises(ValueError, match="does not resolve to an existing file"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_rejects_artifact_ref_escape(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_escape",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_escape")
    )
    draft = _export_draft(
        session_id="session_ground_export_escape",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"][0]["artifact_ref"] = "../outside/replay.mcap"

    with pytest.raises(ValueError, match="escapes store root"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_metric_export_requires_provenance(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_metric",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_metric")
    )
    draft = _export_draft(
        session_id="session_ground_export_metric",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"][0].update(
        {
            "artifact_key": "tum_trajectory",
            "artifact_ref": "exports/run_ground_store/trajectory.tum",
            "artifact_role": "pose_trajectory",
            "format": "tum",
            "media_type": "text/plain",
            "metric_export": True,
        }
    )
    _write_export_artifact(store, draft, content=b"0 0 0 0 0 0 0 1\n")

    with pytest.raises(ValueError, match="metric export requires"):
        store.write_export_manifest(draft)

    draft["artifacts"][0]["provenance"] = {
        "frame_id": "map",
        "timestamp_policy": "source_timestamp",
        "transform_ref": "calibration/transform_tree.json",
    }
    export_ref = store.write_export_manifest(draft)
    projection = store.read_export_projection_manifest()

    assert export_ref == "exports/export_manifest.json"
    assert projection.format_mappings[0]["internal_output"] == "PoseTrajectory"


def test_ground_robotics_store_export_manifest_requires_accepted_review(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_review",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    draft = _export_draft(
        session_id="session_ground_export_review",
        markup_refs_ref=stored.markup_refs_ref,
        review_id="missing_review",
    )

    with pytest.raises(ValueError, match="review_required"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_rejects_review_for_other_source(
    tmp_path,
):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_review_wrong_source",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    store.persist_markup_refs(_package(source_id="robot_store_run_b"))
    review = store.append_review_decision(
        _accepted_review(
            decision_id="review_ground_export_wrong_source",
            source_id="robot_store_run_b",
        )
    )
    draft = _export_draft(
        session_id="session_ground_export_review_wrong_source",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    _write_export_artifact(store, draft)

    with pytest.raises(ValueError, match="different source_id"):
        store.write_export_manifest(draft)


def test_ground_robotics_store_export_manifest_blocks_control_artifacts(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_export_control",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_export_control")
    )
    draft = _export_draft(
        session_id="session_ground_export_control",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["artifacts"].append(
        {
            "artifact_key": "cmd_vel_projection",
            "artifact_ref": "exports/cmd_vel.jsonl",
            "artifact_role": "control_command",
            "format": "ros_twist",
            "topic": "/cmd_vel",
        }
    )

    with pytest.raises(ValueError, match="control_action_prohibited"):
        store.write_export_manifest(draft)


def test_ground_robotics_workspace_prepares_and_applies_export_draft(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export")
    )
    draft = _export_draft(
        session_id="session_ground_workspace_export",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    _write_export_artifact(store, draft)
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export",
        ground_robotics_cv_export_draft=draft,
    )

    prepared = prepare_ground_robotics_cv_export_draft(panel)
    manifest = apply_ground_robotics_cv_export_draft(panel)

    assert prepared["run_id"] == "run_ground_store"
    assert manifest["run_id"] == "run_ground_store"
    assert manifest["manifest_ref"] == "exports/export_manifest.json"
    assert panel.ground_robotics_cv_export_draft is None
    assert panel.ground_robotics_cv_export_manifest["manifest_ref"] == (
        "exports/export_manifest.json"
    )
    assert store.read_export_manifest().run_id == "run_ground_store"
    assert store.read_export_projection_manifest().run_id == "run_ground_store"


def test_ground_robotics_workspace_export_prepare_rejects_plan_ref_mismatch(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export_plan_ref_mismatch",
    )
    stored = store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export_plan_mismatch")
    )
    draft = _export_draft(
        session_id="session_ground_workspace_export_plan_ref_mismatch",
        markup_refs_ref=stored.markup_refs_ref,
        review_id=review.decision_id,
    )
    draft["plan_ref"] = "plans/other_plan.json"
    _write_export_artifact(store, draft)
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export_plan_ref_mismatch",
        ground_robotics_cv_export_draft=draft,
    )

    with pytest.raises(ValueError, match="plan_ref"):
        prepare_ground_robotics_cv_export_draft(panel)


def test_ground_robotics_workspace_builds_export_draft_from_persisted_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export_builder",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export_builder")
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export_builder",
        ground_robotics_cv_export_run_id="run_ground_store",
        ground_robotics_cv_export_formats=("tum", "metrics"),
    )

    prepared = prepare_ground_robotics_cv_export_draft(panel)
    manifest = apply_ground_robotics_cv_export_draft(panel)

    assert prepared["run_id"] == "run_ground_store"
    assert prepared["review_decision_refs"] == [
        f"review/decisions.jsonl#{review.decision_id}"
    ]
    assert [item["artifact_key"] for item in prepared["artifacts"]] == [
        "tum_trajectory",
        "metrics_report",
    ]
    assert all((store.root / item["artifact_ref"]).exists() for item in prepared["artifacts"])
    assert manifest["metadata"]["requested_formats"] == ["tum", "metrics"]
    assert panel.ground_robotics_cv_export_draft is None
    assert store.read_export_manifest().run_id == "run_ground_store"


def test_ground_robotics_workspace_export_mcap_requires_backend_on_prepare(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export_mcap_missing",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())
    store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export_mcap_missing")
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export_mcap_missing",
        ground_robotics_cv_export_run_id="run_ground_store",
        ground_robotics_cv_export_formats=("mcap",),
    )

    with pytest.raises(ValueError, match="explicit writer backend"):
        prepare_ground_robotics_cv_export_draft(panel)


def test_ground_robotics_workspace_export_mcap_rejects_unavailable_scaffold(
    tmp_path,
):
    backend = GroundRoboticsMcapWriterScaffold()
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export_mcap_scaffold",
        mcap_writer_backend=backend,
    )
    store.persist_run(_run_payload(), plan=_plan_draft())
    store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export_mcap_scaffold")
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export_mcap_scaffold",
        ground_robotics_cv_export_run_id="run_ground_store",
        ground_robotics_cv_export_formats=("mcap",),
        ground_robotics_cv_mcap_writer_backend=backend,
    )

    with pytest.raises(ValueError, match="serialization_not_implemented"):
        prepare_ground_robotics_cv_export_draft(panel)


def test_ground_robotics_workspace_mcap_preflight_uses_panel_backend(tmp_path):
    backend = GroundRoboticsMcapWriterScaffold()
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_mcap_preflight",
        mcap_writer_backend=backend,
    )
    store.persist_run(_run_payload(), plan=_plan_draft())
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_mcap_preflight",
        ground_robotics_cv_export_run_id="run_ground_store",
        ground_robotics_cv_mcap_writer_backend=backend,
    )

    report = preflight_ground_robotics_cv_mcap_replay_export(panel)

    assert report["run_id"] == "run_ground_store"
    assert report["preflight"]["available"] is False
    assert "pointclouds" in report["preflight"]["missing_serializers"]
    assert panel.ground_robotics_cv_mcap_preflight == report
    snapshot = ground_robotics_workspace_snapshot(panel)
    assert snapshot["mcap_preflight"]["available"] is False
    assert snapshot["mcap_preflight"]["backend_id"] == (
        "ground_robotics_mcap_writer_scaffold"
    )
    assert "pointclouds" in snapshot["mcap_preflight"]["missing_serializers"]


def test_ground_robotics_workspace_export_mcap_uses_panel_backend(tmp_path):
    backend = _FakeMcapWriterBackend(content=b"workspace mcap replay")
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export_mcap_backend",
        mcap_writer_backend=backend,
    )
    store.persist_run(_run_payload(), plan=_plan_draft())
    review = store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export_mcap_backend")
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export_mcap_backend",
        ground_robotics_cv_export_run_id="run_ground_store",
        ground_robotics_cv_export_formats=("mcap",),
        ground_robotics_cv_mcap_writer_backend=backend,
    )

    prepared = prepare_ground_robotics_cv_export_draft(panel)
    manifest = apply_ground_robotics_cv_export_draft(panel)

    assert [item["artifact_key"] for item in prepared["artifacts"]] == ["mcap_replay"]
    assert prepared["review_decision_refs"] == [
        f"review/decisions.jsonl#{review.decision_id}"
    ]
    assert manifest["metadata"]["requested_formats"] == ["mcap"]
    assert backend.calls[0]["run_id"] == "run_ground_store"
    assert (store.root / "runs/run_ground_store/exports/replay.mcap").read_bytes() == (
        b"workspace mcap replay"
    )


def test_ground_robotics_workspace_export_requires_selected_source_to_match_run(tmp_path):
    store = GroundRoboticsMarkupStore.at(
        tmp_path / "ground_robotics",
        session_id="session_ground_workspace_export_source_mismatch",
    )
    store.persist_run(_run_payload(), plan=_plan_draft())
    store.append_review_decision(
        _accepted_review(decision_id="review_ground_workspace_export_source_mismatch")
    )
    panel = SimpleNamespace(
        ground_robotics_cv_store_root=store.root,
        ground_robotics_cv_session_id="session_ground_workspace_export_source_mismatch",
        ground_robotics_cv_export_run_id="run_ground_store",
        ground_robotics_cv_export_formats=("metrics",),
        ground_robotics_cv_source_id="other_source",
    )

    with pytest.raises(ValueError, match="selected sensor source_id"):
        prepare_ground_robotics_cv_export_draft(panel)
