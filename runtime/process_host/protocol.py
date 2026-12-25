"""Strict line-framed protocol for controlled child processes."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from .contracts import PROCESS_PROTOCOL_VERSION


class ProcessProtocolError(ValueError):
    """A child emitted a malformed or unsupported protocol frame."""


@dataclass(frozen=True, slots=True)
class ProcessProtocolMessage:
    message_type: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        if self.message_type not in {"ready", "event", "terminal"}:
            raise ProcessProtocolError(
                f"unsupported child message type: {self.message_type}"
            )
        if not isinstance(self.payload, Mapping):
            raise ProcessProtocolError("protocol payload must be an object")
        object.__setattr__(self, "payload", _portable_mapping(self.payload))


def decode_protocol_line(line: bytes, *, maximum_bytes: int) -> ProcessProtocolMessage:
    if not isinstance(line, bytes):
        raise TypeError("protocol line must be bytes")
    if not line:
        raise ProcessProtocolError("protocol line is empty")
    if len(line) > maximum_bytes:
        raise ProcessProtocolError(
            f"protocol line exceeds {maximum_bytes} bytes"
        )
    try:
        decoded = line.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProcessProtocolError("protocol line is not UTF-8") from exc
    try:
        document = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise ProcessProtocolError("protocol line is not valid JSON") from exc
    if not isinstance(document, dict):
        raise ProcessProtocolError("protocol message must be an object")
    if set(document) != {"protocol", "type", "payload"}:
        raise ProcessProtocolError("protocol message fields are unsupported")
    if document["protocol"] != PROCESS_PROTOCOL_VERSION:
        raise ProcessProtocolError("protocol version is unsupported")
    message = ProcessProtocolMessage(
        message_type=str(document["type"] or ""),
        payload=document["payload"],
    )
    if message.message_type == "terminal":
        _validate_terminal_payload(message.payload)
    return message


def encode_stop_message(reason: str) -> bytes:
    normalized = str(reason or "").strip() or "stop requested"
    return (
        json.dumps(
            {
                "protocol": PROCESS_PROTOCOL_VERSION,
                "type": "stop",
                "payload": {"reason": normalized},
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )


def encode_control_message(payload: Mapping[str, Any], *, maximum_bytes: int) -> bytes:
    """Frame application-specific input without exposing a raw stdin handle."""
    # Validate the same portable, bounded shape used for child events.
    _portable_mapping(payload)
    encoded = (json.dumps({"protocol": PROCESS_PROTOCOL_VERSION,
                           "type": "control", "payload": dict(payload)},
                          ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8") + b"\n")
    if len(encoded) > maximum_bytes:
        raise ProcessProtocolError("control message exceeds the configured byte limit")
    return encoded


def _validate_terminal_payload(payload: Mapping[str, Any]) -> None:
    if set(payload) != {"status", "summary", "result"}:
        raise ProcessProtocolError("terminal payload fields are unsupported")
    status = str(payload.get("status") or "")
    if status not in {"succeeded", "failed", "cancelled"}:
        raise ProcessProtocolError("terminal status is unsupported")
    if not isinstance(payload.get("summary"), str):
        raise ProcessProtocolError("terminal summary must be text")
    if not isinstance(payload.get("result"), Mapping):
        raise ProcessProtocolError("terminal result must be an object")


def _portable_mapping(value: Mapping[str, Any]) -> Mapping[str, Any]:
    if any(not isinstance(key, str) for key in value):
        raise ProcessProtocolError("protocol payload mapping keys must be text")
    return MappingProxyType(
        {
            str(key): _portable(item, path=str(key), depth=0)
            for key, item in value.items()
        }
    )


def _portable(value: object, *, path: str, depth: int) -> object:
    if depth > 16:
        raise ProcessProtocolError(f"protocol payload exceeds nesting at {path}")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProcessProtocolError(
                f"protocol payload contains a non-finite number at {path}"
            )
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ProcessProtocolError(
                f"protocol payload contains a non-text key at {path}"
            )
        return MappingProxyType(
            {
                key: _portable(
                    item,
                    path=f"{path}.{key}",
                    depth=depth + 1,
                )
                for key, item in value.items()
            }
        )
    if isinstance(value, list):
        return tuple(
            _portable(
                item,
                path=f"{path}[{index}]",
                depth=depth + 1,
            )
            for index, item in enumerate(value)
        )
    raise ProcessProtocolError(
        f"protocol payload contains unsupported {type(value).__name__} at {path}"
    )


__all__ = [
    "ProcessProtocolError",
    "ProcessProtocolMessage",
    "decode_protocol_line",
    "encode_stop_message",
    "encode_control_message",
]
