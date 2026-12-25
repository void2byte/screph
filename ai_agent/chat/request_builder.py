"""Build generic agent chat requests from workspace state."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping
from uuid import uuid4

from .contracts import (
    AgentAttachmentContext,
    AgentChatRequest,
    AgentInvocationContext,
)
from .artifact_consent import artifacts_allowed_by_policy, artifact_policy_for_policy
from .artifact_consent import collect_context_artifact_refs
from .roles import resolve_agent_role
from .session_summary import build_workspace_session_summary, compact_session_summary
from .workspace_store import AgentWorkspaceStore
from ..redaction import build_redaction_policy


@dataclass(frozen=True)
class WorkspaceChatHistory:
    messages: tuple
    actions: tuple
    summary: dict


def read_workspace_chat_history(store, competence, *, message_limit=20, action_limit=20):
    from ..conversations.message_queue import for_model, known_messages

    rows = known_messages(store, limit=200)
    messages = tuple(_history_message(for_model(row)) for row in rows[-message_limit:])
    actions = () if competence == "model_training" else tuple(store.load_actions(limit=action_limit))
    return WorkspaceChatHistory(
        messages, actions, compact_session_summary(build_workspace_session_summary(store, messages=rows)))


def build_workspace_chat_request(
    store: AgentWorkspaceStore,
    *,
    text: str,
    invocation_context: AgentInvocationContext | Mapping[str, Any],
    context_snapshot: Mapping[str, Any],
    settings: Any = None,
    user_message_id: str = "",
    recent_message_limit: int = 20,
    recent_action_limit: int = 20,
    artifact_ref_limit: int = 50,
    artifact_consent_granted: bool = False,
    consent_covers_reads: bool = False,
    retained_attachment_context: Mapping[str, Any] | None = None,
    history: WorkspaceChatHistory | None = None,
) -> AgentChatRequest:
    from ..conversations.store import ConversationStore

    invocation_payload = _invocation_context_dict(invocation_context)
    if retained_attachment_context is None:
        attachment_context = build_attachment_context(
            store, settings=settings, context_snapshot=context_snapshot,
            artifact_ref_limit=max(1, int(artifact_ref_limit)),
            artifact_consent_granted=artifact_consent_granted,
            consent_covers_reads=consent_covers_reads)
        payload_mode = attachment_context.mode
    else:
        attachment_context = retained_attachment_context
        payload_mode = attachment_context.get("mode", "text_only")
    agent_role = resolve_agent_role(
        invocation_payload,
        settings=settings,
        context_snapshot=context_snapshot,
    )
    if history is None:
        history = read_workspace_chat_history(store, invocation_payload.get("competence"),
            message_limit=max(1, int(recent_message_limit)), action_limit=max(1, int(recent_action_limit)))
    return AgentChatRequest(
        request_id=f"chatreq_{uuid4().hex}",
        session_id=store.session_id,
        user_message_id=str(user_message_id or ""),
        context_snapshot_id=str(context_snapshot.get("id") or ""),
        text=str(text or ""),
        invocation_context=invocation_payload,
        context_snapshot=deepcopy(dict(context_snapshot or {})),
        attachment_context=attachment_context,
        recent_messages=history.messages,
        recent_actions=history.actions,
        metadata={
            "builder": "workspace",
            "payload_mode": payload_mode,
            "agent_role": agent_role.as_dict(),
            "session_summary": history.summary,
        },
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        backend_context=ConversationStore(store).execution_context(),
    )


def build_attachment_context(
    store: AgentWorkspaceStore,
    *,
    settings: Any = None,
    context_snapshot: Mapping[str, Any] | None = None,
    artifact_ref_limit: int = 50,
    artifact_consent_granted: bool = False,
    consent_covers_reads: bool = False,
) -> AgentAttachmentContext:
    policy = build_redaction_policy(
        settings,
        artifact_consent_granted=artifact_consent_granted,
    )
    snapshot_payload = _mapping(_mapping(context_snapshot).get("payload"))
    if str(snapshot_payload.get("competence") or "") == "model_training":
        stored_refs = tuple(
            store.load_artifact_refs(limit=max(1, int(artifact_ref_limit)))
        )
        context_refs = tuple(
            collect_context_artifact_refs(
                snapshot_payload,
            )
        )
        return AgentAttachmentContext(
            mode="text_only",
            artifact_refs=(),
            image_refs=(),
            allow_images=False,
            allow_artifacts=False,
            require_artifact_consent=True,
            artifact_consent_granted=False,
            blocked_artifact_ref_count=len(
                _dedupe_refs((*stored_refs, *context_refs))
            ),
            blocked_image_ref_count=0,
            metadata={
                "artifact_policy": "model_training_sanitized_only",
                "attachment_retention_mode": "metadata_only",
                "stored_attachment_count": 0,
                "image_attachment_count": 0,
            },
        )
    refs = tuple(
        _dedupe_refs(
            (
                *store.load_artifact_refs(limit=max(1, int(artifact_ref_limit))),
                *collect_context_artifact_refs(
                    snapshot_payload,
                ),
            )
        )
    )
    retention_mode = str(
        getattr(settings, "attachment_retention_mode", "metadata_only")
        or "metadata_only"
    )
    stored_attachments = tuple(
        store.materialize_attachment_records(
            context_payload=snapshot_payload,
            project_path=str(snapshot_payload.get("project_path") or ""),
            retention_mode=retention_mode,
            artifact_ref_limit=max(1, int(artifact_ref_limit)),
        )
    )
    artifacts_allowed = artifacts_allowed_by_policy(policy)
    image_refs = tuple(
        _image_ref_from_attachment(item)
        for item in stored_attachments
        if str(_mapping(item).get("media_kind") or "") == "image"
    )
    image_refs = tuple(item for item in image_refs if item)
    images_allowed = bool(policy.allow_images)
    return AgentAttachmentContext(
        mode=policy.default_payload_mode,
        artifact_refs=refs if artifacts_allowed else (),
        image_refs=image_refs if images_allowed else (),
        allow_images=images_allowed,
        allow_artifacts=policy.allow_artifacts,
        require_artifact_consent=policy.require_artifact_consent,
        artifact_consent_granted=policy.artifact_consent_granted,
        consent_covers_reads=consent_covers_reads,
        blocked_artifact_ref_count=0 if artifacts_allowed else len(refs),
        blocked_image_ref_count=0 if images_allowed else len(image_refs),
        metadata={
            "artifact_policy": artifact_policy_for_policy(policy, artifacts_allowed),
            "attachment_retention_mode": retention_mode,
            "stored_attachment_count": len(stored_attachments),
            "image_attachment_count": len(image_refs),
        },
    )


def compact_chat_request(request: AgentChatRequest) -> dict[str, Any]:
    payload = request.as_dict()
    metadata = _mapping(payload.get("metadata"))
    attachment_context = _mapping(payload.get("attachment_context"))
    context_snapshot = _mapping(payload.get("context_snapshot"))
    report = _mapping(context_snapshot.get("redaction_report"))
    summary = _mapping(report.get("summary"))
    agent_role = _mapping(metadata.get("agent_role"))
    return {
        "request_id": payload.get("request_id", ""),
        "session_id": payload.get("session_id", ""),
        "user_message_id": payload.get("user_message_id", ""),
        "context_snapshot_id": payload.get("context_snapshot_id", ""),
        "payload_mode": metadata.get("payload_mode", ""),
        "agent_role": {
            "key": str(agent_role.get("key") or ""),
            "competence": str(agent_role.get("competence") or ""),
        },
        "session_summary": _mapping(metadata.get("session_summary")),
        "recent_message_count": len(payload.get("recent_messages") or []),
        "recent_action_count": len(payload.get("recent_actions") or []),
        "attachment_context": {
            "artifact_ref_count": len(attachment_context.get("artifact_refs") or []),
            "image_ref_count": len(attachment_context.get("image_refs") or []),
            "allow_artifacts": bool(attachment_context.get("allow_artifacts")),
            "require_artifact_consent": bool(
                attachment_context.get("require_artifact_consent")
            ),
            "artifact_consent_granted": bool(
                attachment_context.get("artifact_consent_granted")
            ),
            "blocked_artifact_ref_count": int(
                attachment_context.get("blocked_artifact_ref_count") or 0
            ),
            "blocked_image_ref_count": int(
                attachment_context.get("blocked_image_ref_count") or 0
            ),
            "attachment_retention_mode": _mapping(
                attachment_context.get("metadata")
            ).get(
                "attachment_retention_mode",
                "",
            ),
            "stored_attachment_count": int(
                _mapping(attachment_context.get("metadata")).get(
                    "stored_attachment_count"
                )
                or 0
            ),
            "artifact_policy": _mapping(attachment_context.get("metadata")).get(
                "artifact_policy",
                "",
            ),
        },
        "redaction": {
            "has_redactions": bool(report.get("has_redactions")),
            "summary": summary,
        },
    }


def _invocation_context_dict(
    value: AgentInvocationContext | Mapping[str, Any],
) -> dict[str, Any]:
    if isinstance(value, AgentInvocationContext):
        return value.as_dict()
    return _mapping(value)


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _dedupe_refs(items: tuple[Mapping[str, Any], ...] | list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in items:
        row = _mapping(item)
        key = (
            str(row.get("id") or row.get("artifact_id") or ""),
            str(row.get("path") or ""),
            str(row.get("uri") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    return rows


def _image_ref_from_attachment(value: Mapping[str, Any]) -> dict[str, Any]:
    row = _mapping(value)
    path = str(row.get("thumbnail_path") or row.get("stored_path") or row.get("source_path") or "").strip()
    if not path:
        return {}
    return {
        "id": str(row.get("artifact_id") or row.get("id") or ""),
        "label": str(row.get("label") or ""),
        "path": path,
        "thumbnail_path": str(row.get("thumbnail_path") or ""),
        "mime_type": str(row.get("mime_type") or ""),
        "width": int(row.get("width") or 0),
        "height": int(row.get("height") or 0),
        "status": str(row.get("status") or ""),
        "retention_mode": str(row.get("retention_mode") or ""),
    }


def _history_message(value: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the selected message whole without reviving old task authority."""
    row = dict(value)
    metadata = row.get("metadata")
    if isinstance(metadata, Mapping) and "task_memory" in metadata:
        row["metadata"] = {key: value for key, value in metadata.items() if key != "task_memory"}
    return deepcopy(row)
