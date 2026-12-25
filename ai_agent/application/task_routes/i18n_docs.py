"""Deterministic i18n docs tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.i18n_docs import (
    _looks_like_docs_current_page_task,
    _looks_like_i18n_docs_open_doc_task,
    _looks_like_language_explain_task,
    _looks_like_open_language_settings_task,
    _parse_docs_page_target,
    _parse_docs_search_query,
    _parse_docs_summary_doc_id,
    _parse_i18n_untranslated_query,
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
    if not ({"docs", "i18n", "i18n_docs", "crash_support"} & routing_keys):
        return None
    normalized = _normalize_task_text(text)
    if _looks_like_language_explain_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="i18n.explain_language_state", context=context)
        )
        diagnostics = {
            "code": "agent.i18n.explain_language_state",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Language state is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    untranslated_query = _parse_i18n_untranslated_query(normalized)
    if untranslated_query:
        result = runtime.preview_action(
            ActionRequest(
                kind="i18n.explain_untranslated_text",
                input_payload={"query": untranslated_query},
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.i18n.explain_untranslated_text",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Untranslated text explanation is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    if _looks_like_docs_current_page_task(normalized):
        result = runtime.preview_action(
            ActionRequest(kind="docs.explain_current_page", context=context)
        )
        diagnostics = {
            "code": "agent.docs.explain_current_page",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Current documentation page is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    summarize_doc_id = _parse_docs_summary_doc_id(normalized)
    if summarize_doc_id:
        result = runtime.preview_action(
            ActionRequest(
                kind="docs.summarize_page",
                input_payload={"doc_id": summarize_doc_id},
                context=context,
            )
        )
        diagnostics = {
            "code": "agent.docs.summarize_page",
            "source": source,
            "action_kind": result.kind,
            "status": result.status.value,
            "error_code": result.error_code,
        }
        return AgentResponse(
            answer=result.message or "Documentation summary is unavailable.",
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    docs_query = _parse_docs_search_query(normalized)
    if docs_query:
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="docs.search",
                input_payload={"query": docs_query},
                context=context,
            ),
            source=source,
            code="agent.docs.search_suggested",
            human_summary=translate(
                "AgentMessages",
                "Поиск по документации: {docs_query}",
            ).format(docs_query=docs_query),
        )
    doc_page = _parse_docs_page_target(normalized)
    if doc_page and _looks_like_i18n_docs_open_doc_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="i18n_docs.open_doc",
                input_payload={"doc_id": doc_page},
                context=context,
            ),
            source=source,
            code="agent.i18n_docs.open_doc_suggested",
            human_summary=translate(
                "AgentMessages",
                "Открыть встроенную документацию: {doc_page}",
            ).format(doc_page=doc_page),
        )
    if doc_page:
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="docs.open_page",
                input_payload={"doc_id": doc_page},
                context=context,
            ),
            source=source,
            code="agent.docs.open_page_suggested",
            human_summary=translate(
                "AgentMessages",
                "Открыть страницу документации: {doc_page}",
            ).format(doc_page=doc_page),
        )
    if _looks_like_open_language_settings_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(kind="settings.open_language_page", context=context),
            source=source,
            code="agent.i18n.open_language_settings_suggested",
            human_summary=translate("AgentMessages", "Открыть страницу настроек языка."),
        )
    return None
