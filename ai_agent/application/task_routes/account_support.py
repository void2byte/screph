"""Deterministic account support tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.account_support import (
    _looks_like_account_auth_error_task,
    _looks_like_account_open_task,
    _looks_like_account_state_task,
    _looks_like_crash_open_folder_task,
    _looks_like_crash_report_task,
    _looks_like_support_open_chat_task,
    _looks_like_support_prepare_bundle_task,
    _looks_like_support_requirements_task,
    _looks_like_updates_check_task,
    _looks_like_updates_open_settings_task,
    _looks_like_updates_status_task,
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
    if not ({"account", "updates", "support", "crash", "crash_support"} & routing_keys):
        return None
    normalized = _normalize_task_text(text)
    if _looks_like_account_state_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="account.explain_state", context=context)
        )
        diagnostics = {
            "code": "agent.account.explain_state",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Account state is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_account_auth_error_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="account.explain_auth_error", context=context)
        )
        diagnostics = {
            "code": "agent.account.explain_auth_error",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Account auth error is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_account_open_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="account.open_page", context=context),
            source=source,
            code="agent.account.open_page_suggested",
            human_summary=translate("AgentMessages", "Открыть страницу аккаунта."),
        )
    if _looks_like_updates_check_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="updates.explain_check_result",
                input_payload={"run_check": True},
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.updates.explain_check_result",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
            "run_check": True,
        }
        return AgentResponse(
            answer=result.message or "Update check result is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_updates_status_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="updates.explain_check_result", context=context)
        )
        diagnostics = {
            "code": "agent.updates.explain_state",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
            "run_check": False,
        }
        return AgentResponse(
            answer=result.message or "Update state is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_updates_open_settings_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="updates.open_settings", context=context),
            source=source,
            code="agent.updates.open_settings_suggested",
            human_summary=translate("AgentMessages", "Открыть настройки обновлений."),
        )
    if _looks_like_crash_open_folder_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="crash.open_report_folder", context=context),
            source=source,
            code="agent.crash.open_report_folder_suggested",
            human_summary=translate("AgentMessages", "Открыть папку последнего crash report."),
        )
    if _looks_like_crash_report_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="crash.explain_latest_report", context=context)
        )
        diagnostics = {
            "code": "agent.crash.explain_latest_report",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Crash report is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_support_prepare_bundle_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="support.prepare_diagnostics_bundle", context=context),
            source=source,
            code="agent.support.prepare_diagnostics_bundle_suggested",
            human_summary=translate("AgentMessages", "Подготовить локальный diagnostics bundle."),
        )
    if _looks_like_support_requirements_task(normalized):
        result = runtime.preview_action(
            ActionRequest(
                kind="support.explain_local_bundle_requirements", context=context
            )
        )
        diagnostics = {
            "code": "agent.support.explain_local_bundle_requirements",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Support bundle requirements are unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_support_open_chat_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="support.open_chat", context=context),
            source=source,
            code="agent.support.open_chat_suggested",
            human_summary=translate("AgentMessages", "Открыть страницу поддержки."),
        )
    return None
