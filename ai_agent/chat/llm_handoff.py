"""LLM handoff payload enforcement for agent workspace chat."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ..redaction import RedactionPolicy, RedactionResult, redact_context_payload
from .contracts import AgentChatRequest


@dataclass(frozen=True)
class AgentLLMHandoffPayload:
    payload: dict[str, Any]
    report: dict[str, Any]
    policy: RedactionPolicy

    @property
    def has_redactions(self) -> bool:
        return bool(self.report.get("has_redactions"))

    def compact_report(self) -> dict[str, Any]:
        summary = _mapping(self.report.get("summary"))
        return {
            "has_redactions": bool(self.report.get("has_redactions")),
            "redacted_item_count": int(summary.get("redacted_item_count") or 0),
            "by_reason": _mapping(summary.get("by_reason")),
        }


def build_llm_handoff_payload(
    request: AgentChatRequest,
) -> AgentLLMHandoffPayload:
    raw_payload = _handoff_payload_from_request(request)
    policy = handoff_policy_for_request(request)
    result = redact_context_payload(raw_payload, policy=policy)
    payload = _mapping(result.payload)
    payload["privacy_constraints"] = {
        "payload_mode": policy.default_payload_mode,
        "allow_images": bool(policy.allow_images),
        "allow_artifacts": bool(policy.allow_artifacts),
        "require_artifact_consent": bool(policy.require_artifact_consent),
        "artifact_consent_granted": bool(policy.artifact_consent_granted),
        "redaction_applied": bool(result.report.get("has_redactions")),
        "redaction_summary": _compact_report(result),
    }
    return AgentLLMHandoffPayload(
        payload=payload,
        report=dict(result.report or {}),
        policy=policy,
    )


def _handoff_payload_from_request(
    request: AgentChatRequest,
) -> dict[str, Any]:
    payload = request.as_dict()
    metadata = _mapping(payload.get("metadata"))
    context_snapshot = _mapping(payload.get("context_snapshot"))
    invocation_context = _mapping(payload.get("invocation_context"))
    task = str(payload.get("text") or "")
    return {
        "request_id": payload.get("request_id", ""),
        "session_id": payload.get("session_id", ""),
        "agent_role": _mapping(metadata.get("agent_role")),
        "invocation_context": invocation_context,
        "context_snapshot": context_snapshot,
        "recent_messages": list(payload.get("recent_messages") or []),
        "recent_actions": list(payload.get("recent_actions") or []),
        "attachment_context": _mapping(payload.get("attachment_context")),
        "session_summary": _mapping(metadata.get("session_summary")),
        "task_memory": _mapping(metadata.get("task_memory")),
        "delegated_task": _mapping(metadata.get("delegated_task")),
        "task_mode": str(metadata.get("task_mode") or "manual"),
        "permission_mode": str(metadata.get("permission_mode") or "confirm"),
        "task": task,
        # Withdrawn messages and what earlier work on these messages has already changed.
        **({"message_notes": list(notes)} if (notes := metadata.get("message_notes")) else {}),
    }


def handoff_policy_for_request(request: AgentChatRequest) -> RedactionPolicy:
    payload = request.as_dict()
    metadata = _mapping(payload.get("metadata"))
    attachment = _mapping(payload.get("attachment_context"))
    return RedactionPolicy(
        default_payload_mode=str(
            metadata.get("payload_mode")
            or attachment.get("mode")
            or "text_only"
        ),
        allow_images=bool(attachment.get("allow_images")),
        allow_artifacts=bool(attachment.get("allow_artifacts")),
        require_artifact_consent=bool(
            attachment.get("require_artifact_consent", True)
        ),
        artifact_consent_granted=bool(
            attachment.get("artifact_consent_granted")
        ),
        show_report=True,
        allowed_absolute_path_prefixes=(),
    )


def _compact_report(result: RedactionResult) -> dict[str, Any]:
    report = _mapping(result.report)
    summary = _mapping(report.get("summary"))
    return {
        "has_redactions": bool(report.get("has_redactions")),
        "redacted_item_count": int(summary.get("redacted_item_count") or 0),
        "by_reason": _mapping(summary.get("by_reason")),
    }


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}
