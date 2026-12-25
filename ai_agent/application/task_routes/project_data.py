"""Deterministic project data tasks through the runtime action port."""

from __future__ import annotations

from ai_agent.contracts import ActionRequest
from ai_agent.contracts import AgentResponse
from typing import Mapping
from ai_agent.application.ports import (
    TaskActionPort,
)
from ai_agent.intents.common import _normalize_task_text
from ai_agent.application.task_responses import _response_with_preview_action
from ai_agent.intents.project_data import (
    _looks_like_project_artifact_validation_task,
    _looks_like_project_export_ai_task,
    _looks_like_project_export_automation_task,
    _looks_like_project_history_mirror_audit_task,
    _looks_like_project_schema_status_task,
    _looks_like_project_validate_artifacts_task,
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
    if not ({"project", "project_data", "selector"} & routing_keys) and not (
        "project" in normalized or "проект" in normalized
    ):
        return None
    project_path = str(getattr(context, "project_path", "") or "").strip()
    payload = {"project_path": project_path} if project_path else {}
    metadata = dict(getattr(context, "metadata", {}) or {})
    output_path = str(metadata.get("output_path") or "").strip()
    if _looks_like_project_history_mirror_audit_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="project.audit_history_mirror",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.project_data.audit_history_mirror_suggested",
            human_summary=translate(
                "AgentMessages",
                "Проверить локальную копию истории агента в проекте.",
            ),
        )
    if _looks_like_project_export_automation_task(normalized):
        export_payload = {**payload, "output_path": output_path}
        automation_profile = metadata.get("automation_profile")
        if isinstance(automation_profile, Mapping):
            export_payload["automation_profile"] = dict(automation_profile)
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="project.export_for_automation",
                input_payload=export_payload,
                context=context,
            ),
            source=source,
            code="agent.project_data.export_for_automation_suggested",
            human_summary=translate(
                "AgentMessages",
                "Экспортировать canonical project для automation.",
            ),
        )
    if _looks_like_project_export_ai_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="project.export_for_ai_agent",
                input_payload={**payload, "output_path": output_path},
                context=context,
            ),
            source=source,
            code="agent.project_data.export_for_ai_agent_suggested",
            human_summary=translate(
                "AgentMessages",
                "Экспортировать canonical project для AI agent.",
            ),
        )
    if _looks_like_project_validate_artifacts_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="project.validate_artifacts",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.project_data.validate_artifacts_suggested",
            human_summary=translate("AgentMessages", "Проверить artifacts canonical project."),
        )
    if _looks_like_project_schema_status_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="project.explain_schema_status",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.project_data.explain_schema_status_suggested",
            human_summary=translate("AgentMessages", "Объяснить schema status canonical project."),
        )
    if _looks_like_project_artifact_validation_task(normalized):
        return _response_with_preview_action(
            runtime,
            ActionRequest(
                kind="project.explain_artifact_validation",
                input_payload=payload,
                context=context,
            ),
            source=source,
            code="agent.project_data.explain_artifact_validation_suggested",
            human_summary=translate(
                "AgentMessages",
                "Объяснить artifact validation canonical project.",
            ),
        )
    return None
