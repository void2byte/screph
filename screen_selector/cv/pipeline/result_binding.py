from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Tuple


RESULT_BINDING_SCHEMA_VERSION = "0.1.0"


class ResultPayloadState(str, Enum):
    PRESENT = "present"
    EMPTY = "empty"
    ABSENT = "absent"
    ERROR = "error"


_EMPTY_CAPABLE_KINDS = {
    "artifacts",
    "contours",
    "detections",
    "elements",
    "values",
    "mask",
    "metrics",
    "text",
}


def result_payload_coordinate_space(kind: str) -> str:
    normalized = str(kind or "").strip()
    if normalized in {"mask", "contours", "detections", "elements"}:
        return "base_roi"
    if normalized == "image":
        return "current"
    if normalized == "preview":
        return "display"
    if normalized == "transform_2d":
        return "spatial_transform"
    return "non_spatial"


@dataclass(frozen=True)
class CompiledResultPayloadBinding:
    channel: str
    sink_port: str
    kind: str
    producer_id: str
    producer_port: str
    producer_role: str = "method"
    optional: bool = False
    empty_allowed: bool = False
    coordinate_space: str = ""

    def __post_init__(self) -> None:
        for field_name in (
            "channel",
            "sink_port",
            "kind",
            "producer_id",
            "producer_port",
        ):
            value = str(getattr(self, field_name) or "").strip()
            if not value:
                raise ValueError(
                    f"Compiled result payload binding requires {field_name}."
                )
            object.__setattr__(self, field_name, value)
        channel = str(self.channel or "").strip()
        if channel not in {"result", "preview"}:
            raise ValueError(
                "Compiled result payload binding channel must be result or "
                "preview."
            )
        object.__setattr__(
            self,
            "producer_role",
            str(self.producer_role or "").strip() or "method",
        )
        object.__setattr__(
            self,
            "coordinate_space",
            str(self.coordinate_space or "").strip()
            or result_payload_coordinate_space(self.kind),
        )

    @property
    def key(self) -> str:
        return f"{self.channel}:{self.sink_port}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "channel": self.channel,
            "sink_port": self.sink_port,
            "kind": self.kind,
            "producer_id": self.producer_id,
            "producer_port": self.producer_port,
            "producer_role": self.producer_role,
            "optional": self.optional,
            "empty_allowed": self.empty_allowed,
            "coordinate_space": self.coordinate_space,
        }

@dataclass(frozen=True)
class CompiledResultBinding:
    result_sink_id: str
    terminal_operation_id: str
    payloads: Tuple[CompiledResultPayloadBinding, ...] = ()
    preview_sink_id: str = ""
    schema_version: str = RESULT_BINDING_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "result_sink_id",
            str(self.result_sink_id or "").strip(),
        )
        object.__setattr__(
            self,
            "terminal_operation_id",
            str(self.terminal_operation_id or "").strip(),
        )
        object.__setattr__(
            self,
            "preview_sink_id",
            str(self.preview_sink_id or "").strip(),
        )
        payloads = tuple(
            sorted(
                tuple(self.payloads or ()),
                key=lambda item: (
                    item.channel,
                    item.sink_port,
                    item.kind,
                    item.producer_id,
                    item.producer_port,
                ),
            )
        )
        keys = [item.key for item in payloads]
        if len(keys) != len(set(keys)):
            raise ValueError(
                "Compiled result binding payload keys must be unique."
            )
        object.__setattr__(self, "payloads", payloads)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "result_sink_id": self.result_sink_id,
            "terminal_operation_id": self.terminal_operation_id,
            "preview_sink_id": self.preview_sink_id,
            "payloads": [item.to_dict() for item in self.payloads],
        }

def compiled_payload_binding(
    *,
    channel: str,
    sink_port: str,
    kind: str,
    producer_id: str,
    producer_port: str,
    producer_role: str = "method",
    optional: bool = False,
) -> CompiledResultPayloadBinding:
    normalized_kind = str(kind or "").strip()
    return CompiledResultPayloadBinding(
        channel=channel,
        sink_port=sink_port,
        kind=normalized_kind,
        producer_id=producer_id,
        producer_port=producer_port,
        producer_role=producer_role,
        optional=optional,
        empty_allowed=(
            bool(optional) or normalized_kind in _EMPTY_CAPABLE_KINDS
        ),
        coordinate_space=result_payload_coordinate_space(normalized_kind),
    )


def classify_result_payload_state(
    value: Any,
    *,
    kind: str = "",
    producer_status: str = "",
    optional: bool = False,
) -> ResultPayloadState:
    normalized_status = str(producer_status or "").strip().lower()
    if normalized_status in {
        "developer_bug",
        "runtime_error",
        "user_config_error",
    }:
        return ResultPayloadState.ERROR
    if value is None:
        if normalized_status == "ok_empty" and not optional:
            return ResultPayloadState.EMPTY
        return ResultPayloadState.ABSENT
    try:
        size = getattr(value, "size", None)
        if size is not None and int(size) == 0:
            return ResultPayloadState.EMPTY
    except Exception:
        pass
    if str(kind or "").strip() == "mask":
        try:
            if not bool(value.any()):
                return ResultPayloadState.EMPTY
        except Exception:
            pass
    if isinstance(value, (str, bytes, tuple, list, dict, set)) and not value:
        return ResultPayloadState.EMPTY
    return ResultPayloadState.PRESENT


def result_payload_value(
    payload: Any,
    *,
    port: str,
    kind: str,
) -> Any:
    if payload is None:
        return None
    if isinstance(payload, Mapping):
        if port in payload:
            return payload.get(port)
        return payload.get(kind)
    attribute = {
        "preview": "preview_qimg",
    }.get(str(kind or "").strip(), str(port or kind or "").strip())
    return getattr(payload, attribute, None)


def build_compiled_result_outcome(
    binding: CompiledResultBinding,
    *,
    values_by_sink_port: Mapping[str, Any] | None = None,
    producer_statuses: Mapping[str, str] | None = None,
    issues_by_sink_port: Mapping[str, list[dict]] | None = None,
    overall_status: str = "",
) -> dict[str, Any]:
    values = dict(values_by_sink_port or {})
    statuses = dict(producer_statuses or {})
    overall_problem = str(overall_status or "").strip().lower() in {
        "developer_bug",
        "runtime_error",
        "user_config_error",
    }
    payloads = []
    states = []
    preview_states = []
    for item in binding.payloads:
        issues = (issues_by_sink_port or {}).get(item.key, [])
        failed = any(issue.get("status") in {"runtime_error", "user_config_error", "developer_bug"} for issue in issues)
        state = classify_result_payload_state(
            values.get(item.key),
            kind=item.kind,
            producer_status=(
                "runtime_error"
                if failed or (overall_problem and issues_by_sink_port is None)
                else statuses.get(item.producer_id, "")
            ),
            optional=item.optional,
        )
        (preview_states if item.channel == "preview" else states).append(state)
        payloads.append(
            {
                **item.to_dict(),
                "state": state.value,
                **({"issues": issues} if issues else {}),
            }
        )
    def channel_state(items):
        return next((state.value for state in (ResultPayloadState.ERROR, ResultPayloadState.PRESENT,
                                                ResultPayloadState.EMPTY) if state in items), ResultPayloadState.ABSENT.value)

    return {
        "schema_version": binding.schema_version,
        "result_sink_id": binding.result_sink_id,
        "terminal_operation_id": binding.terminal_operation_id,
        "preview_sink_id": binding.preview_sink_id,
        "state": "error" if overall_problem else channel_state(states),
        "preview_state": channel_state(preview_states),
        "payloads": payloads,
    }
