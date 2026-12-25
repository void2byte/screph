"""Deterministic automation tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.automation import (
    _build_automation_context_payload,
    _looks_like_automation_coordinate_contract_task,
    _looks_like_automation_create_script_draft_task,
    _looks_like_automation_evt_trace_task,
    _looks_like_automation_execution_readiness_task,
    _looks_like_automation_export_repro_context_task,
    _looks_like_automation_input_backend_task,
    _looks_like_automation_open_manager_task,
    _looks_like_automation_prepare_recorded_replay_task,
    _looks_like_automation_project_readiness_task,
    _looks_like_automation_run_replay_task,
    _looks_like_automation_test_input_device_task,
    _looks_like_automation_validate_task,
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
    if not ({"automation", "automation_runtime"} & routing_keys):
        return None
    normalized = _normalize_task_text(text)
    if _looks_like_automation_test_input_device_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.test_input_device",
                context=context,
            ),
            source=source,
            code="agent.automation.test_input_device_suggested",
            human_summary=translate(
                "AgentMessages",
                "Проверить готовность input device для automation.",
            ),
        )
    if _looks_like_automation_input_backend_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="automation.explain_input_backend",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.automation.explain_input_backend",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Automation input backend status is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_automation_evt_trace_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="automation.summarize_evt_trace",
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.automation.summarize_evt_trace",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Automation EVT trace summary is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    automation_payload = _build_automation_context_payload(context)
    if automation_payload is None:
        return AgentResponse(
            answer="Automation context does not provide project or script path.",
            diagnostics={
                "code": "agent.automation.context_missing",
                "source": source,
            },
        )
    project_payload = {key: automation_payload[key] for key in ("project_path", "script_path")
                       if key in automation_payload}
    if _looks_like_automation_execution_readiness_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="automation.explain_execution_readiness",
                input_payload=project_payload,
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.automation.explain_execution_readiness",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Automation execution readiness is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_automation_coordinate_contract_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="automation.explain_coordinate_contract",
                input_payload=project_payload,
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.automation.explain_coordinate_contract",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Automation coordinate contract is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_automation_create_script_draft_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.create_script_draft",
                input_payload=automation_payload,
                context=context,
            ),
            source=source,
            code="agent.automation.create_script_draft_suggested",
            human_summary=translate("AgentMessages", "Подготовить automation script draft."),
        )
    if _looks_like_automation_prepare_recorded_replay_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.prepare_recorded_replay",
                input_payload=automation_payload,
                context=context,
            ),
            source=source,
            code="agent.automation.prepare_recorded_replay_suggested",
            human_summary=translate("AgentMessages", "Подготовить recorded replay для automation."),
        )
    if _looks_like_automation_export_repro_context_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.export_repro_context",
                input_payload=automation_payload,
                context=context,
            ),
            source=source,
            code="agent.automation.export_repro_context_suggested",
            human_summary=translate("AgentMessages", "Подготовить automation repro context bundle."),
        )
    if _looks_like_automation_run_replay_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.run_replay",
                input_payload=automation_payload,
                context=context,
            ),
            source=source,
            code="agent.automation.run_replay_suggested",
            human_summary=translate("AgentMessages", "Запустить automation replay."),
        )
    if _looks_like_automation_project_readiness_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="automation.explain_project_readiness",
                input_payload=project_payload,
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.automation.explain_project_readiness",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Automation project readiness is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_automation_validate_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="automation.validate_project",
                input_payload=project_payload,
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.automation.validate_project",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Automation project validation is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_automation_open_manager_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="automation.open_manager_with_project",
                input_payload=project_payload,
                context=context,
            ),
            source=source,
            code="agent.automation.open_manager_with_project_suggested",
            human_summary=translate(
                "AgentMessages",
                "Открыть Automation Manager для текущего проекта.",
            ),
        )
    return None
