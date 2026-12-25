"""Deterministic llm diagnostics tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.llm_diagnostics import (
    _looks_like_llm_network_access_task,
    _looks_like_llm_profile_task,
    _looks_like_llm_readiness_task,
    _looks_like_llm_roles_task,
    _looks_like_llm_usage_task,
    _parse_llm_open_action,
    _parse_llm_role,
)
from screph_process.messages import translate


def route_task(
    runtime: TaskActionPort,
    text: str,
    *,
    source: str,
    context=None,
) -> AgentResponse | None:
    normalized = _normalize_task_text(text)
    if _looks_like_llm_network_access_task(normalized):
        role = _parse_llm_role(normalized)
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="llm.start_access_check",
                input_payload={"role": role},
                context=context,
            ),
            source=source,
            code="agent.llm.start_access_check_suggested",
            human_summary=translate(
                "AgentMessages",
                "Запустить сетевую проверку LLM role={role}.",
            ).format(role=role),
        )
    open_action_kind = _parse_llm_open_action(normalized)
    if open_action_kind:
        role = _parse_llm_role(normalized)
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind=open_action_kind,
                input_payload={"role": role},
                context=context,
            ),
            source=source,
            code=f"agent.{open_action_kind}_suggested",
            human_summary=translate(
                "AgentMessages",
                "Открыть подключения к моделям для назначения {role}.",
            ).format(role=role),
        )
    action_kind = ""
    if _looks_like_llm_usage_task(normalized):
        action_kind = "llm.summarize_usage"
    elif _looks_like_llm_roles_task(normalized):
        action_kind = "llm.explain_role_selection"
    elif _looks_like_llm_readiness_task(normalized):
        action_kind = "llm.check_agent_readiness"
    elif _looks_like_llm_profile_task(normalized):
        action_kind = "llm.explain_selected_profile"
    if not action_kind:
        return None
    role = _parse_llm_role(normalized)
    result = runtime.preview_action(
        ActionRequest(
            kind=action_kind,
            input_payload={"role": role} if role else {},
            context=context,
        )
    )
    return AgentResponse(
        answer=result.message or "LLM diagnostics are unavailable.",
        warnings=tuple(result.warnings or ()),
        diagnostics={
            "code": f"agent.{action_kind}",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
            "role": role or "agent",
        },
    )
