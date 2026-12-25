"""Versioned, bounded GUI runtime event envelope."""

from __future__ import annotations

import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

GUI_EVENT_VERSION = 1
MAX_GUI_EVENT_BYTES = 32_768
MAX_GUI_EVENT_TEXT = 4_096
_LEGACY_EVENT_TYPES = frozenset(
    {
        "match",
        "progress",
        "screen",
        "source_status",
        "step",
        "template",
        "text_search",
    }
)


class GuiRuntimeEventError(ValueError):
    """A GUI runtime event is malformed, unbounded or misaddressed."""


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GuiRuntimeEventError(f"{field} must be a non-empty string")
    normalized = value.strip()
    if len(normalized) > MAX_GUI_EVENT_TEXT:
        raise GuiRuntimeEventError(f"{field} exceeds the text limit")
    return normalized


def canonical_gui_event_type(value: Any) -> str:
    normalized = _required_text(value, "event type")
    if normalized.startswith("gui."):
        suffix = normalized[4:]
    else:
        suffix = normalized
    if suffix not in _LEGACY_EVENT_TYPES:
        raise GuiRuntimeEventError(f"unsupported GUI event type: {value!r}")
    return f"gui.{suffix}"


@dataclass(frozen=True, slots=True)
class GuiRuntimeEventEnvelope:
    version: int
    session_id: str
    run_id: str
    seq: int
    event_type: str
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        if isinstance(self.version, bool):
            raise GuiRuntimeEventError("version must be an integer")
        try:
            normalized_version = int(self.version)
        except (TypeError, ValueError) as exc:
            raise GuiRuntimeEventError("version must be an integer") from exc
        if normalized_version != GUI_EVENT_VERSION:
            raise GuiRuntimeEventError(
                f"unsupported GUI event version: {self.version!r}"
            )
        object.__setattr__(self, "version", GUI_EVENT_VERSION)
        object.__setattr__(
            self,
            "session_id",
            _required_text(self.session_id, "session_id"),
        )
        object.__setattr__(
            self,
            "run_id",
            _required_text(self.run_id, "run_id"),
        )
        if isinstance(self.seq, bool) or not isinstance(self.seq, int):
            raise GuiRuntimeEventError("seq must be a positive integer")
        if self.seq < 1:
            raise GuiRuntimeEventError("seq must be a positive integer")
        object.__setattr__(
            self,
            "event_type",
            canonical_gui_event_type(self.event_type),
        )
        if not isinstance(self.payload, Mapping):
            raise GuiRuntimeEventError("payload must be an object")
        if any(not isinstance(key, str) for key in self.payload):
            raise GuiRuntimeEventError("payload keys must be strings")
        detached_payload = dict(self.payload)
        object.__setattr__(
            self,
            "payload",
            MappingProxyType(detached_payload),
        )
        try:
            encoded = json.dumps(
                self.to_dict(),
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise GuiRuntimeEventError(
                f"payload is not JSON serializable: {exc}"
            ) from exc
        if len(encoded) > MAX_GUI_EVENT_BYTES:
            raise GuiRuntimeEventError(f"GUI event exceeds {MAX_GUI_EVENT_BYTES} bytes")

    @property
    def legacy_type(self) -> str:
        return self.event_type.removeprefix("gui.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "seq": self.seq,
            "type": self.event_type,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "GuiRuntimeEventEnvelope":
        if not isinstance(value, Mapping):
            raise GuiRuntimeEventError("event envelope must be an object")
        try:
            version = value["version"]
            session_id = value["session_id"]
            run_id = value["run_id"]
            seq = value["seq"]
            event_type = value["type"]
            payload = value["payload"]
        except KeyError as exc:
            raise GuiRuntimeEventError(
                f"event envelope is missing {exc.args[0]!r}"
            ) from exc
        return cls(
            version=version,
            session_id=session_id,
            run_id=run_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
        )

    @classmethod
    def from_legacy(
        cls,
        value: Mapping[str, Any],
        *,
        session_id: str,
        run_id: str,
        seq: int,
    ) -> "GuiRuntimeEventEnvelope":
        if not isinstance(value, Mapping):
            raise GuiRuntimeEventError("legacy event must be an object")
        event_type = value.get("type")
        payload = {key: item for key, item in value.items() if key != "type"}
        return cls(
            version=GUI_EVENT_VERSION,
            session_id=session_id,
            run_id=run_id,
            seq=seq,
            event_type=event_type,
            payload=payload,
        )


__all__ = [
    "GUI_EVENT_VERSION",
    "MAX_GUI_EVENT_BYTES",
    "MAX_GUI_EVENT_TEXT",
    "GuiRuntimeEventEnvelope",
    "GuiRuntimeEventError",
    "canonical_gui_event_type",
]
