"""Deterministic voice tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.voice import (
    _looks_like_voice_open_llm_settings_task,
    _looks_like_voice_open_workspace_task,
    _looks_like_voice_state_task,
    _mentions_voice_helper,
)
from screph_process.messages import translate


def route_task(
    runtime: TaskActionPort,
    text: str,
    *,
    source: str,
    context=None,
) -> AgentResponse | None:
    context_competence = str(getattr(context, "competence", "") or "").strip()
    context_source = str(getattr(context, "source", "") or "").strip()
    routing_keys = {
        str(source or "").strip().lower(),
        context_source.lower(),
        context_competence.lower(),
    }
    normalized = _normalize_task_text(text)
    if "voice" not in routing_keys and not _mentions_voice_helper(normalized):
        return None
    if _looks_like_voice_open_llm_settings_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="voice.open_llm_settings", context=context),
            source=source,
            code="agent.voice.open_llm_settings_suggested",
            human_summary=translate(
                "AgentMessages",
                "Открыть настройки модели по умолчанию для агента.",
            ),
        )
    if _looks_like_voice_open_workspace_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="voice.open_agent_workspace",
                input_payload={"text": text},
                context=context,
            ),
            source=source,
            code="agent.voice.open_agent_workspace_suggested",
            human_summary=translate("AgentMessages", "Открыть agent workspace для voice command."),
        )
    if _looks_like_voice_state_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="voice.explain_state", context=context)
        )
        return AgentResponse(
            answer=result.message or "Voice state is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics={
                "code": "agent.voice.explain_state",
                "source": source,
                "action_kind": result.kind,
                "status": result.status.value,
                "error_code": result.error_code,
            },
        )
    return None
