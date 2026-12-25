from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from ...app_mode import AppMode
from .nav2_readonly import Nav2ReadonlyRequest, validate_nav2_readonly_request
from .ros2_readonly import Ros2ReadonlyAdapterContract


LIVE_READONLY_SENSOR_CONTEXT_SCHEMA = (
    "ground-robotics-live-readonly-sensor-context.v1"
)


@dataclass(frozen=True)
class GroundRoboticsReadonlyLiveContextSource:
    source_id: str
    sensor_bundle_ref: str
    adapter_contract: Ros2ReadonlyAdapterContract
    streams: tuple[dict[str, Any], ...]
    time_contract: dict[str, Any]
    transform_contract: dict[str, Any]
    calibration_status: str = "unknown"
    robot_geometry_ref: str = ""
    depth_scale_type: str = ""
    artifact_refs: dict[str, str] = field(default_factory=dict)
    ros2_topics: tuple[dict[str, str], ...] = ()
    ros2_services: tuple[dict[str, str], ...] = ()
    ros2_actions: tuple[dict[str, str], ...] = ()
    nav2_requests: tuple[Nav2ReadonlyRequest, ...] = ()
    qos_diagnostics: tuple[dict[str, Any], ...] = ()

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
    ) -> "GroundRoboticsReadonlyLiveContextSource":
        contract_payload = payload.get("adapter_contract") or payload.get(
            "ros2_adapter_contract"
        )
        if not isinstance(contract_payload, Mapping):
            raise TypeError(
                "Ground robotics live context source requires ros2_adapter_contract."
            )
        return cls(
            source_id=_required_text(payload.get("source_id"), "source_id"),
            sensor_bundle_ref=_required_text(
                payload.get("sensor_bundle_ref"),
                "sensor_bundle_ref",
            ),
            adapter_contract=Ros2ReadonlyAdapterContract.from_dict(contract_payload),
            streams=_stream_rows(payload.get("streams")),
            time_contract=_required_mapping(
                payload.get("time_contract"),
                "time_contract",
            ),
            transform_contract=_required_mapping(
                payload.get("transform_contract"),
                "transform_contract",
            ),
            calibration_status=str(payload.get("calibration_status") or "unknown"),
            robot_geometry_ref=str(payload.get("robot_geometry_ref") or ""),
            depth_scale_type=str(payload.get("depth_scale_type") or ""),
            artifact_refs={
                str(key): str(value)
                for key, value in dict(payload.get("artifact_refs") or {}).items()
                if str(key).strip() and str(value).strip()
            },
            ros2_topics=_endpoint_rows(payload.get("ros2_topics")),
            ros2_services=_endpoint_rows(payload.get("ros2_services")),
            ros2_actions=_endpoint_rows(payload.get("ros2_actions")),
            nav2_requests=tuple(
                Nav2ReadonlyRequest.from_dict(item)
                for item in _mapping_rows(payload.get("nav2_requests"))
            ),
            qos_diagnostics=tuple(
                dict(item) for item in _mapping_rows(payload.get("qos_diagnostics"))
            ),
        )

    def to_sensor_context(self) -> dict[str, Any]:
        self._validate()
        return {
            "schema_version": LIVE_READONLY_SENSOR_CONTEXT_SCHEMA,
            "cv_mode": AppMode.GROUND_ROBOTICS.value,
            "source_kind": "ros2_readonly_live",
            "source_id": self.source_id,
            "sensor_bundle_ref": self.sensor_bundle_ref,
            "streams": [dict(item) for item in self.streams],
            "time_contract": dict(self.time_contract),
            "transform_contract": dict(self.transform_contract),
            "calibration_status": self.calibration_status,
            "robot_geometry_ref": self.robot_geometry_ref,
            "depth_scale_type": self.depth_scale_type,
            "artifact_refs": dict(self.artifact_refs),
            "ros2_adapter_contract": self.adapter_contract.to_dict(),
            "ros2_topics": [dict(item) for item in self.ros2_topics],
            "ros2_services": [dict(item) for item in self.ros2_services],
            "ros2_actions": [dict(item) for item in self.ros2_actions],
            "nav2_requests": [
                item.to_dict() for item in self.nav2_requests
            ],
            "qos_diagnostics": [dict(item) for item in self.qos_diagnostics],
        }

    def _validate(self) -> None:
        self.adapter_contract.validate_contract()
        if not self.streams:
            raise ValueError("sensor_stream_missing: Ground robotics live source has no streams.")
        if not list(self.time_contract.get("clock_domains") or []):
            raise ValueError(
                "clock_domain_unknown: Ground robotics live source requires clock domains."
            )
        if str(self.calibration_status or "").strip().lower() in {
            "",
            "unknown",
            "missing",
            "invalid",
        }:
            raise ValueError(
                "camera_calibration_missing: Ground robotics live source requires calibration."
            )
        for stream in self.streams:
            topic = str(stream.get("topic") or "").strip()
            message_type = str(stream.get("message_type") or "").strip()
            if topic or message_type:
                self.adapter_contract.require_topic(
                    topic=topic,
                    message_type=message_type,
                ).require_allowed()
        for topic in self.ros2_topics:
            self.adapter_contract.require_topic(
                topic=topic["name"],
                message_type=topic["message_type"],
            ).require_allowed()
        for service in self.ros2_services:
            self.adapter_contract.require_service(
                service=service["name"],
                message_type=service["message_type"],
            ).require_allowed()
        for action in self.ros2_actions:
            self.adapter_contract.require_action(
                action=action["name"],
                message_type=action["message_type"],
            ).require_allowed()
        for request in self.nav2_requests:
            validate_nav2_readonly_request(
                self.adapter_contract,
                request,
            ).require_allowed()


def build_ground_robotics_readonly_live_sensor_context(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    return GroundRoboticsReadonlyLiveContextSource.from_dict(payload).to_sensor_context()


def _stream_rows(value: object) -> tuple[dict[str, Any], ...]:
    rows = _mapping_rows(value)
    if not rows:
        raise ValueError("Ground robotics live context source requires streams.")
    return tuple(dict(item) for item in rows)


def _endpoint_rows(value: object) -> tuple[dict[str, str], ...]:
    rows: list[dict[str, str]] = []
    for item in _mapping_rows(value):
        rows.append(
            {
                "name": _required_text(
                    item.get("name")
                    or item.get("topic")
                    or item.get("service")
                    or item.get("action"),
                    "name",
                ),
                "message_type": _required_text(
                    item.get("message_type") or item.get("type"),
                    "message_type",
                ),
            }
        )
    return tuple(rows)


def _mapping_rows(value: object) -> tuple[Mapping[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise TypeError("Ground robotics live context rows must be a sequence.")
    rows: list[Mapping[str, Any]] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, Mapping):
            raise TypeError(
                f"Ground robotics live context row {index} must be a mapping."
            )
        rows.append(item)
    return tuple(rows)


def _required_mapping(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"Ground robotics live context {field_name} must be a mapping.")
    return dict(value)


def _required_text(value: object, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"Ground robotics live context {field_name} is required.")
    return text
