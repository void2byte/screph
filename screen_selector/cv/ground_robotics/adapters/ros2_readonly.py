from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


ROS2_READONLY_CAPABILITIES = frozenset(
    {
        "read_bag",
        "subscribe_sensor",
        "subscribe_tf",
        "subscribe_map",
        "subscribe_diagnostics",
        "read_service_snapshot",
    }
)
ROS2_PROHIBITED_CAPABILITIES = frozenset(
    {
        "publish_control",
        "publish_topic",
        "send_goal",
        "execute_path",
        "mutate_map",
        "mutate_costmap",
        "clear_costmap",
        "change_lifecycle",
        "reset_safety",
    }
)
_PROHIBITED_TOPIC_FRAGMENTS = (
    "cmd_vel",
    "ackermann_cmd",
    "motor",
    "steer",
    "actuator",
)
_PROHIBITED_SERVICE_FRAGMENTS = (
    "clear_costmap",
    "change_map",
    "lifecycle",
    "reset",
    "shutdown",
    "activate",
    "deactivate",
)
_PROHIBITED_ACTION_FRAGMENTS = (
    "navigate_to_pose",
    "navigate_through_poses",
    "follow_path",
    "compute_path",
    "spin",
    "backup",
    "drive_on_heading",
)


@dataclass(frozen=True)
class Ros2ReadonlyDecision:
    allowed: bool
    code: str
    message: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def require_allowed(self) -> None:
        if not self.allowed:
            raise ValueError(f"{self.code}: {self.message}")


@dataclass(frozen=True)
class Ros2ReadonlyAdapterContract:
    adapter_id: str
    capabilities: tuple[str, ...] = ()
    forbidden_capabilities: tuple[str, ...] = ()
    topic_allowlist: tuple[dict[str, str], ...] = ()
    service_allowlist: tuple[dict[str, str], ...] = ()
    action_allowlist: tuple[dict[str, str], ...] = ()
    side_effects: str = "none"

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "Ros2ReadonlyAdapterContract":
        return cls(
            adapter_id=_required_text(payload.get("adapter_id"), "adapter_id"),
            capabilities=_text_tuple(payload.get("capabilities")),
            forbidden_capabilities=_text_tuple(payload.get("forbidden_capabilities")),
            topic_allowlist=_allowlist_rows(payload.get("topic_allowlist")),
            service_allowlist=_allowlist_rows(payload.get("service_allowlist")),
            action_allowlist=_allowlist_rows(payload.get("action_allowlist")),
            side_effects=str(payload.get("side_effects") or "none").strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "capabilities": list(self.capabilities),
            "forbidden_capabilities": list(self.forbidden_capabilities),
            "topic_allowlist": [dict(item) for item in self.topic_allowlist],
            "service_allowlist": [dict(item) for item in self.service_allowlist],
            "action_allowlist": [dict(item) for item in self.action_allowlist],
            "side_effects": self.side_effects,
        }

    def validate_contract(self) -> None:
        if self.side_effects != "none":
            raise ValueError(
                "control_output_prohibited: Ground robotics ROS2 adapter "
                "side_effects must be none."
            )
        prohibited = sorted(set(self.capabilities) & ROS2_PROHIBITED_CAPABILITIES)
        if prohibited:
            raise ValueError(
                "control_output_prohibited: Ground robotics ROS2 adapter declares "
                f"prohibited capabilities: {', '.join(prohibited)}."
            )
        unknown = sorted(set(self.capabilities) - ROS2_READONLY_CAPABILITIES)
        if unknown:
            raise ValueError(
                "control_output_prohibited: Ground robotics ROS2 adapter declares "
                f"unsupported capabilities: {', '.join(unknown)}."
            )
        if not set(ROS2_PROHIBITED_CAPABILITIES).issubset(
            set(self.forbidden_capabilities)
        ):
            missing = sorted(
                set(ROS2_PROHIBITED_CAPABILITIES) - set(self.forbidden_capabilities)
            )
            raise ValueError(
                "control_output_prohibited: Ground robotics ROS2 adapter must "
                f"declare forbidden capabilities: {', '.join(missing)}."
            )
        for row in self.topic_allowlist:
            _reject_prohibited_name(row["name"], _PROHIBITED_TOPIC_FRAGMENTS, "topic")
        for row in self.service_allowlist:
            _reject_prohibited_name(
                row["name"],
                _PROHIBITED_SERVICE_FRAGMENTS,
                "service",
            )
        for row in self.action_allowlist:
            _reject_prohibited_name(
                row["name"],
                _PROHIBITED_ACTION_FRAGMENTS,
                "action",
            )

    def require_topic(self, *, topic: str, message_type: str) -> Ros2ReadonlyDecision:
        self.validate_contract()
        return _require_allowlist_entry(
            allowlist=self.topic_allowlist,
            name=topic,
            message_type=message_type,
            missing_code="topic_not_allowlisted",
        )

    def require_service(
        self,
        *,
        service: str,
        message_type: str,
    ) -> Ros2ReadonlyDecision:
        self.validate_contract()
        return _require_allowlist_entry(
            allowlist=self.service_allowlist,
            name=service,
            message_type=message_type,
            missing_code="service_not_allowlisted",
        )

    def require_action(self, *, action: str, message_type: str) -> Ros2ReadonlyDecision:
        self.validate_contract()
        return _require_allowlist_entry(
            allowlist=self.action_allowlist,
            name=action,
            message_type=message_type,
            missing_code="action_not_allowlisted",
        )


def _require_allowlist_entry(
    *,
    allowlist: tuple[dict[str, str], ...],
    name: str,
    message_type: str,
    missing_code: str,
) -> Ros2ReadonlyDecision:
    clean_name = _required_text(name, "name")
    clean_type = _required_text(message_type, "message_type")
    for row in allowlist:
        if row["name"] != clean_name:
            continue
        if row["message_type"] != clean_type:
            return Ros2ReadonlyDecision(
                allowed=False,
                code="message_type_mismatch",
                message=(
                    f"Ground robotics ROS2 allowlist entry {clean_name!r} "
                    f"expects {row['message_type']!r}, got {clean_type!r}."
                ),
                metadata={"name": clean_name, "message_type": clean_type},
            )
        return Ros2ReadonlyDecision(
            allowed=True,
            code="allowed",
            message="Ground robotics ROS2 read-only request is allowlisted.",
            metadata={"name": clean_name, "message_type": clean_type},
        )
    return Ros2ReadonlyDecision(
        allowed=False,
        code=missing_code,
        message=(
            f"Ground robotics ROS2 read-only request {clean_name!r} is not "
            "allowlisted."
        ),
        metadata={"name": clean_name, "message_type": clean_type},
    )


def _allowlist_rows(value: object) -> tuple[dict[str, str], ...]:
    rows: list[dict[str, str]] = []
    for index, item in enumerate(list(value or []), start=1):
        if not isinstance(item, Mapping):
            raise TypeError(f"Ground robotics allowlist row {index} must be a mapping.")
        rows.append(
            {
                "name": _required_text(item.get("name") or item.get("topic"), "name"),
                "message_type": _required_text(
                    item.get("message_type") or item.get("type"),
                    "message_type",
                ),
            }
        )
    return tuple(rows)


def _reject_prohibited_name(
    name: str,
    fragments: tuple[str, ...],
    kind: str,
) -> None:
    normalized = name.lower()
    for fragment in fragments:
        if fragment in normalized:
            raise ValueError(
                "control_output_prohibited: Ground robotics ROS2 "
                f"{kind} {name!r} is prohibited."
            )


def _text_tuple(value: object) -> tuple[str, ...]:
    return tuple(str(item).strip() for item in list(value or []) if str(item).strip())


def _required_text(value: object, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"Ground robotics ROS2 {field_name} is required.")
    return text
