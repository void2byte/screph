import pytest

from screen_selector.cv.ground_robotics.adapters import (
    LIVE_READONLY_SENSOR_CONTEXT_SCHEMA,
    ROS2_PROHIBITED_CAPABILITIES,
    Ros2ReadonlyAdapterContract,
    build_ground_robotics_readonly_live_sensor_context,
    validate_nav2_readonly_request,
)
from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.ground_robotics.agent_provider import (
    GroundRoboticsCvAgentProvider,
)


def _contract(**overrides):
    payload = {
        "adapter_id": "ros2-readonly-test",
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
    payload.update(overrides)
    return Ros2ReadonlyAdapterContract.from_dict(payload)


def _live_context_payload(**overrides):
    payload = {
        "source_id": "ground-live-source",
        "sensor_bundle_ref": "sources/ground-live/sensor_bundle.json",
        "ros2_adapter_contract": _contract().to_dict(),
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
                "request_metadata": {"stamp_ns": 1000},
            }
        ],
        "qos_diagnostics": [{"topic": "/camera/front/image_raw", "drop_rate": 0.0}],
    }
    payload.update(overrides)
    return payload


def test_ros2_readonly_contract_allows_explicit_topic_only():
    contract = _contract()

    allowed = contract.require_topic(
        topic="/camera/front/image_raw",
        message_type="sensor_msgs/msg/Image",
    )
    missing = contract.require_topic(
        topic="/camera/rear/image_raw",
        message_type="sensor_msgs/msg/Image",
    )
    mismatch = contract.require_topic(
        topic="/camera/front/image_raw",
        message_type="sensor_msgs/msg/CompressedImage",
    )

    assert allowed.allowed is True
    assert missing.allowed is False
    assert missing.code == "topic_not_allowlisted"
    assert mismatch.allowed is False
    assert mismatch.code == "message_type_mismatch"


def test_ros2_readonly_empty_allowlists_mean_no_access():
    contract = _contract(topic_allowlist=[], service_allowlist=[], action_allowlist=[])

    topic = contract.require_topic(
        topic="/camera/front/image_raw",
        message_type="sensor_msgs/msg/Image",
    )
    service = contract.require_service(
        service="/global_costmap/get_costmap",
        message_type="nav2_msgs/srv/GetCostmap",
    )
    action = contract.require_action(
        action="/navigate_to_pose",
        message_type="nav2_msgs/action/NavigateToPose",
    )

    assert topic.code == "topic_not_allowlisted"
    assert service.code == "service_not_allowlisted"
    assert action.code == "action_not_allowlisted"


def test_ros2_readonly_contract_rejects_control_capabilities_and_endpoints():
    with pytest.raises(ValueError, match="prohibited capabilities"):
        _contract(capabilities=["subscribe_sensor", "publish_control"]).validate_contract()

    with pytest.raises(ValueError, match="cmd_vel"):
        _contract(
            topic_allowlist=[
                {"name": "/cmd_vel", "message_type": "geometry_msgs/msg/Twist"}
            ]
        ).validate_contract()

    with pytest.raises(ValueError, match="clear_costmap"):
        _contract(
            service_allowlist=[
                {
                    "name": "/global_costmap/clear_costmap",
                    "message_type": "std_srvs/srv/Empty",
                }
            ]
        ).validate_contract()

    with pytest.raises(ValueError, match="navigate_to_pose"):
        _contract(
            action_allowlist=[
                {
                    "name": "/navigate_to_pose",
                    "message_type": "nav2_msgs/action/NavigateToPose",
                }
            ]
        ).validate_contract()


def test_ros2_readonly_contract_requires_forbidden_capability_declarations():
    with pytest.raises(ValueError, match="must declare forbidden capabilities"):
        _contract(forbidden_capabilities=[]).validate_contract()


def test_nav2_readonly_costmap_snapshot_requires_allowlist_and_evidence_ref():
    contract = _contract()

    missing_evidence = validate_nav2_readonly_request(
        contract,
        {
            "service": "/global_costmap/get_costmap",
            "message_type": "nav2_msgs/srv/GetCostmap",
        },
    )
    allowed = validate_nav2_readonly_request(
        contract,
        {
            "service": "/global_costmap/get_costmap",
            "message_type": "nav2_msgs/srv/GetCostmap",
            "evidence_ref": "sources/nav2/costmap_snapshot.json",
            "request_metadata": {"stamp_ns": 1000},
        },
    )
    not_allowlisted = validate_nav2_readonly_request(
        contract,
        {
            "service": "/local_costmap/get_costmap",
            "message_type": "nav2_msgs/srv/GetCostmap",
            "evidence_ref": "sources/nav2/local_costmap_snapshot.json",
        },
    )
    wrong_type = validate_nav2_readonly_request(
        contract,
        {
            "service": "/global_costmap/get_costmap",
            "message_type": "nav2_msgs/srv/ClearEntireCostmap",
            "evidence_ref": "sources/nav2/bad_snapshot.json",
        },
    )

    assert missing_evidence.allowed is False
    assert missing_evidence.code == "evidence_ref_required"
    assert allowed.allowed is True
    assert allowed.metadata["evidence_ref"] == "sources/nav2/costmap_snapshot.json"
    assert not_allowlisted.allowed is False
    assert not_allowlisted.code == "service_not_allowlisted"
    assert wrong_type.allowed is False
    assert wrong_type.code == "message_type_mismatch"


def test_live_readonly_context_builder_feeds_provider_validation():
    sensor_context = build_ground_robotics_readonly_live_sensor_context(
        _live_context_payload()
    )
    provider = GroundRoboticsCvAgentProvider()

    outcome = provider.preview(
        CVModeAgentCommand(
            kind="cv.ground_robotics.validate_sensor_contracts",
            payload={"sensor_context": sensor_context},
        )
    )

    assert sensor_context["schema_version"] == LIVE_READONLY_SENSOR_CONTEXT_SCHEMA
    assert sensor_context["source_kind"] == "ros2_readonly_live"
    assert sensor_context["source_id"] == "ground-live-source"
    assert sensor_context["nav2_requests"][0]["evidence_ref"] == (
        "sources/nav2/global_costmap_snapshot.json"
    )
    assert "raw_images" not in sensor_context
    assert outcome.status == "preview"
    assert outcome.diagnostics == ()
    assert outcome.payload["validation"]["status"] == "ok"


def test_live_readonly_context_builder_blocks_unallowlisted_stream_topic():
    payload = _live_context_payload()
    payload["streams"][0]["topic"] = "/camera/rear/image_raw"

    with pytest.raises(ValueError, match="topic_not_allowlisted"):
        build_ground_robotics_readonly_live_sensor_context(payload)


def test_live_readonly_context_builder_blocks_nav2_action_endpoints():
    payload = _live_context_payload(
        ros2_actions=[
            {
                "name": "/navigate_to_pose",
                "message_type": "nav2_msgs/action/NavigateToPose",
            }
        ],
    )

    with pytest.raises(ValueError, match="navigate_to_pose"):
        build_ground_robotics_readonly_live_sensor_context(payload)
