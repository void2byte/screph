"""Deterministic codegen tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.codegen import (
    _build_codegen_handoff_context,
    _build_codegen_open_workspace_payload,
    _build_codegen_review_payload_from_context,
    _looks_like_codegen_explain_task,
    _looks_like_codegen_list_sessions_task,
    _looks_like_codegen_open_workspace_task,
    _looks_like_codegen_prepare_task,
    _looks_like_codegen_review_task,
    _looks_like_codegen_send_task,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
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
    if not ({"codegen", "screph_code"} & routing_keys):
        return None
    normalized = _normalize_task_text(text)
    if _looks_like_codegen_review_task(normalized):
        review_payload = _build_codegen_review_payload_from_context(context)
        if not review_payload:
            return AgentResponse(
                answer=translate(
                    "AgentMessages",
                    "Для review Screph Code результата нужен payload с "
                    "text/details/status или structured result.",
                ),
                diagnostics={
                    "code": "agent.codegen.review_result_suggested",
                    "source": source,
                    "action_kind": "codegen.review_result",
                    "status": "failed",
                    "error_code": "agent.codegen.review_context_missing",
                },
            )
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="codegen.review_result",
                input_payload=review_payload,
                context=context,
            ),
            source=source,
            code="agent.codegen.review_result_suggested",
            human_summary=translate("AgentMessages", "Проверить последний результат Screph Code."),
        )
    if _looks_like_codegen_list_sessions_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="codegen.list_sessions", context=context)
        )
        diagnostics = {
            "code": "agent.codegen.list_sessions",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Screph Code sessions summary is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_codegen_open_workspace_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="codegen.open_workspace",
                input_payload=_build_codegen_open_workspace_payload(context),
                context=context,
            ),
            source=source,
            code="agent.codegen.open_workspace_suggested",
            human_summary=translate("AgentMessages", "Открыть workspace в Screph Code."),
        )
    handoff_context = _build_codegen_handoff_context(text, context)
    if handoff_context is None:
        return AgentResponse(
            answer="Codegen context does not provide project path for handoff.",
            diagnostics={
                "code": "agent.codegen.context_missing",
                "source": source,
            },
        )
    if _looks_like_codegen_explain_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="codegen.explain_handoff",
                input_payload={"context": handoff_context},
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.codegen.explain_handoff",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Codegen handoff explanation is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_codegen_prepare_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="codegen.prepare_context",
                input_payload={"context": handoff_context},
                context=context,
            ),
            source=source,
            code="agent.codegen.prepare_context_suggested",
            human_summary=translate("AgentMessages", "Подготовить handoff context для Screph Code."),
        )
    if _looks_like_codegen_send_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="codegen.send_context",
                input_payload={"context": handoff_context},
                context=context,
            ),
            source=source,
            code="agent.codegen.send_context_suggested",
            human_summary=translate("AgentMessages", "Передать контекст в Screph Code."),
        )
    return None
