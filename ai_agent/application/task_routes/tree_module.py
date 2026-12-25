"""Deterministic tree module tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.tree_module import (
    _looks_like_tree_module_bulk_refresh_task,
    _looks_like_tree_module_context_task,
    _looks_like_tree_module_copy_context,
    _looks_like_tree_module_create_agent_task,
    _looks_like_tree_module_create_task,
    _looks_like_tree_module_freshness_task,
    _looks_like_tree_module_refresh_task,
    _looks_like_tree_module_remove_binding_task,
    _looks_like_tree_module_send_task,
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
    if not ({"tree_modules", "tree_module"} & routing_keys):
        return None
    normalized = _normalize_task_text(text)
    module_id = str(getattr(context, "metadata", {}).get("module_id") or "").strip()
    if _looks_like_tree_module_create_task(normalized):
        metadata = dict(getattr(context, "metadata", {}) or {})
        root_element_id = str(
            metadata.get("root_element_id") or getattr(context, "subject_id", "") or ""
        ).strip()
        name = str(
            metadata.get("module_name") or metadata.get("name") or root_element_id
        ).strip()
        class_name = str(metadata.get("class_name") or name).strip()
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.create",
                input_payload={
                    "root_element_id": root_element_id,
                    "name": name,
                    "class_name": class_name,
                    "description": str(metadata.get("description") or ""),
                    "asset_mode": str(metadata.get("asset_mode") or "refs_only"),
                },
                context=context,
            ),
            source=source,
            code="agent.tree_module.create_suggested",
            human_summary=translate("AgentMessages", "Создать tree module для текущего элемента."),
        )
    if _looks_like_tree_module_bulk_refresh_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.bulk_refresh_stale",
                input_payload={},
                context=context,
            ),
            source=source,
            code="agent.tree_module.bulk_refresh_stale_suggested",
            human_summary=translate(
                "AgentMessages",
                "Обновить все stale tree modules текущего проекта.",
            ),
        )
    if not module_id:
        return AgentResponse(
            answer="Tree module context does not provide module_id.",
            diagnostics={
                "code": "agent.tree_module.module_id_missing",
                "source": source,
            },
        )
    if _looks_like_tree_module_freshness_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.explain_freshness",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.explain_freshness_suggested",
            human_summary=translate("AgentMessages", "Объяснить freshness текущего tree module."),
        )
    if _looks_like_tree_module_remove_binding_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.remove_registry_binding",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.remove_registry_binding_suggested",
            human_summary=translate(
                "AgentMessages",
                "Удалить registry binding текущего tree module.",
            ),
        )
    if _looks_like_tree_module_copy_context(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.copy_agent_context",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.copy_agent_context_suggested",
            human_summary=translate(
                "AgentMessages",
                "Скопировать agent context текущего tree module.",
            ),
        )
    if _looks_like_tree_module_context_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.summarize_context",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.summarize_context_suggested",
            human_summary=translate("AgentMessages", "Суммировать контекст текущего tree module."),
        )
    if _looks_like_tree_module_refresh_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.refresh",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.refresh_suggested",
            human_summary=translate("AgentMessages", "Обновить текущий tree module."),
        )
    if _looks_like_tree_module_create_agent_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.create_agent_task",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.create_agent_task_suggested",
            human_summary=translate(
                "AgentMessages",
                "Создать agent_task.md для текущего tree module.",
            ),
        )
    if _looks_like_tree_module_send_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="tree_module.send_to_screph_code",
                input_payload={"module_id": module_id},
                context=context,
            ),
            source=source,
            code="agent.tree_module.send_to_screph_code_suggested",
            human_summary=translate("AgentMessages", "Передать текущий tree module в Screph Code."),
        )
    return None
