from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class GroundRoboticsMcapWriterCapability:
    available: bool
    backend_id: str
    reason: str = ""
    missing_features: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": bool(self.available),
            "backend_id": self.backend_id,
            "reason": self.reason,
            "missing_features": list(self.missing_features),
        }


@dataclass(frozen=True)
class GroundRoboticsMcapSchema:
    name: str
    encoding: str
    schema: str

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "encoding": self.encoding,
            "schema": self.schema,
        }


@dataclass(frozen=True)
class GroundRoboticsMcapChannel:
    topic: str
    message_encoding: str
    schema_name: str

    def to_dict(self) -> dict[str, str]:
        return {
            "topic": self.topic,
            "message_encoding": self.message_encoding,
            "schema_name": self.schema_name,
        }


@dataclass(frozen=True)
class GroundRoboticsMcapReplayPreflight:
    run_id: str
    run_ref: str
    schemas: tuple[GroundRoboticsMcapSchema, ...]
    channels: tuple[GroundRoboticsMcapChannel, ...]
    serialization_tasks: tuple[str, ...]
    missing_serializers: tuple[str, ...]

    @property
    def available(self) -> bool:
        return not self.missing_serializers

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "run_ref": self.run_ref,
            "schemas": [item.to_dict() for item in self.schemas],
            "channels": [item.to_dict() for item in self.channels],
            "serialization_tasks": list(self.serialization_tasks),
            "missing_serializers": list(self.missing_serializers),
            "available": self.available,
        }


@runtime_checkable
class GroundRoboticsMcapWriterBackend(Protocol):
    """Writes canonical MCAP replay artifacts for persisted Ground Robotics runs."""

    def write_mcap_replay(
        self,
        *,
        run_payload: dict[str, Any],
        run_ref: str,
        root: Path,
    ) -> dict[str, Any]:
        """Write a non-empty .mcap file under root and return its artifact row."""


class GroundRoboticsMcapWriterScaffold:
    """Explicit placeholder for the future real MCAP writer backend."""

    backend_id = "ground_robotics_mcap_writer_scaffold"

    def capability_report(self) -> dict[str, Any]:
        return GroundRoboticsMcapWriterCapability(
            available=False,
            backend_id=self.backend_id,
            reason="mcap_schema_channel_serialization_not_implemented",
            missing_features=(
                "mcap_schema_registration",
                "mcap_channel_mapping",
                "sensor_stream_serialization",
                "tf_trajectory_map_pointcloud_serialization",
            ),
        ).to_dict()

    def preflight_replay(
        self,
        *,
        run_payload: dict[str, Any],
        run_ref: str,
    ) -> dict[str, Any]:
        return build_ground_robotics_mcap_replay_preflight(
            run_payload=run_payload,
            run_ref=run_ref,
            implemented_serializers=("diagnostics",),
        ).to_dict()

    def write_mcap_replay(
        self,
        *,
        run_payload: dict[str, Any],
        run_ref: str,
        root: Path,
    ) -> dict[str, Any]:
        raise NotImplementedError(
            "Ground robotics MCAP writer scaffold cannot serialize replay data yet. "
            "Implement schema/channel/message serialization before writing .mcap files."
        )


def build_ground_robotics_mcap_replay_preflight(
    *,
    run_payload: dict[str, Any],
    run_ref: str,
    implemented_serializers: tuple[str, ...] = (),
) -> GroundRoboticsMcapReplayPreflight:
    artifact_refs = dict(run_payload.get("artifact_refs") or {})
    sensor_streams = [
        item
        for item in list(run_payload.get("inputs") or [])
        if isinstance(item, dict)
    ]
    serializers: list[str] = ["tf"]
    schemas = [
        GroundRoboticsMcapSchema(
            name="tf2_msgs/TFMessage",
            encoding="ros2msg",
            schema="tf2_msgs/msg/TFMessage",
        ),
    ]
    channels = [
        GroundRoboticsMcapChannel(
            topic="/tf",
            message_encoding="cdr",
            schema_name="tf2_msgs/TFMessage",
        ),
    ]
    for index, stream in enumerate(sensor_streams):
        message_type = _ros_message_type_for_sensor_stream(stream)
        topic = _ros_topic_for_sensor_stream(stream, index=index)
        serializer_key = f"sensor_stream:{topic}"
        serializers.append(serializer_key)
        schemas.append(
            GroundRoboticsMcapSchema(
                name=message_type,
                encoding="ros2msg",
                schema=message_type,
            )
        )
        channels.append(
            GroundRoboticsMcapChannel(
                topic=topic,
                message_encoding="cdr",
                schema_name=message_type,
            )
        )
    optional_artifacts = (
        (
            "trajectory",
            "nav_msgs/msg/Odometry",
            "/screph/ground_robotics/trajectory",
        ),
        ("occupancy_grid", "nav_msgs/msg/OccupancyGrid", "/map"),
        ("pointclouds", "sensor_msgs/msg/PointCloud2", "/screph/ground_robotics/pointclouds"),
        (
            "diagnostics",
            "screph.ground_robotics.DiagnosticsRecord",
            "/screph/ground_robotics/diagnostics",
        ),
    )
    for artifact_key, schema_name, topic in optional_artifacts:
        if str(artifact_refs.get(artifact_key) or "").strip():
            serializers.append(artifact_key)
            is_screph_json = artifact_key in {"diagnostics"}
            encoding = "jsonschema" if is_screph_json else "ros2msg"
            message_encoding = "json" if is_screph_json else "cdr"
            schemas.append(
                GroundRoboticsMcapSchema(
                    name=schema_name,
                    encoding=encoding,
                    schema=(
                        _screph_json_schema_for_mcap_artifact(artifact_key)
                        if is_screph_json
                        else schema_name
                    ),
                )
            )
            channels.append(
                GroundRoboticsMcapChannel(
                    topic=topic,
                    message_encoding=message_encoding,
                    schema_name=schema_name,
                )
            )
    implemented = {str(item or "").strip() for item in implemented_serializers}
    missing = tuple(item for item in serializers if item not in implemented)
    return GroundRoboticsMcapReplayPreflight(
        run_id=str(run_payload.get("run_id") or ""),
        run_ref=run_ref,
        schemas=tuple(schemas),
        channels=tuple(channels),
        serialization_tasks=tuple(serializers),
        missing_serializers=missing,
    )


def _screph_json_schema_for_mcap_artifact(artifact_key: str) -> str:
    schemas = {
        "diagnostics": "ground-robotics-diagnostics-record.v1",
    }
    return schemas[artifact_key]


def _ros_message_type_for_sensor_stream(stream: dict[str, Any]) -> str:
    explicit = str(stream.get("message_type") or stream.get("ros_message_type") or "").strip()
    if explicit:
        return explicit
    kind = str(stream.get("kind") or stream.get("stream_kind") or "").strip().lower()
    if kind in {"rgb", "image", "camera", "depth"}:
        return "sensor_msgs/msg/Image"
    if kind in {"camera_info", "calibration"}:
        return "sensor_msgs/msg/CameraInfo"
    if kind in {"pointcloud", "point_cloud", "lidar"}:
        return "sensor_msgs/msg/PointCloud2"
    if kind in {"imu"}:
        return "sensor_msgs/msg/Imu"
    if kind in {"odometry", "odom"}:
        return "nav_msgs/msg/Odometry"
    return "std_msgs/msg/Header"


def _ros_topic_for_sensor_stream(stream: dict[str, Any], *, index: int) -> str:
    explicit = str(stream.get("topic") or stream.get("ros_topic") or "").strip()
    if explicit:
        return explicit
    stream_id = str(stream.get("stream_id") or stream.get("source_ref") or "").strip()
    if stream_id:
        return "/screph/ground_robotics/sensors/" + _ros_topic_token(stream_id)
    return f"/screph/ground_robotics/sensors/stream_{index + 1}"


def _ros_topic_token(value: str) -> str:
    token = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in value.strip())
    return token.strip("_").lower() or "stream"


def ground_robotics_mcap_writer_capability_report(backend: Any) -> dict[str, Any]:
    if backend is None:
        return GroundRoboticsMcapWriterCapability(
            available=False,
            backend_id="missing",
            reason="explicit_mcap_writer_backend_missing",
        ).to_dict()
    report = getattr(backend, "capability_report", None)
    if callable(report):
        payload = report()
        if not isinstance(payload, dict):
            raise TypeError(
                "Ground robotics MCAP writer capability_report() must return an object."
            )
        return {
            "available": bool(payload.get("available", False)),
            "backend_id": str(payload.get("backend_id") or type(backend).__name__),
            "reason": str(payload.get("reason") or ""),
            "missing_features": [
                str(item)
                for item in list(payload.get("missing_features") or [])
                if str(item or "").strip()
            ],
        }
    if isinstance(backend, GroundRoboticsMcapWriterBackend):
        return GroundRoboticsMcapWriterCapability(
            available=True,
            backend_id=type(backend).__name__,
        ).to_dict()
    return GroundRoboticsMcapWriterCapability(
        available=False,
        backend_id=type(backend).__name__,
        reason="write_mcap_replay_method_missing",
    ).to_dict()


def require_ground_robotics_mcap_writer_backend(
    backend: Any,
) -> GroundRoboticsMcapWriterBackend:
    if backend is None:
        raise RuntimeError(
            "Ground robotics MCAP replay export requires an explicit writer "
            "backend. Wire a backend with write_mcap_replay(run_payload, "
            "run_ref, root) before enabling canonical replay export; Screph "
            "will not emit a placeholder .mcap."
        )
    if not isinstance(backend, GroundRoboticsMcapWriterBackend):
        raise TypeError(
            "Ground robotics MCAP writer backend must provide "
            "write_mcap_replay(run_payload, run_ref, root)."
        )
    capability = ground_robotics_mcap_writer_capability_report(backend)
    if not bool(capability.get("available", False)):
        raise RuntimeError(
            "Ground robotics MCAP writer backend is unavailable: "
            + str(capability.get("reason") or "unknown")
            + "."
        )
    return backend
