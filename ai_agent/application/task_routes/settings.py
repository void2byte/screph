"""Deterministic settings tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.settings import (
    _looks_like_settings_current_page_task,
    _looks_like_settings_issue_task,
    _looks_like_settings_registry_task,
    _parse_setting_key,
    _parse_settings_assignment,
    _parse_settings_open_target,
    _parse_settings_reset_key,
    _parse_settings_search_query,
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
    if not ({"settings", "settings_dependencies", "gui"} & routing_keys):
        return None
    normalized = _normalize_task_text(text)
    reset_key = _parse_settings_reset_key(normalized)
    if reset_key:
        observed = runtime.preview_action(ActionRequest(kind="settings.read_value", input_payload={"key": reset_key}, context=context))
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="settings.reset_value_to_default",
                input_payload={"key": reset_key, "expected_revision": observed.preview_payload.get("revision", "")},
                context=context,
            ),
            source=source,
            code="agent.settings.reset_value_to_default_suggested",
            human_summary=translate(
                "AgentMessages",
                "Сбросить настройку {reset_key} к default.",
            ).format(reset_key=reset_key),
        )
    assignment = _parse_settings_assignment(text)
    if assignment is not None:
        key, value = assignment
        observed = runtime.preview_action(ActionRequest(kind="settings.read_value", input_payload={"key": key}, context=context))
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="settings.set_non_secret_value",
                input_payload={"key": key, "value": value, "expected_revision": observed.preview_payload.get("revision", "")},
                context=context,
            ),
            source=source,
            code="agent.settings.set_non_secret_value_suggested",
            human_summary=translate("AgentMessages", "Изменить настройку {key}.").format(key=key),
        )
    if _looks_like_settings_registry_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="settings.explain_registry", context=context)
        )
        diagnostics = {
            "code": "agent.settings.explain_registry",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Settings registry is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_settings_current_page_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="gui.explain_current_page", context=context)
        )
        diagnostics = {
            "code": "agent.settings.current_page",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Current settings page is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    search_query = _parse_settings_search_query(normalized)
    if search_query:
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="settings.search_pages",
                input_payload={"query": search_query},
                context=context,
            ),
            source=source,
            code="agent.settings.search_pages_suggested",
            human_summary=translate(
                "AgentMessages",
                "Поиск по настройкам: {search_query}",
            ).format(search_query=search_query),
        )
    setting_key = _parse_setting_key(normalized)
    if setting_key:
        result = runtime.preview_action(
            ActionRequest(
                kind="settings.explain_key",
                input_payload={"key": setting_key},
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.settings.explain_key",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or f"Settings key {setting_key}",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    open_target = _parse_settings_open_target(normalized)
    if open_target:
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="settings.open_page",
                input_payload={"page": open_target},
                context=context,
            ),
            source=source,
            code="agent.settings.open_page_suggested",
            human_summary=translate(
                "AgentMessages",
                "Открыть settings page: {open_target}",
            ).format(open_target=open_target),
        )
    if _looks_like_settings_issue_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="settings.explain_issue", context=context)
        )
        diagnostics = {
            "code": "agent.settings.explain_issue",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Settings issues summary is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    return None
