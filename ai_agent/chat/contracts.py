"""Generic agent chat contracts.

These DTOs are intentionally independent from Screph Code contracts. Codegen can
adapt into them later, but the agent workspace owns session identity and
history shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .transient_images import AgentTransientImage


@dataclass(frozen=True)
class AgentInvocationContext:
    surface: str
    action: str = ""
    project_bound: bool = False
    safety_scope: str = "runtime"
    competence: str = "agent"
    role_hint: str = "agent"
    allowed_actions: tuple[str, ...] = ()
    policy_gates: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "surface": str(self.surface or ""),
            "action": str(self.action or ""),
            "project_bound": bool(self.project_bound),
            "safety_scope": str(self.safety_scope or ""),
            "competence": str(self.competence or ""),
            "role_hint": str(self.role_hint or ""),
            "allowed_actions": list(self.allowed_actions or ()),
            "policy_gates": dict(self.policy_gates or {}),
        }


@dataclass(frozen=True)
class AgentChatMessage:
    id: str
    session_id: str
    role: str
    content: str
    kind: str = "message"
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": str(self.id or ""),
            "session_id": str(self.session_id or ""),
            "role": str(self.role or ""),
            "kind": str(self.kind or "message"),
            "content": str(self.content or ""),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


@dataclass(frozen=True)
class AgentAttachmentContext:
    mode: str = "text_only"
    artifact_refs: tuple[Mapping[str, Any], ...] = ()
    image_refs: tuple[Mapping[str, Any], ...] = ()
    allow_images: bool = False
    allow_artifacts: bool = False
    require_artifact_consent: bool = True
    artifact_consent_granted: bool = False
    # A consent of the chat names its attached images. Only the consent with which a connected agent
    # opened its task also covers the images that agent reads by itself.
    consent_covers_reads: bool = False
    blocked_artifact_ref_count: int = 0
    blocked_image_ref_count: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "mode": str(self.mode or "text_only"),
            "artifact_refs": [_mapping(ref) for ref in self.artifact_refs],
            "image_refs": [_mapping(ref) for ref in self.image_refs],
            "allow_images": bool(self.allow_images),
            "allow_artifacts": bool(self.allow_artifacts),
            "require_artifact_consent": bool(self.require_artifact_consent),
            "artifact_consent_granted": bool(self.artifact_consent_granted),
            "consent_covers_reads": bool(self.consent_covers_reads),
            "blocked_artifact_ref_count": int(self.blocked_artifact_ref_count or 0),
            "blocked_image_ref_count": int(self.blocked_image_ref_count or 0),
            "metadata": dict(self.metadata or {}),
        }


@dataclass(frozen=True)
class AgentChatRequest:
    request_id: str
    session_id: str
    text: str
    invocation_context: Mapping[str, Any] = field(default_factory=dict)
    context_snapshot: Mapping[str, Any] = field(default_factory=dict)
    attachment_context: AgentAttachmentContext | Mapping[str, Any] = field(
        default_factory=AgentAttachmentContext
    )
    recent_messages: tuple[Mapping[str, Any], ...] = ()
    recent_actions: tuple[Mapping[str, Any], ...] = ()
    user_message_id: str = ""
    context_snapshot_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""
    transient_images: tuple[AgentTransientImage, ...] = field(default=(), repr=False)
    selected_skill_paths: tuple[str, ...] = ()
    backend_context: Any = field(default=None, repr=False, compare=False)
    # ``conversations.message_queue.TurnMessages``: what the person writes and withdraws during the request.
    messages: Any = field(default=None, repr=False, compare=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "request_id": str(self.request_id or ""),
            "session_id": str(self.session_id or ""),
            "user_message_id": str(self.user_message_id or ""),
            "context_snapshot_id": str(self.context_snapshot_id or ""),
            "text": str(self.text or ""),
            "selected_skill_paths": list(self.selected_skill_paths),
            "invocation_context": _mapping(self.invocation_context),
            "context_snapshot": _mapping(self.context_snapshot),
            "attachment_context": _attachment_context_dict(
                self.attachment_context
            ),
            "recent_messages": [_mapping(item) for item in self.recent_messages],
            "recent_actions": [_mapping(item) for item in self.recent_actions],
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


@dataclass(frozen=True)
class AgentChatResult:
    request_id: str
    session_id: str
    status: str
    answer: str = ""
    message_id: str = ""
    proposed_actions: tuple[Mapping[str, Any], ...] = ()
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    usage: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "request_id": str(self.request_id or ""),
            "session_id": str(self.session_id or ""),
            "status": str(self.status or ""),
            "answer": str(self.answer or ""),
            "message_id": str(self.message_id or ""),
            "proposed_actions": [
                _mapping(action) for action in self.proposed_actions
            ],
            "diagnostics": _mapping(self.diagnostics),
            "warnings": [str(warning) for warning in self.warnings or ()],
            "usage": _mapping(self.usage),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


@dataclass(frozen=True)
class AgentTimelineEvent:
    id: str
    session_id: str
    kind: str
    surface: str = ""
    competence: str = "agent"
    role_used: str = "agent"
    action_id: str = ""
    message_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": str(self.id or ""),
            "session_id": str(self.session_id or ""),
            "kind": str(self.kind or ""),
            "surface": str(self.surface or ""),
            "competence": str(self.competence or ""),
            "role_used": str(self.role_used or ""),
            "action_id": str(self.action_id or ""),
            "message_id": str(self.message_id or ""),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


@dataclass(frozen=True)
class AgentActionRecord:
    id: str
    session_id: str
    action_kind: str
    status: str
    competence: str = "agent"
    surface: str = ""
    title: str = ""
    summary: str = ""
    message_id: str = ""
    user_message_id: str = ""
    error_code: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": str(self.id or ""),
            "session_id": str(self.session_id or ""),
            "action_kind": str(self.action_kind or ""),
            "status": str(self.status or ""),
            "competence": str(self.competence or ""),
            "surface": str(self.surface or ""),
            "title": str(self.title or ""),
            "summary": str(self.summary or ""),
            "message_id": str(self.message_id or ""),
            "user_message_id": str(self.user_message_id or ""),
            "error_code": str(self.error_code or ""),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


@dataclass(frozen=True)
class AgentArtifactRef:
    """Metadata-only artifact reference rendered by the generic workspace."""

    id: str
    session_id: str
    kind: str = "artifact"
    label: str = ""
    uri: str = ""
    path: str = ""
    source: str = ""
    source_id: str = ""
    action_kind: str = ""
    message_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": str(self.id or ""),
            "session_id": str(self.session_id or ""),
            "kind": str(self.kind or "artifact"),
            "label": str(self.label or ""),
            "uri": str(self.uri or ""),
            "path": str(self.path or ""),
            "source": str(self.source or ""),
            "source_id": str(self.source_id or ""),
            "action_kind": str(self.action_kind or ""),
            "message_id": str(self.message_id or ""),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


@dataclass(frozen=True)
class AgentStoredAttachment:
    """Persisted attachment materialized for agent workspace usage."""

    id: str
    session_id: str
    artifact_id: str = ""
    label: str = ""
    media_kind: str = "artifact"
    status: str = "indexed"
    retention_mode: str = "metadata_only"
    source_path: str = ""
    stored_path: str = ""
    thumbnail_path: str = ""
    uri: str = ""
    mime_type: str = ""
    byte_size: int = 0
    width: int = 0
    height: int = 0
    message_id: str = ""
    action_kind: str = ""
    error_code: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "id": str(self.id or ""),
            "session_id": str(self.session_id or ""),
            "artifact_id": str(self.artifact_id or ""),
            "label": str(self.label or ""),
            "media_kind": str(self.media_kind or "artifact"),
            "status": str(self.status or "indexed"),
            "retention_mode": str(self.retention_mode or "metadata_only"),
            "source_path": str(self.source_path or ""),
            "stored_path": str(self.stored_path or ""),
            "thumbnail_path": str(self.thumbnail_path or ""),
            "uri": str(self.uri or ""),
            "mime_type": str(self.mime_type or ""),
            "byte_size": int(self.byte_size or 0),
            "width": int(self.width or 0),
            "height": int(self.height or 0),
            "message_id": str(self.message_id or ""),
            "action_kind": str(self.action_kind or ""),
            "error_code": str(self.error_code or ""),
            "metadata": dict(self.metadata or {}),
            "created_at": str(self.created_at or ""),
        }


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _attachment_context_dict(
    value: AgentAttachmentContext | Mapping[str, Any],
) -> dict[str, Any]:
    if isinstance(value, AgentAttachmentContext):
        return value.as_dict()
    return _mapping(value)
