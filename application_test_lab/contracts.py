"""Versioned contracts shared by the test-lab GUI and the live Screph agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Mapping


PROTOCOL_VERSION = 2
SESSION_HELLO_FORMAT = "screph.application-test-session.hello.v1"
RUN_REPORT_FORMAT = "screph.application-test-run-report.v1"
MAX_REQUEST_MESSAGE_BYTES = 1024 * 1024
MAX_RESPONSE_MESSAGE_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class ScenarioParameter:
    name: str
    title: str
    kind: str
    default: Any
    minimum: int = 0
    maximum: int = 1000
    choices: tuple[str, ...] = ()

    def validate(self, value: object) -> object:
        if self.kind == "bool" and type(value) is bool:
            return value
        if self.kind == "int" and type(value) is int and self.minimum <= value <= self.maximum:
            return value
        if self.kind == "choice" and isinstance(value, str) and value in self.choices:
            return value
        if self.kind == "text" and isinstance(value, str) and len(value) <= self.maximum and not any(ord(c) < 32 for c in value):
            return value
        raise ValueError(f"Invalid scenario parameter {self.name}: {value!r}")


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class ScenarioDefinition:
    scenario_id: str
    group: str
    title: str
    description: str
    estimated_seconds: int
    default_selected: bool = True
    mutates_workspace: bool = False
    capability: str = "core"
    parameters: tuple[ScenarioParameter, ...] = ()

    def to_document(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    scenario_id: str
    status: str
    started_at: str
    completed_at: str
    duration_ms: int
    summary: str
    evidence: Mapping[str, Any] = field(default_factory=dict)
    error: str = ""
    details: str = ""
    iteration: int = 1

    def to_document(self) -> dict[str, Any]:
        document = asdict(self)
        document["evidence"] = dict(self.evidence)
        return document


def encode_message(document: Mapping[str, Any]) -> bytes:
    import json

    payload = dict(document)
    payload.setdefault("protocol_version", PROTOCOL_VERSION)
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )


def decode_message(line: bytes, *, max_bytes: int = MAX_REQUEST_MESSAGE_BYTES) -> dict[str, Any]:
    import json

    if len(line) > max_bytes:
        raise ValueError(f"Application test message exceeds {max_bytes / (1024 * 1024):g} MiB")
    document = json.loads(line.decode("utf-8"))
    if not isinstance(document, dict):
        raise ValueError("Application test message must be a JSON object")
    if int(document.get("protocol_version", 0)) != PROTOCOL_VERSION:
        raise ValueError("Unsupported application test protocol version")
    return document


__all__ = [
    "PROTOCOL_VERSION",
    "RUN_REPORT_FORMAT",
    "SESSION_HELLO_FORMAT",
    "ScenarioDefinition",
    "ScenarioParameter",
    "ScenarioResult",
    "decode_message",
    "encode_message",
    "utc_now",
]
