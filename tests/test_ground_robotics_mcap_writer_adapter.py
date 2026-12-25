from pathlib import Path

import pytest

from screen_selector.cv.ground_robotics.adapters import (
    GroundRoboticsMcapWriterBackend,
    GroundRoboticsMcapWriterScaffold,
    build_ground_robotics_mcap_replay_preflight,
    ground_robotics_mcap_writer_capability_report,
    require_ground_robotics_mcap_writer_backend,
)


class _Backend:
    def write_mcap_replay(self, *, run_payload: dict, run_ref: str, root: Path):
        return {
            "artifact_key": "mcap_replay",
            "artifact_ref": "runs/run/exports/replay.mcap",
            "artifact_role": "mcap_replay",
            "format": "mcap",
            "media_type": "application/mcap",
        }


def test_ground_robotics_mcap_writer_contract_accepts_backend():
    backend = _Backend()

    assert isinstance(backend, GroundRoboticsMcapWriterBackend)
    assert require_ground_robotics_mcap_writer_backend(backend) is backend


def test_ground_robotics_mcap_writer_contract_requires_explicit_backend():
    with pytest.raises(RuntimeError, match="requires an explicit writer backend"):
        require_ground_robotics_mcap_writer_backend(None)


def test_ground_robotics_mcap_writer_contract_rejects_missing_method():
    with pytest.raises(TypeError, match="must provide"):
        require_ground_robotics_mcap_writer_backend(object())


def test_ground_robotics_mcap_writer_scaffold_reports_unavailable():
    backend = GroundRoboticsMcapWriterScaffold()

    report = ground_robotics_mcap_writer_capability_report(backend)

    assert isinstance(backend, GroundRoboticsMcapWriterBackend)
    assert report["available"] is False
    assert report["reason"] == "mcap_schema_channel_serialization_not_implemented"
    assert "mcap_channel_mapping" in report["missing_features"]
    with pytest.raises(RuntimeError, match="serialization_not_implemented"):
        require_ground_robotics_mcap_writer_backend(backend)


def test_ground_robotics_mcap_replay_preflight_builds_schema_channel_plan():
    preflight = build_ground_robotics_mcap_replay_preflight(
        run_payload={
            "run_id": "run_mcap",
            "inputs": [
                {
                    "stream_id": "front-rgb",
                    "kind": "rgb",
                    "topic": "/camera/front/image_raw",
                },
                {"stream_id": "imu_main", "message_type": "sensor_msgs/msg/Imu"},
            ],
            "artifact_refs": {
                "trajectory": "artifacts/trajectory.jsonl",
                "occupancy_grid": "artifacts/occupancy_grid/metadata.json",
                "pointclouds": "artifacts/pointclouds.jsonl",
            },
        },
        run_ref="runs/run_mcap/run.json",
        implemented_serializers=("sensor_streams", "tf"),
    )
    payload = preflight.to_dict()

    assert payload["run_id"] == "run_mcap"
    assert payload["available"] is False
    assert payload["missing_serializers"] == [
        "sensor_stream:/camera/front/image_raw",
        "sensor_stream:/screph/ground_robotics/sensors/imu_main",
        "trajectory",
        "occupancy_grid",
        "pointclouds",
    ]
    assert "/tf" in {item["topic"] for item in payload["channels"]}
    assert "/camera/front/image_raw" in {item["topic"] for item in payload["channels"]}
    assert "/map" in {item["topic"] for item in payload["channels"]}
    assert "sensor_msgs/msg/Image" in {
        item["schema_name"] for item in payload["channels"]
    }
    assert "sensor_msgs/msg/Imu" in {
        item["schema_name"] for item in payload["channels"]
    }
    assert "sensor_msgs/msg/PointCloud2" in {
        item["schema_name"] for item in payload["channels"]
    }


def test_ground_robotics_mcap_writer_scaffold_preflight_uses_run_artifacts():
    backend = GroundRoboticsMcapWriterScaffold()

    payload = backend.preflight_replay(
        run_payload={
            "run_id": "run_mcap_scaffold",
            "artifact_refs": {"diagnostics": "diagnostics.jsonl"},
        },
        run_ref="runs/run_mcap_scaffold/run.json",
    )

    assert payload["available"] is False
    assert "diagnostics" in payload["serialization_tasks"]
    assert "diagnostics" not in payload["missing_serializers"]
    diagnostics_channel = next(
        item
        for item in payload["channels"]
        if item["topic"] == "/screph/ground_robotics/diagnostics"
    )
    assert diagnostics_channel["message_encoding"] == "json"
    assert diagnostics_channel["schema_name"] == (
        "screph.ground_robotics.DiagnosticsRecord"
    )


def test_ground_robotics_mcap_writer_scaffold_preflight_keeps_trajectory_ros_serializer_missing():
    backend = GroundRoboticsMcapWriterScaffold()

    payload = backend.preflight_replay(
        run_payload={
            "run_id": "run_mcap_trajectory",
            "artifact_refs": {"trajectory": "artifacts/trajectory.jsonl"},
        },
        run_ref="runs/run_mcap_trajectory/run.json",
    )

    assert "trajectory" in payload["serialization_tasks"]
    assert "trajectory" in payload["missing_serializers"]
    trajectory_channel = next(
        item
        for item in payload["channels"]
        if item["topic"] == "/screph/ground_robotics/trajectory"
    )
    assert trajectory_channel["message_encoding"] == "cdr"
    assert trajectory_channel["schema_name"] == "nav_msgs/msg/Odometry"
    trajectory_schema = next(
        item
        for item in payload["schemas"]
        if item["name"] == "nav_msgs/msg/Odometry"
    )
    assert trajectory_schema["encoding"] == "ros2msg"
