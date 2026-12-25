"""Build task responses and delegated contexts at the application boundary."""

from __future__ import annotations
from dataclasses import replace
from typing import Any, Mapping
from ai_agent.contracts import (
    ActionRequest,
    ActionStatus,
    AgentContextSnapshot,
    AgentResponse,
    ProposedAction,
)
from ai_agent.semantic_intent import semantic_intent_from_action
from .ports import TaskActionPort
from screph_process.messages import translate


def _response_with_preview_action(
    runtime: TaskActionPort,
    request: ActionRequest,
    *,
    source: str,
    code: str,
    human_summary: str,
) -> AgentResponse:
    if not request.request_id:
        request = replace(request, request_id=f"task:{request.kind}")
    result = runtime.preview_action(request)
    semantic_intent_payload = _semantic_intent_payload_for_request(
        request,
        action_kind=result.kind,
        source=source,
        requires_confirmation=bool(result.requires_confirmation),
    )
    diagnostics = {
        "code": code,
        "source": source,
        "action_kind": result.kind,
        "status": result.status.value,
        "error_code": result.error_code,
    }
    if semantic_intent_payload:
        diagnostics["semantic_intent"] = semantic_intent_payload
    if result.status is not ActionStatus.PREVIEW:
        return AgentResponse(
            answer=result.message or result.error_code,
            warnings=tuple(result.warnings or ()),
            diagnostics=diagnostics,
        )
    spec = runtime.action_router.registry.get(result.kind)
    proposed_actions = ()
    if spec is not None:
        proposed_actions = (
            ProposedAction(
                action_id=request.request_id,
                kind=spec.kind,
                competence=spec.competence,
                human_title=spec.title,
                human_summary=human_summary,
                input_payload=dict(request.input_payload or {}),
                preview_payload=dict(result.preview_payload or {}),
                preview_token=result.preview_token,
                risk_level=spec.risk_level,
                permission_required=spec.permission_required,
                can_apply_directly=spec.can_apply_directly,
            ),
        )
        if semantic_intent_payload:
            proposed_actions = (
                replace(
                    proposed_actions[0],
                    preview_payload={
                        **dict(proposed_actions[0].preview_payload or {}),
                        "semantic_intent": semantic_intent_payload,
                    },
                ),
            )
    return AgentResponse(
        answer=result.message or human_summary,
        warnings=tuple(result.warnings or ()),
        proposed_actions=proposed_actions,
        diagnostics=diagnostics,
    )


def _semantic_intent_payload_for_request(
    request: ActionRequest,
    *,
    action_kind: str,
    source: str,
    requires_confirmation: bool,
) -> dict[str, Any]:
    context = request.context
    metadata = getattr(context, "metadata", {}) or {}
    if not isinstance(metadata, Mapping):
        return {}
    voice_routing = metadata.get("voice_routing")
    if not isinstance(voice_routing, Mapping) or not voice_routing.get("delegated"):
        return {}
    raw_text = str(voice_routing.get("raw_text") or "").strip()
    if not raw_text:
        return {}
    target_feature = str(
        voice_routing.get("target_competence")
        or getattr(context, "competence", "")
        or ""
    ).strip()
    return semantic_intent_from_action(
        raw_text=raw_text,
        source=source,
        target_feature=target_feature,
        action_kind=action_kind,
        slots=dict(request.input_payload or {}),
        confidence=1.0,
        requires_confirmation=requires_confirmation,
    ).to_payload()


def _attach_voice_semantic_text(context: object | None, text: str) -> object | None:
    if not isinstance(context, AgentContextSnapshot):
        return context
    metadata = dict(context.metadata or {})
    voice_routing = metadata.get("voice_routing")
    if not isinstance(voice_routing, Mapping):
        return context
    updated_routing = dict(voice_routing)
    updated_routing["raw_text"] = str(text or "")
    metadata["voice_routing"] = updated_routing
    return replace(context, metadata=metadata)


def _resolve_voice_delegated_routing(
    *,
    source: str,
    context: object | None,
) -> tuple[str, object | None]:
    direct_source = str(source or "").strip()
    context_source = str(getattr(context, "source", "") or "").strip()
    context_competence = str(getattr(context, "competence", "") or "").strip()
    if "voice" not in {direct_source, context_source, context_competence}:
        return source, context
    metadata = getattr(context, "metadata", {}) or {}
    if not isinstance(metadata, Mapping):
        return source, context
    target_competence = str(
        metadata.get("target_competence") or metadata.get("delegated_competence") or ""
    ).strip()
    target_source = str(
        metadata.get("target_source") or metadata.get("delegated_source") or ""
    ).strip()
    if not target_competence and not target_source:
        return source, context
    if isinstance(context, AgentContextSnapshot):
        routed_metadata = dict(metadata)
        routed_metadata.setdefault("voice_routing", {})
        routed_metadata["voice_routing"] = {
            "delegated": True,
            "original_source": context.source,
            "original_competence": context.competence,
            "target_source": target_source or context.source,
            "target_competence": target_competence or context.competence,
        }
        routed_context = replace(
            context,
            source=target_source or context.source,
            competence=target_competence or context.competence,
            metadata=routed_metadata,
        )
        return target_source or source, routed_context
    return target_source or source, context


def _unsupported_task_response(
    text: str,
    *,
    source: str,
    context: object | None,
) -> AgentResponse:
    competence = str(getattr(context, "competence", "") or "").strip() or "agent"
    context_source = str(getattr(context, "source", "") or "").strip()
    effective_source = (
        str(source or context_source or "workspace").strip() or "workspace"
    )
    return AgentResponse(
        answer=(
            translate(
                "AgentMessages",
                "Агент пока не распознал запрос для source=`{effective_source}` и "
                "competence=`{competence}`.",
            ).format(effective_source=effective_source, competence=competence)
        ),
        diagnostics={
            "code": "agent.unsupported_task",
            "source": effective_source,
            "competence": competence,
            "task_text": text,
        },
    )
