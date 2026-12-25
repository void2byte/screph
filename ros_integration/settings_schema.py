"""ROS-owned preferences; edits apply to the next bridge session."""

from __future__ import annotations

from dataclasses import MISSING, asdict, dataclass, field, fields
import re

from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope


MODES = ("codegen", "exchange", "live")
QOS_PROFILES = ("sensor_data", "reliable")


def _text(value: str) -> bool:
    return len(value) <= 4096 and not any(char in value for char in "\x00\r\n")


def _topic(value: str) -> bool:
    return len(value) <= 255 and re.fullmatch(
        r"/[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*", value
    ) is not None


def _arguments(value: list) -> bool:
    return (len(value) <= 32 and all(type(item) is str and bool(item) and _text(item) for item in value)
            and sum(len(item.encode("utf-8")) for item in value) <= 16384)


@dataclass(frozen=True)
class RosConfig:
    mode: str = "codegen"
    python_executable: str = ""
    domain_id: int = 0
    input_topic: str = "/camera/image_raw"
    image_topic: str = "/screph/image"
    result_topic: str = "/screph/observations"
    qos: str = "sensor_data"
    output_qos: str = "reliable"
    project_path: str = ""
    subject_id: str = ""
    code_subject_id: str = ""
    screph_executable: str = ""
    screph_arguments: list[str] = field(default_factory=list)
    node_input: dict = field(default_factory=lambda: {"schema": "screph.ros.node-input.v1", "mode": "ros_interface",
                                                    "topic": "image", "message_type": "sensor_msgs/msg/Image", "qos": "sensor_data"})

    def __post_init__(self) -> None:
        for spec in get_ros_provider().specs:
            name = spec.key.split(".", 1)[1]
            value = getattr(self, name)
            if type(value) is not spec.value_type:
                from settings_core import SettingsValidationError
                raise SettingsValidationError(f"{spec.key} has an invalid type")
            spec.validate(value)

    def settings_payload(self) -> dict:
        return {f"ros_integration.{key}": value for key, value in asdict(self).items()}


def get_ros_provider() -> SettingsProvider:
    # Read dataclass defaults without constructing RosConfig (which validates).
    defaults = {item.name: item.default if item.default is not MISSING else item.default_factory()
                for item in fields(RosConfig)}
    descriptions = {
        "mode": "ROS integration level, applied to the next bridge session.",
        "python_executable": "External ROS Python interpreter; rclpy stays in its child process.",
        "domain_id": "ROS 2 domain ID, applied to the next bridge session.",
        "input_topic": "Image topic consumed by snapshots and live capture.",
        "image_topic": "Output image topic used by explicit publication.",
        "result_topic": "Output JSON observations topic used by explicit CV publication.",
        "qos": "Bridge topic QoS profile, applied to the next bridge session.",
        "output_qos": "QoS of the exported program's image and result publishers.",
        "project_path": "Saved Screph project used for explicitly enabled CV evaluation.",
        "subject_id": "Saved project subject whose CV scheme is evaluated.",
        "code_subject_id": "Explicit saved CV run exported for the selected object; applies to the next export.",
        "screph_executable": "Local Screph executable for an explicitly exported ROS author-launch profile.",
        "screph_arguments": "Separate arguments for the local Screph launcher; never interpreted by a shell.",
        "node_input": "Draft input for a new ROS program; saved projects own their frozen input binding.",
    }
    specs = []
    for name, default in defaults.items():
        choices = MODES if name == "mode" else QOS_PROFILES if name in {"qos", "output_qos"} else None
        validator = _node_input if name == "node_input" else (lambda value: 0 <= value <= 232) if name == "domain_id" else (
            _arguments if name == "screph_arguments" else _topic if name.endswith("_topic") else
            (lambda value: _text(value) and (not value or (value.startswith("run:") and len(value) > 4)))
            if name == "code_subject_id" else _text
        )
        specs.append(SettingSpec(
            key=f"ros_integration.{name}", value_type=type(default), default=default,
            choices=choices, validator=validator, scope=SettingsScope.USER,
            owner="ros_integration", fallback_policy=FallbackPolicy.FAIL_CLOSED,
            redact=name in {"python_executable", "project_path", "screph_executable", "screph_arguments", "node_input"},
            description=descriptions[name],
        ))
    return SettingsProvider(owner="ros_integration", specs=tuple(specs))


def _node_input(value):
    from .node_input import validate_input
    if not value:
        return True
    validate_input(value)
    return True


def read_config(settings) -> RosConfig:
    values = {}
    for spec in get_ros_provider().specs:
        value = settings.get_setting(spec.key, spec.default_value()) if settings is not None else spec.default_value()
        values[spec.key.split(".", 1)[1]] = spec.validate(value)
    return RosConfig(**values)
