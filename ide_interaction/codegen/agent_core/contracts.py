from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, Mapping


CodegenToolPolicy = Literal["read_only", "edit", "full"]
CODEGEN_TOOL_POLICIES: frozenset[str] = frozenset({"read_only", "edit", "full"})


@dataclass(frozen=True)
class CodegenChatHistoryMessage:
    role: str
    content: str

    def as_dict(self) -> dict[str, str]:
        return {
            "role": str(self.role or ""),
            "content": str(self.content or ""),
        }


@dataclass(frozen=True)
class CodegenActiveDocument:
    document_id: str | None = None
    file_path: str | None = None
    uri: str | None = None
    language: str | None = None
    dirty: bool | None = None


@dataclass(frozen=True)
class CodegenOpenDocumentContext:
    document_id: str
    file_path: str | None = None
    uri: str | None = None
    language: str | None = None
    dirty: bool = False
    active: bool = False
    current_text: str = ""
    saved_text: str = ""
    workspace_access_path: str | None = None
    access_mode: str | None = None


@dataclass(frozen=True)
class CodegenSelection:
    start: int | None = None
    end: int | None = None
    selected_text: str = ""


@dataclass(frozen=True)
class CodegenCurrentFileContext:
    file_path: str | None = None
    uri: str | None = None
    language: str | None = None
    exists_on_disk: bool | None = None


@dataclass(frozen=True)
class CodegenUnsavedBufferContext:
    document_id: str | None = None
    file_path: str | None = None
    dirty: bool = False
    current_text: str = ""
    saved_text: str = ""
    workspace_access_path: str | None = None
    access_mode: str | None = None


@dataclass(frozen=True)
class CodegenRuntimeDebugContext:
    runner_id: str | None = None
    display_name: str | None = None
    script_path: str | None = None
    log_path: str | None = None
    is_running: bool | None = None
    state: str | None = None
    current_step: str | None = None
    last_warning: str | None = None
    last_error: str | None = None
    error_count: int = 0
    duration_s: float = 0.0
    log_tail: str = ""


@dataclass(frozen=True)
class CodegenDiagnosticsBundleContext:
    bundle_dir: str | None = None
    bundle_name: str | None = None
    created_at: str | None = None
    script_path: str | None = None
    log_path: str | None = None
    state: str | None = None
    current_step: str | None = None
    last_error: str | None = None
    summary_text: str = ""
    files: tuple[str, ...] = ()


@dataclass(frozen=True)
class CodegenAttachmentContext:
    path: str
    name: str = ""
    relative_path: str | None = None
    exists_on_disk: bool | None = None
    is_text: bool | None = None
    size_bytes: int | None = None
    stale: bool = False
    preview_text: str = ""
    workspace_access_path: str | None = None
    access_mode: str | None = None
    expected_sha256: str | None = None


@dataclass(frozen=True)
class CodegenChatRequest:
    system_prompt: str
    user_message: str
    mode: str = "agent"
    project_json: Path | None = None
    output_dir: Path | None = None
    workspace_root: Path | None = None
    current_folder: str | None = None
    history_messages: tuple[CodegenChatHistoryMessage, ...] = ()
    active_document: CodegenActiveDocument | None = None
    open_documents: tuple[CodegenOpenDocumentContext, ...] = ()
    current_file: CodegenCurrentFileContext | None = None
    selection: CodegenSelection | None = None
    unsaved_buffer: CodegenUnsavedBufferContext | None = None
    runtime_debug: CodegenRuntimeDebugContext | None = None
    diagnostics_bundle: CodegenDiagnosticsBundleContext | None = None
    attachment_paths: tuple[Path, ...] = ()
    attachment_contexts: tuple[CodegenAttachmentContext, ...] = ()
    project_handoff: Mapping[str, Any] = field(default_factory=dict)
    handoff_control_store_path: Path | None = None
    context_source: str = "structured_openhands"
    preferred_backend: str = "openhands"
    selected_profile_id: str = ""
    selected_model_id: str = ""
    selected_skill_paths: tuple[str, ...] = ()
    tool_policy: CodegenToolPolicy = "edit"
    terminal_access_approved: bool = False
    permission_mode: str = "full_access"
    handoff_command_grant: object | None = field(default=None, repr=False, compare=False)
    current_code: str = ""
    session_id: str = ""
    conversation_id: str = ""
    persistence_dir: Path | None = None
    action_request_store_path: Path | None = None
    turn_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Explicit caller-owned recording, never ambient prompt/credential logging.
    native_capture_sink: Callable[[dict[str, Any]], None] | None = field(
        default=None, repr=False, compare=False)

    def __post_init__(self):
        from runtime.agent_hosts.codex.permission_policy import permission_policy_for_mode
        permission_policy_for_mode(self.permission_mode)


@dataclass(frozen=True)
class CodegenChatResult:
    success: bool
    text: str = ""
    details: str = ""
    details_full: str = ""
    profile_id: str = ""
    profile_label: str = ""
    provider: str = ""
    model: str = ""
    model_canonical_name: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    cost: dict[str, Any] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    runtime_backend: str = ""
    context_mode: str = ""
    context_chips: tuple[str, ...] = ()
    prompt_chips: tuple[str, ...] = ()
    llm_metrics: dict[str, Any] = field(default_factory=dict)
    request_id: str = ""
    handoff_delivery_id: str = ""
    workspace_changes: list[dict[str, Any]] = field(default_factory=list)
    recovery: dict[str, Any] = field(default_factory=dict)
    conversation_id: str = ""
    pending_action_requests: list[dict[str, Any]] = field(default_factory=list)

    def as_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        if not payload.get("llm_metrics"):
            payload["llm_metrics"] = {
                "profile_id": str(self.profile_id or ""),
                "profile_label": str(self.profile_label or ""),
                "provider": str(self.provider or ""),
                "model": str(self.model or ""),
                "model_canonical_name": str(self.model_canonical_name or ""),
                "usage": dict(self.usage or {}),
                "cost": dict(self.cost or {}),
            }
        payload["context_chips"] = list(self.context_chips or ())
        payload["prompt_chips"] = list(self.prompt_chips or ())
        return payload


def normalize_chat_result(result: CodegenChatResult | Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(result, CodegenChatResult):
        return result.as_payload()
    if isinstance(result, Mapping):
        payload = dict(result)
    else:
        payload = {}
    payload.pop("patches", None)
    if "context_chips" in payload and not isinstance(payload.get("context_chips"), list):
        payload["context_chips"] = list(payload.get("context_chips") or ())
    if "prompt_chips" in payload and not isinstance(payload.get("prompt_chips"), list):
        payload["prompt_chips"] = list(payload.get("prompt_chips") or ())
    if not isinstance(payload.get("llm_metrics"), dict):
        payload["llm_metrics"] = {
            "profile_id": str(payload.get("profile_id") or ""),
            "profile_label": str(payload.get("profile_label") or ""),
            "provider": str(payload.get("provider") or ""),
            "model": str(payload.get("model") or ""),
            "model_canonical_name": str(payload.get("model_canonical_name") or ""),
            "usage": payload.get("usage") if isinstance(payload.get("usage"), dict) else {},
            "cost": payload.get("cost") if isinstance(payload.get("cost"), dict) else {},
        }
    return payload
