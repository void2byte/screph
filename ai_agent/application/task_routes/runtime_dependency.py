"""Deterministic runtime dependency tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.runtime_dependency import (
    _looks_like_runtime_dependency_clear_cache_task,
    _looks_like_runtime_dependency_download_external_task,
    _looks_like_runtime_dependency_open_cache_task,
    _looks_like_runtime_dependency_open_log_task,
    _looks_like_runtime_dependency_open_settings_task,
    _looks_like_runtime_dependency_plan_task,
    _looks_like_runtime_dependency_remove_local_task,
    _looks_like_runtime_dependency_repair_task,
    _looks_like_runtime_dependency_status_task,
    _looks_like_runtime_dependency_use_downloaded_task,
    _looks_like_runtime_dependency_verify_external_pack_task,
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
    if not (
        {"runtime_dependency", "runtime_dependencies", "dependencies"} & routing_keys
    ):
        return None
    normalized = _normalize_task_text(text)
    component_id = str(
        getattr(context, "metadata", {}).get("component_id") or ""
    ).strip()
    explain_payload = {"component_id": component_id} if component_id else {}
    if _looks_like_runtime_dependency_status_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="runtime_dependency.explain_status",
                input_payload=explain_payload,
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.runtime_dependency.explain_status",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Runtime dependency status is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_runtime_dependency_plan_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind=(
                    "dependencies.explain_runtime_plan"
                    if "dependencies" in routing_keys
                    else "runtime_dependency.explain_runtime_plan"
                ),
                input_payload=explain_payload,
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.runtime_dependency.explain_runtime_plan",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Runtime dependency plan is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_runtime_dependency_open_log_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind=(
                    "dependencies.open_log_path"
                    if "dependencies" in routing_keys
                    else "runtime_dependency.open_log_path"
                ),
                input_payload=explain_payload,
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.open_log_path_suggested",
            human_summary=translate("AgentMessages", "Открыть runtime dependency log path."),
        )
    if _looks_like_runtime_dependency_verify_external_pack_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="dependencies.verify_external_pack",
                input_payload={"component_id": component_id or "ml.runtime"},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.verify_external_pack_suggested",
            human_summary=translate("AgentMessages", "Проверить выбранный external runtime pack."),
        )
    if _looks_like_runtime_dependency_use_downloaded_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.use_downloaded_pack",
                input_payload={"component_id": component_id or "ml.runtime"},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.use_downloaded_pack_suggested",
            human_summary=translate(
                "AgentMessages",
                "Использовать последний скачанный runtime pack.",
            ),
        )
    if _looks_like_runtime_dependency_repair_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.repair",
                input_payload={"component_id": component_id} if component_id else {},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.repair_suggested",
            human_summary=translate("AgentMessages", "Починить локальную runtime dependency."),
        )
    if _looks_like_runtime_dependency_remove_local_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.remove_local",
                input_payload={"component_id": component_id} if component_id else {},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.remove_local_suggested",
            human_summary=translate("AgentMessages", "Удалить локальную runtime dependency."),
        )
    if _looks_like_runtime_dependency_download_external_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.download_external_pack",
                input_payload={"component_id": component_id or "ml.runtime"},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.download_external_pack_suggested",
            human_summary=translate("AgentMessages", "Скачать внешний runtime pack."),
        )
    if _looks_like_runtime_dependency_clear_cache_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.clear_download_cache",
                input_payload={"component_id": component_id or "ml.runtime"},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.clear_download_cache_suggested",
            human_summary=translate("AgentMessages", "Очистить cache скачанных runtime pack."),
        )
    if _looks_like_runtime_dependency_open_cache_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.open_download_cache",
                input_payload={"component_id": component_id or "ml.runtime"},
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.open_download_cache_suggested",
            human_summary=translate("AgentMessages", "Открыть cache скачанных runtime pack."),
        )
    if _looks_like_runtime_dependency_open_settings_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="runtime_dependency.open_settings",
                input_payload=explain_payload,
                context=context,
            ),
            source=source,
            code="agent.runtime_dependency.open_settings_suggested",
            human_summary=translate("AgentMessages", "Открыть настройки runtime dependency."),
        )
    return None
