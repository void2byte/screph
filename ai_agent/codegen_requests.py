"""Bridge between Codegen agent requests and the Agent action router."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from optional_features.codegen import (
    list_codegen_action_requests,
    resolve_codegen_action_request,
)

from .contracts import (
    ActionRequest,
    ActionResult,
    ActionStatus,
    AgentResponse,
    ProposedAction,
)
from .event_normalizer import AgentEvent
from screph_process.messages import translate


CODEGEN_ACTION_REQUEST_EVENT = "agent.codegen.action_requested"
CODEGEN_ACTION_REQUEST_MARKER = "_codegen_action_request"


def load_pending_codegen_requests(*, limit: int = 200) -> tuple[dict[str, Any], ...]:
    rows = list_codegen_action_requests(limit=limit)
    return tuple(_request_payload(row) for row in rows)


def build_codegen_request_hint_response(
    event: AgentEvent,
    *,
    registry: Any,
    policy: Any,
) -> AgentResponse:
    request = _event_request(event)
    request_id = str(request.get("request_id") or "").strip()
    title = str(request.get("title") or translate("AgentMessages", "Запрос Screph Code")).strip()
    prompt = str(request.get("prompt") or "").strip()
    target = str(request.get("target") or "").strip()
    kind = str(request.get("kind") or "").strip()
    diagnostics = {
        "code": "agent.codegen.action_request_ready",
        "category": "codegen",
        "priority": 90 if kind == "action" else 80,
        "request_id": request_id,
        "target": target,
        "request_kind": kind,
    }
    if kind != "action":
        return AgentResponse(
            answer=translate(
                "AgentMessages",
                "Screph Code запрашивает ответ агента: {title}\n\n"
                "{prompt}",
            ).format(title=title, prompt=prompt),
            diagnostics=diagnostics,
        )

    action_kind = str(request.get("action_kind") or "").strip()
    spec = registry.get(action_kind)
    if spec is None:
        return AgentResponse(
            answer=(
                translate(
                    "AgentMessages",
                    "Screph Code запросил неизвестное действие `{action_kind}`. Оно не "
                    "будет выполнено.",
                ).format(action_kind=action_kind)
            ),
            diagnostics={
                **diagnostics,
                "code": "agent.codegen.action_request_unregistered",
                "action_kind": action_kind,
            },
        )
    if not policy.is_gate_enabled(spec.policy_gate):
        return AgentResponse(
            answer=(
                translate(
                    "AgentMessages",
                    "Screph Code запросил действие `{action_kind}`, но его policy gate "
                    "выключен.",
                ).format(action_kind=action_kind)
            ),
            diagnostics={
                **diagnostics,
                "code": "agent.codegen.action_request_policy_disabled",
                "action_kind": action_kind,
            },
        )

    input_payload = dict(request.get("payload") or {})
    input_payload[CODEGEN_ACTION_REQUEST_MARKER] = {
        "request_id": request_id,
        "session_id": str(request.get("session_id") or "").strip(),
        "conversation_id": str(request.get("conversation_id") or "").strip(),
        "target": target,
        "action_kind": action_kind,
    }
    requires_confirmation = bool(request.get("requires_confirmation", True))
    proposed = ProposedAction(
        action_id=f"codegen-request:{request_id}:{action_kind}",
        kind=spec.kind,
        competence=spec.competence,
        human_title=title,
        human_summary=prompt or spec.summary or spec.title,
        input_payload=input_payload,
        risk_level=spec.risk_level,
        permission_required=bool(spec.permission_required or requires_confirmation),
        can_apply_directly=bool(spec.can_apply_directly and not requires_confirmation),
    )
    return AgentResponse(
        answer=(
            translate(
                "AgentMessages",
                "Screph Code запросил действие `{action_kind}`. Подготовлен preview; "
                "выполнение остаётся под обычной политикой подтверждения Screph.",
            ).format(action_kind=action_kind)
        ),
        proposed_actions=(proposed,),
        diagnostics={**diagnostics, "action_kind": action_kind},
    )


def resolve_codegen_consultation(
    context_payload: Mapping[str, Any],
    *,
    answer: str,
) -> dict[str, Any] | None:
    request = codegen_request_from_context(context_payload)
    if not request:
        return None
    if str(request.get("target") or "") != "ai_agent":
        return None
    if str(request.get("kind") or "") == "action":
        return None
    message = str(answer or "").strip()
    if not message:
        return None
    return _resolve(request, responder="ai_agent", message=message)


def resolve_codegen_action_result(
    request: ActionRequest,
    result: ActionResult,
) -> dict[str, Any] | None:
    marker = codegen_request_marker(request)
    if not marker or result.status not in {ActionStatus.APPLIED, ActionStatus.FAILED}:
        return None
    responder = (
        "ai_agent"
        if str(marker.get("target") or "") == "ai_agent"
        else "screph"
    )
    payload = {
        "action_result": {
            "status": result.status.value,
            "kind": result.kind,
            "competence": result.competence,
            "message": result.message,
            "preview_payload": dict(result.preview_payload or {}),
            "output_payload": dict(result.output_payload or {}),
            "warnings": list(result.warnings or ()),
            "error_code": result.error_code,
        }
    }
    return _resolve(marker, responder=responder, message=result.message, payload=payload)


def reject_codegen_action_request(
    request: ActionRequest,
    *,
    message: str = "",
) -> dict[str, Any] | None:
    marker = codegen_request_marker(request)
    if not marker:
        return None
    message = message or translate("AgentMessages", "Действие отклонено пользователем.")
    return _resolve(marker, responder="user", status="rejected", message=message)


def reject_codegen_request_payload(
    request: Mapping[str, Any],
    *,
    message: str = "",
) -> dict[str, Any]:
    message = message or translate("AgentMessages", "Запрос отклонён пользователем.")
    return _resolve(request, responder="user", status="rejected", message=message)


def codegen_request_marker(request: ActionRequest) -> dict[str, Any] | None:
    marker = dict(request.input_payload or {}).get(CODEGEN_ACTION_REQUEST_MARKER)
    return dict(marker) if isinstance(marker, Mapping) else None


def codegen_owner_request(request: ActionRequest) -> ActionRequest:
    """Drop the return address: closed action schemas refuse unknown arguments."""
    if codegen_request_marker(request) is None:
        return request
    return replace(request, input_payload={
        key: value for key, value in request.input_payload.items()
        if key != CODEGEN_ACTION_REQUEST_MARKER
    })


def codegen_request_from_context(
    context_payload: Mapping[str, Any],
) -> dict[str, Any] | None:
    metadata = context_payload.get("metadata")
    if not isinstance(metadata, Mapping):
        return None
    event = metadata.get("agent_event")
    if not isinstance(event, Mapping):
        return None
    if str(event.get("kind") or "") != CODEGEN_ACTION_REQUEST_EVENT:
        return None
    payload = event.get("payload")
    if not isinstance(payload, Mapping):
        return None
    request = payload.get("request")
    return dict(request) if isinstance(request, Mapping) else None


def _event_request(event: AgentEvent) -> dict[str, Any]:
    if event.kind != CODEGEN_ACTION_REQUEST_EVENT:
        raise ValueError("event is not a Codegen action request")
    request = event.payload.get("request")
    if not isinstance(request, Mapping):
        raise ValueError("Codegen action request event has no request payload")
    return dict(request)


def _request_payload(row: object) -> dict[str, Any]:
    as_dict = getattr(row, "as_dict", None)
    payload = as_dict() if callable(as_dict) else row
    if not isinstance(payload, Mapping):
        raise TypeError("Codegen action request must be a mapping")
    return dict(payload)


def _resolve(
    request: Mapping[str, Any],
    *,
    responder: str,
    status: str = "resolved",
    message: str = "",
    payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return resolve_codegen_action_request(
        session_id=str(request.get("session_id") or ""),
        request_id=str(request.get("request_id") or ""),
        status=status,
        responder=responder,
        action_kind=str(request.get("action_kind") or ""),
        message=message,
        payload=dict(payload or {}),
    )
