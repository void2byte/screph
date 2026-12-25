from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping


ACTION_REQUEST_SCHEMA = "screph.codegen.action_request.v1"
ACTION_RESOLUTION_SCHEMA = "screph.codegen.action_resolution.v1"
ACTION_RECORD_SCHEMA = "screph.codegen.action_record.v1"

ACTION_TARGETS = frozenset({"user", "ai_agent", "screph", "navigation", "feedback"})
ACTION_KINDS = frozenset({"question", "approval", "consultation", "action"})
ACTION_STATUSES = frozenset({"pending", "resolved", "rejected", "cancelled"})
ACTION_RESPONDERS = frozenset({"user", "ai_agent", "screph"})

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_ACTION_KIND_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,127}$")
_MAX_TITLE_CHARS = 160
_MAX_PROMPT_CHARS = 8_000
_MAX_MESSAGE_CHARS = 8_000
_MAX_PAYLOAD_BYTES = 64 * 1024


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def validate_bounded_id(value: object, *, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not _ID_PATTERN.fullmatch(normalized):
        raise ValueError(f"{field_name} must be a bounded identifier")
    return normalized


def _required_token(value: object, *, field_name: str, allowed: frozenset[str]) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in allowed:
        raise ValueError(f"unsupported {field_name}: {normalized or '<empty>'}")
    return normalized


def _bounded_text(
    value: object,
    *,
    field_name: str,
    limit: int,
    required: bool,
) -> str:
    normalized = str(value or "").strip()
    if required and not normalized:
        raise ValueError(f"{field_name} is required")
    if len(normalized) > int(limit):
        raise ValueError(f"{field_name} exceeds {limit} characters")
    return normalized


def _bounded_payload(value: object, *, field_name: str) -> dict[str, Any]:
    if value is None:
        payload: dict[str, Any] = {}
    elif isinstance(value, Mapping):
        payload = dict(value)
    else:
        raise ValueError(f"{field_name} must be an object")
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be JSON serializable") from exc
    if len(encoded) > _MAX_PAYLOAD_BYTES:
        raise ValueError(f"{field_name} exceeds {_MAX_PAYLOAD_BYTES} bytes")
    return payload


@dataclass(frozen=True)
class AgentIdeActionRequest:
    request_id: str
    session_id: str
    conversation_id: str
    target: str
    kind: str
    title: str
    prompt: str
    action_kind: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = True
    created_at: str = field(default_factory=utc_now_iso)

    @classmethod
    def create(
        cls,
        *,
        session_id: str,
        conversation_id: str,
        target: str,
        kind: str,
        title: str,
        prompt: str,
        action_kind: str = "",
        payload: Mapping[str, Any] | None = None,
        requires_confirmation: bool = True,
        request_id: str | None = None,
    ) -> "AgentIdeActionRequest":
        return cls.from_dict(
            {
                "$schema": ACTION_REQUEST_SCHEMA,
                "request_id": request_id or uuid.uuid4().hex,
                "session_id": session_id,
                "conversation_id": conversation_id,
                "target": target,
                "kind": kind,
                "title": title,
                "prompt": prompt,
                "action_kind": action_kind,
                "payload": dict(payload or {}),
                "requires_confirmation": bool(requires_confirmation),
                "created_at": utc_now_iso(),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentIdeActionRequest":
        source = dict(payload or {})
        schema = str(source.get("$schema") or ACTION_REQUEST_SCHEMA)
        if schema != ACTION_REQUEST_SCHEMA:
            raise ValueError(f"unsupported action request schema: {schema}")
        target = _required_token(
            source.get("target"), field_name="target", allowed=ACTION_TARGETS
        )
        kind = _required_token(
            source.get("kind"), field_name="kind", allowed=ACTION_KINDS
        )
        action_kind = str(source.get("action_kind") or "").strip().lower()
        if action_kind and not _ACTION_KIND_PATTERN.fullmatch(action_kind):
            raise ValueError("action_kind must be a bounded dotted identifier")
        if kind == "action" and not action_kind:
            raise ValueError("action requests require action_kind")
        if target in {"screph", "navigation", "feedback"} and kind != "action":
            raise ValueError(f"the {target} target accepts only typed action requests")
        if target in {"navigation", "feedback"} and bool(
            source.get("requires_confirmation", True)
        ):
            raise ValueError(f"{target} requests cannot require user confirmation")
        if target == "feedback" and action_kind not in {
            "feedback.attach_code", "feedback.attach_ui", "feedback.open_chat",
        }:
            raise ValueError("Unsupported feedback action")
        return cls(
            request_id=validate_bounded_id(
                source.get("request_id"), field_name="request_id"
            ),
            session_id=validate_bounded_id(
                source.get("session_id"), field_name="session_id"
            ),
            conversation_id=validate_bounded_id(
                source.get("conversation_id"), field_name="conversation_id"
            ),
            target=target,
            kind=kind,
            title=_bounded_text(
                source.get("title"),
                field_name="title",
                limit=_MAX_TITLE_CHARS,
                required=True,
            ),
            prompt=_bounded_text(
                source.get("prompt"),
                field_name="prompt",
                limit=_MAX_PROMPT_CHARS,
                required=True,
            ),
            action_kind=action_kind,
            payload=_bounded_payload(source.get("payload"), field_name="payload"),
            requires_confirmation=bool(source.get("requires_confirmation", True)),
            created_at=_bounded_text(
                source.get("created_at") or utc_now_iso(),
                field_name="created_at",
                limit=64,
                required=True,
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "$schema": ACTION_REQUEST_SCHEMA,
            "request_id": self.request_id,
            "session_id": self.session_id,
            "conversation_id": self.conversation_id,
            "target": self.target,
            "kind": self.kind,
            "title": self.title,
            "prompt": self.prompt,
            "action_kind": self.action_kind,
            "payload": dict(self.payload or {}),
            "requires_confirmation": bool(self.requires_confirmation),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class AgentIdeActionResolution:
    request_id: str
    status: str
    responder: str
    message: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)
    resolved_at: str = field(default_factory=utc_now_iso)

    @classmethod
    def create(
        cls,
        *,
        request_id: str,
        status: str,
        responder: str,
        message: str = "",
        payload: Mapping[str, Any] | None = None,
    ) -> "AgentIdeActionResolution":
        return cls.from_dict(
            {
                "$schema": ACTION_RESOLUTION_SCHEMA,
                "request_id": request_id,
                "status": status,
                "responder": responder,
                "message": message,
                "payload": dict(payload or {}),
                "resolved_at": utc_now_iso(),
            }
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentIdeActionResolution":
        source = dict(payload or {})
        schema = str(source.get("$schema") or ACTION_RESOLUTION_SCHEMA)
        if schema != ACTION_RESOLUTION_SCHEMA:
            raise ValueError(f"unsupported action resolution schema: {schema}")
        status = _required_token(
            source.get("status"),
            field_name="status",
            allowed=frozenset({"resolved", "rejected", "cancelled"}),
        )
        return cls(
            request_id=validate_bounded_id(
                source.get("request_id"), field_name="request_id"
            ),
            status=status,
            responder=_required_token(
                source.get("responder"),
                field_name="responder",
                allowed=ACTION_RESPONDERS,
            ),
            message=_bounded_text(
                source.get("message"),
                field_name="message",
                limit=_MAX_MESSAGE_CHARS,
                required=False,
            ),
            payload=_bounded_payload(source.get("payload"), field_name="payload"),
            resolved_at=_bounded_text(
                source.get("resolved_at") or utc_now_iso(),
                field_name="resolved_at",
                limit=64,
                required=True,
            ),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "$schema": ACTION_RESOLUTION_SCHEMA,
            "request_id": self.request_id,
            "status": self.status,
            "responder": self.responder,
            "message": self.message,
            "payload": dict(self.payload or {}),
            "resolved_at": self.resolved_at,
        }


@dataclass(frozen=True)
class AgentIdeActionRecord:
    request: AgentIdeActionRequest
    status: str = "pending"
    resolution: AgentIdeActionResolution | None = None

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "AgentIdeActionRecord":
        source = dict(payload or {})
        if str(source.get("$schema") or "") != ACTION_RECORD_SCHEMA:
            raise ValueError("unsupported action record schema")
        request_payload = source.get("request")
        if not isinstance(request_payload, Mapping):
            raise ValueError("action record request must be an object")
        request = AgentIdeActionRequest.from_dict(request_payload)
        status = _required_token(
            source.get("status"), field_name="status", allowed=ACTION_STATUSES
        )
        raw_resolution = source.get("resolution")
        resolution = (
            AgentIdeActionResolution.from_dict(raw_resolution)
            if isinstance(raw_resolution, Mapping)
            else None
        )
        if status == "pending" and resolution is not None:
            raise ValueError("pending action record cannot contain a resolution")
        if status != "pending" and resolution is None:
            raise ValueError("terminal action record requires a resolution")
        if resolution is not None and resolution.request_id != request.request_id:
            raise ValueError("action record request/resolution identity mismatch")
        if resolution is not None and resolution.status != status:
            raise ValueError("action record status/resolution mismatch")
        return cls(request=request, status=status, resolution=resolution)

    def as_dict(self) -> dict[str, Any]:
        return {
            "$schema": ACTION_RECORD_SCHEMA,
            "request": self.request.as_dict(),
            "status": self.status,
            "resolution": self.resolution.as_dict() if self.resolution else None,
        }


@dataclass(frozen=True)
class CodegenWorkerResult:
    success: bool
    payload: Mapping[str, Any] = field(default_factory=dict)
    error: str = ""

    @classmethod
    def completed(cls, payload: Mapping[str, Any]) -> "CodegenWorkerResult":
        return cls(success=True, payload=dict(payload or {}))

    @classmethod
    def failed(
        cls,
        error: str,
        *,
        payload: Mapping[str, Any] | None = None,
    ) -> "CodegenWorkerResult":
        return cls(
            success=False,
            payload=dict(payload or {}),
            error=str(error or "").strip(),
        )
