"""Dispatch domain tasks without owning application state or UI controllers."""

from __future__ import annotations

from ai_agent.contracts import AgentResponse
from ai_agent.application.task_responses import (
    _attach_voice_semantic_text,
    _resolve_voice_delegated_routing,
)
from ..ports import TaskActionPort
from .voice import route_task as route_voice
from .project_data import route_task as route_project_data
from .tree_module import route_task as route_tree_module
from .codegen import route_task as route_codegen
from .runtime_dependency import route_task as route_runtime_dependency
from .automation import route_task as route_automation
from .cv import route_task as route_cv
from .capture import route_task as route_capture
from .llm_diagnostics import route_task as route_llm_diagnostics
from .settings import route_task as route_settings
from .i18n_docs import route_task as route_i18n_docs
from .account_support import route_task as route_account_support


def route_user_task(
    runtime: TaskActionPort, text: str, *, source: str, context=None
) -> AgentResponse | None:
    response = route_voice(runtime, text, source=source, context=context)
    if response is not None:
        return response
    source, context = _resolve_voice_delegated_routing(source=source, context=context)
    context = _attach_voice_semantic_text(context, text)
    for route in (
        route_project_data,
        route_tree_module,
        route_codegen,
        route_runtime_dependency,
        route_automation,
        route_cv,
        route_capture,
        route_llm_diagnostics,
        route_settings,
        route_i18n_docs,
        route_account_support,
    ):
        response = route(runtime, text, source=source, context=context)
        if response is not None:
            return response
    return None
