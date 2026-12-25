"""Bridge between generic agent chat requests and Screph Code chat."""

from __future__ import annotations

import logging
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from .contracts import AgentChatRequest, AgentChatResult
from ..contracts import AgentContextSnapshot
from screph_process.messages import translate

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str], None]
ShouldStopCallback = Callable[[], bool]


def run_codegen_chat_request(
    request: AgentChatRequest,
    *,
    settings_manager: Any,
    context_override: AgentContextSnapshot | None = None,
    progress_callback: ProgressCallback | None = None,
    should_stop: ShouldStopCallback | None = None,
) -> AgentChatResult:
    (
        CodegenChatRequest,
        CodegenChatHistoryMessage,
        CodegenCurrentFileContext,
        CodegenSelection,
        CodegenUnsavedBufferContext,
        CodegenRuntimeDebugContext,
        CodegenDiagnosticsBundleContext,
        CodegenAttachmentContext,
        build_system_prompt,
        create_chat_backend,
        inspect_agent_runtime_selection,
        normalize_chat_result,
    ) = _load_codegen_primitives()
    bridge_context = _bridge_context(request, context_override=context_override)
    workspace_root = _path_or_none(
        bridge_context.get("workspace_root") or bridge_context.get("output_dir")
    )
    project_json = _path_or_none(bridge_context.get("project_json_path"))
    preferred_backend = str(
        bridge_context.get("preferred_backend") or "openhands"
    ).strip() or "openhands"
    current_folder = str(bridge_context.get("current_folder") or "").strip() or None
    diagnostics = inspect_agent_runtime_selection(
        preferred_backend=preferred_backend,
        settings_manager=settings_manager,
        workspace_root=workspace_root,
    )
    if diagnostics.selected_backend != "openhands":
        message = _runtime_unavailable_message(diagnostics)
        logger.error(
            "agent.codegen.runtime_unavailable request_id=%s reasons=%s missing=%s import_error=%s",
            request.request_id,
            ",".join(tuple(diagnostics.reasons or ())),
            ",".join(tuple(diagnostics.missing_modules or ())),
            diagnostics.import_error,
        )
        return AgentChatResult(
            request_id=request.request_id,
            session_id=request.session_id,
            status="blocked",
            answer=message,
            diagnostics={
                "code": "agent.codegen_runtime_unavailable",
                "chat_request_id": request.request_id,
                "selected_backend": str(diagnostics.selected_backend or ""),
                "requested_backend": str(diagnostics.requested_backend or ""),
                "missing_modules": list(diagnostics.missing_modules or ()),
                "import_error": str(diagnostics.import_error or ""),
                "reasons": list(diagnostics.reasons or ()),
                "source": _request_source(request),
            },
            metadata={"runtime": "CodegenChatBridge"},
            created_at=_now_iso(),
        )
    if progress_callback is not None:
        progress_callback(translate("AgentMessages", "Screph Code готовит chat request."))
    codegen_request = CodegenChatRequest(
        system_prompt=build_system_prompt(),
        user_message=str(request.text or ""),
        mode="agent",
        project_json=project_json,
        output_dir=workspace_root,
        workspace_root=workspace_root,
        current_folder=current_folder,
        history_messages=tuple(
            CodegenChatHistoryMessage(
                role=str(item.get("role") or ""),
                content=str(item.get("content") or ""),
            )
            for item in tuple(request.recent_messages or ())
            if isinstance(item, Mapping)
            and str(item.get("role") or "").strip()
            and str(item.get("content") or "").strip()
        ),
        current_file=_dataclass_or_none(
            CodegenCurrentFileContext,
            bridge_context.get("current_file"),
        ),
        selection=_dataclass_or_none(
            CodegenSelection,
            bridge_context.get("selection"),
        ),
        unsaved_buffer=_dataclass_or_none(
            CodegenUnsavedBufferContext,
            bridge_context.get("unsaved_buffer"),
        ),
        runtime_debug=_dataclass_or_none(
            CodegenRuntimeDebugContext,
            bridge_context.get("runtime_debug"),
        ),
        diagnostics_bundle=_dataclass_or_none(
            CodegenDiagnosticsBundleContext,
            bridge_context.get("diagnostics_bundle"),
        ),
        attachment_contexts=tuple(
            item
            for item in (
                _dataclass_or_none(CodegenAttachmentContext, raw_item)
                for raw_item in list(bridge_context.get("attachment_contexts") or ())
            )
            if item is not None
        ),
        preferred_backend=preferred_backend,
        current_code=str(bridge_context.get("current_code") or ""),
    )
    backend = create_chat_backend(
        project_json=codegen_request.project_json,
        output_dir=codegen_request.output_dir,
        preferred_backend=preferred_backend,
        settings_manager=settings_manager,
    )
    if progress_callback is not None:
        progress_callback(translate("AgentMessages", "Screph Code выполняет задачу."))
    try:
        raw_result = backend.execute_chat(
            request=codegen_request,
            on_progress=progress_callback,
            should_stop=should_stop,
        )
    except Exception as exc:
        logger.exception(
            "agent.codegen.execute_failed request_id=%s",
            request.request_id,
        )
        return AgentChatResult(
            request_id=request.request_id,
            session_id=request.session_id,
            status="failed",
            answer=str(exc),
            diagnostics={
                "code": "agent.codegen_execution_failed",
                "chat_request_id": request.request_id,
                "error": str(exc),
                "source": _request_source(request),
            },
            metadata={"runtime": "CodegenChatBridge"},
            created_at=_now_iso(),
        )
    payload = normalize_chat_result(raw_result)
    return _agent_result_from_codegen_payload(
        request,
        payload,
        diagnostics=diagnostics,
    )


def _agent_result_from_codegen_payload(
    request: AgentChatRequest,
    payload: Mapping[str, Any],
    *,
    diagnostics: Any,
) -> AgentChatResult:
    llm_metrics = (
        dict(payload.get("llm_metrics"))
        if isinstance(payload.get("llm_metrics"), Mapping)
        else {}
    )
    usage = (
        dict(llm_metrics.get("usage"))
        if isinstance(llm_metrics.get("usage"), Mapping)
        else (
            dict(payload.get("usage"))
            if isinstance(payload.get("usage"), Mapping)
            else {}
        )
    )
    success = bool(payload.get("success"))
    text = str(payload.get("text") or "")
    details = str(payload.get("details_full") or payload.get("details") or "")
    if success and text.strip():
        status = "completed"
        code = "agent.codegen_chat_completed"
        answer = text
    elif success:
        status = "failed"
        code = "agent.codegen_empty_response"
        answer = translate("AgentMessages", "Пустой ответ от Screph Code.")
    else:
        status = "failed"
        code = "agent.codegen_chat_failed"
        answer = details or text or translate("AgentMessages", "Screph Code не вернул ответ.")
    return AgentChatResult(
        request_id=request.request_id,
        session_id=request.session_id,
        status=status,
        answer=answer,
        diagnostics={
            "code": code,
            "chat_request_id": request.request_id,
            "source": _request_source(request),
            "runtime_backend": str(
                payload.get("runtime_backend") or diagnostics.selected_backend or ""
            ),
            "selected_backend": str(diagnostics.selected_backend or ""),
            "requested_backend": str(diagnostics.requested_backend or ""),
            "reasons": list(diagnostics.reasons or ()),
            "missing_modules": list(diagnostics.missing_modules or ()),
            "import_error": str(diagnostics.import_error or ""),
            "context_mode": str(payload.get("context_mode") or ""),
        },
        usage=usage,
        metadata={
            "runtime": "CodegenChatBridge",
            "bridge": "CodegenChatRequest",
            "llm_metrics": llm_metrics,
            "timeline": list(payload.get("timeline") or []),
            "steps": list(payload.get("steps") or []),
            "context_mode": str(payload.get("context_mode") or ""),
            "context_chips": list(payload.get("context_chips") or []),
            "prompt_chips": list(payload.get("prompt_chips") or []),
        },
        created_at=_now_iso(),
    )


def _bridge_context(
    request: AgentChatRequest,
    *,
    context_override: AgentContextSnapshot | None = None,
) -> dict[str, Any]:
    snapshot = _mapping(request.context_snapshot)
    payload = _mapping(snapshot.get("payload"))
    request_metadata = _mapping(request.metadata)
    payload_metadata = _mapping(payload.get("metadata"))
    override_metadata = (
        dict(context_override.metadata)
        if context_override is not None and isinstance(context_override.metadata, Mapping)
        else {}
    )
    codegen_payload = _mapping(payload_metadata.get("codegen"))
    codegen_request = _mapping(request_metadata.get("codegen"))
    codegen_override = _mapping(override_metadata.get("codegen"))
    merged = {
        **payload_metadata,
        **override_metadata,
        **codegen_payload,
        **codegen_override,
        **codegen_request,
    }
    attachment_contexts = _coerce_attachment_contexts(
        merged=merged,
        request=request,
    )
    project_path = str(payload.get("project_path") or "").strip()
    project_json_path = _first_text(
        merged.get("project_json_path"),
        merged.get("project_json"),
        payload.get("project_json_path"),
        project_path if project_path else None,
    )
    workspace_root = _first_text(
        merged.get("workspace_root"),
        merged.get("output_dir"),
        merged.get("workspace"),
        payload.get("workspace_root"),
        payload.get("output_dir"),
        Path(project_path).parent if project_path else None,
    )
    unsaved_buffer = _mapping(merged.get("unsaved_buffer"))
    return {
        "project_json_path": project_json_path,
        "workspace_root": workspace_root,
        "output_dir": workspace_root,
        "current_folder": _first_text(
            merged.get("current_folder"),
            workspace_root,
        ),
        "preferred_backend": _first_text(
            merged.get("preferred_backend"),
            "openhands",
        ),
        "current_file": _mapping(merged.get("current_file")),
        "selection": _mapping(merged.get("selection")),
        "unsaved_buffer": unsaved_buffer,
        "runtime_debug": _mapping(merged.get("runtime_debug")),
        "diagnostics_bundle": _mapping(merged.get("diagnostics_bundle")),
        "attachment_contexts": attachment_contexts,
        "current_code": _first_string_value(
            merged.get("current_code"),
            unsaved_buffer.get("current_text"),
        ),
    }


def _coerce_attachment_contexts(
    *,
    merged: Mapping[str, Any],
    request: AgentChatRequest,
) -> list[dict[str, Any]]:
    explicit = merged.get("attachment_contexts")
    if isinstance(explicit, list):
        return [
            dict(item)
            for item in explicit
            if isinstance(item, Mapping)
        ]
    contexts: list[dict[str, Any]] = []
    attachment_context = getattr(request, "attachment_context", None)
    attachment_payload = (
        attachment_context.as_dict()
        if hasattr(attachment_context, "as_dict")
        else (
            dict(attachment_context)
            if isinstance(attachment_context, Mapping)
            else {}
        )
    )
    for raw_item in list(attachment_payload.get("artifact_refs") or ()):
        if isinstance(raw_item, Mapping):
            item = dict(raw_item)
        else:
            continue
        metadata = _mapping(item.get("metadata"))
        path = _first_text(item.get("path"), metadata.get("path"))
        if not path:
            continue
        contexts.append(
            {
                "path": path,
                "name": _first_text(
                    item.get("label"),
                    metadata.get("name"),
                    Path(path).name,
                ),
                "relative_path": _first_text(metadata.get("relative_path")),
                "exists_on_disk": metadata.get("exists_on_disk"),
                "is_text": metadata.get("is_text"),
                "size_bytes": metadata.get("size_bytes"),
                "stale": bool(metadata.get("stale")),
                "preview_text": _first_text(metadata.get("preview_text")),
                "workspace_access_path": _first_text(
                    metadata.get("workspace_access_path")
                ),
                "access_mode": _first_text(metadata.get("access_mode")),
            }
        )
    return contexts


def _dataclass_or_none(cls: type[Any], payload: Mapping[str, Any] | Any) -> Any | None:
    mapping = _mapping(payload)
    if not mapping:
        return None
    field_names = set(getattr(cls, "__dataclass_fields__", {}).keys())
    if not field_names:
        return None
    values = {key: mapping.get(key) for key in field_names if key in mapping}
    if not values:
        return None
    return cls(**values)


def _runtime_unavailable_message(diagnostics: Any) -> str:
    details = [translate("AgentMessages", "Screph Code runtime недоступен.")]
    missing_modules = [str(item) for item in tuple(diagnostics.missing_modules or ())]
    if missing_modules:
        details.append("Missing modules: " + ", ".join(missing_modules))
    import_error = str(diagnostics.import_error or "").strip()
    if import_error:
        details.append("Import error: " + import_error)
    return " ".join(details)


def _request_source(request: AgentChatRequest) -> str:
    invocation = _mapping(request.invocation_context)
    return str(invocation.get("surface") or invocation.get("source") or "workspace")


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        serialized = asdict(value)
        if isinstance(serialized, dict):
            return dict(serialized)
    return {}


def _path_or_none(value: Any) -> Path | None:
    text = _first_text(value)
    if not text:
        return None
    try:
        return Path(text)
    except Exception:
        return None


def _first_text(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _first_string_value(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value)
        if text.strip():
            return text
    return ""


def _load_codegen_primitives() -> tuple[Any, ...]:
    from ide_interaction.codegen.agent_core import (
        CodegenAttachmentContext,
        CodegenChatHistoryMessage,
        CodegenChatRequest,
        CodegenCurrentFileContext,
        CodegenDiagnosticsBundleContext,
        CodegenRuntimeDebugContext,
        CodegenSelection,
        CodegenUnsavedBufferContext,
        create_chat_backend,
        inspect_agent_runtime_selection,
        normalize_chat_result,
    )
    from ide_interaction.codegen.gui.chat import build_system_prompt

    return (
        CodegenChatRequest,
        CodegenChatHistoryMessage,
        CodegenCurrentFileContext,
        CodegenSelection,
        CodegenUnsavedBufferContext,
        CodegenRuntimeDebugContext,
        CodegenDiagnosticsBundleContext,
        CodegenAttachmentContext,
        build_system_prompt,
        create_chat_backend,
        inspect_agent_runtime_selection,
        normalize_chat_result,
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
