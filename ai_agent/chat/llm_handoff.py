"""Build the model context and select the attachments allowed for the turn."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .artifact_consent import ArtifactPolicy, artifacts_allowed_by_policy, context_without_attachment_refs
from .contracts import AgentChatRequest
from .transient_images import approved_image_refs


@dataclass(frozen=True)
class AgentLLMHandoffPayload:
    payload: dict[str, Any]
    policy: ArtifactPolicy


def build_llm_handoff_payload(request: AgentChatRequest) -> AgentLLMHandoffPayload:
    payload = request.as_dict()
    metadata = payload["metadata"]
    attachment = payload["attachment_context"]
    policy = _attachment_policy(metadata, attachment)
    if not artifacts_allowed_by_policy(policy):
        attachment["artifact_refs"] = []
    attachment["image_refs"] = approved_image_refs(attachment)
    context = context_without_attachment_refs({
        "request_id": payload["request_id"],
        "session_id": payload["session_id"],
        "agent_role": _mapping(metadata.get("agent_role")),
        "invocation_context": payload["invocation_context"],
        "context_snapshot": payload["context_snapshot"],
        "recent_messages": payload["recent_messages"],
        "recent_actions": payload["recent_actions"],
        "session_summary": _mapping(metadata.get("session_summary")),
        "task_memory": _mapping(metadata.get("task_memory")),
        "delegated_task": _mapping(metadata.get("delegated_task")),
        "task_mode": str(metadata.get("task_mode") or "manual"),
        "permission_mode": str(metadata.get("permission_mode") or "confirm"),
        "task": payload["text"],
        # Withdrawn messages and what earlier work on these messages has already changed.
        **({"message_notes": list(notes)} if (notes := metadata.get("message_notes")) else {}),
    })
    context["attachment_context"] = attachment
    return AgentLLMHandoffPayload(context, policy)


def handoff_policy_for_request(request: AgentChatRequest) -> ArtifactPolicy:
    return _attachment_policy(request.metadata, request.as_dict()["attachment_context"])


def _attachment_policy(metadata, attachment) -> ArtifactPolicy:
    return ArtifactPolicy(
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
    )


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}
