"""Versioned line-delimited JSON protocol for the support-chat helper process."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

PROTOCOL_VERSION = "screph-support-chat.v1"
REQUEST_OPERATIONS = frozenset(
    {
        "chat.create-request",
        "chat.act-request",
        "chat.fetch-change",
        "chat.request-deletion",
    }
)
# A helper without these operations still carries ordinary messages.
OPTIONAL_CAPABILITIES = REQUEST_OPERATIONS | {"chat.submit-context", "chat.submit-context-media"}
PROTOCOL_CAPABILITIES = OPTIONAL_CAPABILITIES | {
    "protocol.describe",
    "chat.fetch",
    "chat.send",
    "attachment.download",
    "chat.shutdown",
    "typed-errors.v1",
}


class SupportChatProtocolError(ValueError):
    def __init__(self, code: str, message: str, *, request_id: str = "") -> None:
        super().__init__(message)
        self.code = str(code)
        self.request_id = str(request_id)


@dataclass(frozen=True)
class SupportChatRequest:
    request_id: str
    operation: str
    payload: Mapping[str, Any]
    protocol: str = PROTOCOL_VERSION

    def to_wire(self) -> dict[str, Any]:
        if not self.request_id.strip():
            raise SupportChatProtocolError("ipc_missing_id", "IPC request id is empty.")
        if not self.operation.strip():
            raise SupportChatProtocolError(
                "ipc_missing_operation",
                "IPC request operation is empty.",
                request_id=self.request_id,
            )
        return {
            "protocol": self.protocol,
            "id": self.request_id,
            "operation": self.operation,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_wire(cls, value: object) -> "SupportChatRequest":
        if not isinstance(value, dict):
            raise SupportChatProtocolError(
                "ipc_invalid_request", "IPC request must be a JSON object."
            )
        request_id = str(value.get("id") or "").strip()
        protocol = str(value.get("protocol") or "").strip()
        if protocol != PROTOCOL_VERSION:
            raise SupportChatProtocolError(
                "ipc_protocol_unsupported",
                f"Unsupported support-chat protocol {protocol or '<missing>'!r}.",
                request_id=request_id,
            )
        if not request_id:
            raise SupportChatProtocolError("ipc_missing_id", "IPC request id is empty.")
        operation = str(value.get("operation") or "").strip()
        if not operation:
            raise SupportChatProtocolError(
                "ipc_missing_operation",
                "IPC request operation is empty.",
                request_id=request_id,
            )
        payload = value.get("payload")
        if not isinstance(payload, dict):
            raise SupportChatProtocolError(
                "ipc_invalid_payload",
                "IPC request payload must be an object.",
                request_id=request_id,
            )
        return cls(request_id, operation, payload, protocol)


@dataclass(frozen=True)
class SupportChatResponse:
    request_id: str
    status: str
    result: Mapping[str, Any] | None = None
    error: Mapping[str, Any] | None = None
    protocol: str = PROTOCOL_VERSION

    def to_wire(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "protocol": self.protocol,
            "id": self.request_id,
            "status": self.status,
        }
        if self.status == "ok":
            payload["result"] = dict(self.result or {})
        elif self.status == "error":
            payload["error"] = dict(self.error or {})
        else:
            raise SupportChatProtocolError(
                "ipc_invalid_status", f"Invalid IPC response status {self.status!r}."
            )
        return payload

    @classmethod
    def from_wire(cls, value: object) -> "SupportChatResponse":
        if not isinstance(value, dict):
            raise SupportChatProtocolError(
                "ipc_invalid_response", "IPC response must be a JSON object."
            )
        request_id = str(value.get("id") or "").strip()
        protocol = str(value.get("protocol") or "").strip()
        if protocol != PROTOCOL_VERSION:
            raise SupportChatProtocolError(
                "ipc_protocol_unsupported",
                f"Unsupported support-chat protocol {protocol or '<missing>'!r}.",
                request_id=request_id,
            )
        if not request_id:
            raise SupportChatProtocolError(
                "ipc_missing_id", "IPC response id is empty."
            )
        status = str(value.get("status") or "").strip()
        if status == "ok":
            result = value.get("result")
            if not isinstance(result, dict):
                raise SupportChatProtocolError(
                    "ipc_invalid_result",
                    "IPC response result must be an object.",
                    request_id=request_id,
                )
            return cls(request_id, status, result=result, protocol=protocol)
        if status == "error":
            error = value.get("error")
            if not isinstance(error, dict):
                raise SupportChatProtocolError(
                    "ipc_invalid_error",
                    "IPC response error must be an object.",
                    request_id=request_id,
                )
            return cls(request_id, status, error=error, protocol=protocol)
        raise SupportChatProtocolError(
            "ipc_invalid_status",
            f"Invalid IPC response status {status or '<missing>'!r}.",
            request_id=request_id,
        )


def protocol_description() -> dict[str, Any]:
    return {
        "protocol": PROTOCOL_VERSION,
        "capabilities": sorted(PROTOCOL_CAPABILITIES),
    }
