"""Generic agent chat session runtime."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED

from .contracts import AgentChatRequest, AgentChatResult
from .codegen_bridge import run_codegen_chat_request
from ..contracts import (
    ActionRiskLevel,
    AgentContextSnapshot,
    AgentResponse,
    ProposedAction,
)

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str], None]
StreamDeltaCallback = Callable[[str], None]
ShouldStopCallback = Callable[[], bool]


class AgentChatSessionRuntime:
    """Run a generic chat request through the agent runtime facade.

    The worker calls this synchronous boundary off the GUI thread; live tools
    are dispatched back to their GUI owners. All paths return one chat contract.
    """

    def __init__(self, runtime: Any) -> None:
        if runtime is None:
            raise ValueError("AgentChatSessionRuntime requires runtime")
        self.runtime = runtime

    def run(
        self,
        request: AgentChatRequest,
        *,
        context_override: AgentContextSnapshot | None = None,
        progress_callback: ProgressCallback | None = None,
        stream_delta_callback: StreamDeltaCallback | None = None,
        usage_callback: Callable[[Mapping[str, Any]], None] | None = None,
        should_stop: ShouldStopCallback | None = None,
        tool_dispatcher: Any = None,
    ) -> AgentChatResult:
        if not isinstance(request, AgentChatRequest):
            raise TypeError("AgentChatSessionRuntime.run requires AgentChatRequest")
        source = _request_source(request)
        context = context_override or _context_from_request(request)
        backend = request.backend_context.backend_id if request.backend_context else "custom"
        if backend == "custom" and _is_codegen_request(request):
            return run_codegen_chat_request(
                request,
                settings_manager=getattr(self.runtime, "settings_manager", None),
                context_override=context_override,
                progress_callback=progress_callback,
                should_stop=should_stop,
            )
        try:
            runner = getattr(self.runtime, "run_chat_request", None)
            if callable(runner):
                tool_kwargs = {"tool_dispatcher": tool_dispatcher} if tool_dispatcher is not None else {}
                if usage_callback is not None:
                    tool_kwargs["usage_callback"] = usage_callback
                response = runner(
                    request,
                    context_override=context,
                    progress_callback=progress_callback,
                    stream_delta_callback=stream_delta_callback,
                    should_stop=should_stop,
                    **tool_kwargs,
                )
            else:
                response = self.runtime.accept_user_task(
                    request.text,
                    source=source,
                    context=context,
                )
        except Exception as exc:
            logger.exception(
                "agent.chat_session.run_failed request_id=%s",
                request.request_id,
            )
            return AgentChatResult(
                request_id=request.request_id,
                session_id=request.session_id,
                status="failed",
                answer=str(exc),
                diagnostics={
                    "code": "agent.chat_session_failed",
                    "error": str(exc),
                    "source": source,
                },
                created_at=_now_iso(),
            )
        if isinstance(response, AgentChatResult):
            return response
        return chat_result_from_response(
            request,
            response,
            source=source,
        )


def chat_result_from_response(
    request: AgentChatRequest,
    response: AgentResponse,
    *,
    source: str = "",
) -> AgentChatResult:
    diagnostics = dict(response.diagnostics or {})
    diagnostics.setdefault("source", source or _request_source(request))
    diagnostics["chat_request_id"] = request.request_id
    warnings = list(response.warnings or ())
    return AgentChatResult(
        request_id=request.request_id,
        session_id=request.session_id,
        status=_status_from_response(response),
        answer=str(response.answer or ""),
        proposed_actions=tuple(
            _proposed_action_payload(action)
            for action in tuple(response.proposed_actions or ())
        ),
        diagnostics=diagnostics,
        warnings=tuple(warnings),
        metadata={
            "runtime": "AgentChatSessionRuntime",
            "bridge": "accept_user_task",
        },
        created_at=_now_iso(),
    )


def proposed_actions_from_chat_result(
    result: AgentChatResult,
) -> tuple[ProposedAction, ...]:
    actions: list[ProposedAction] = []
    for payload in tuple(result.proposed_actions or ()):
        action = proposed_action_from_payload(payload)
        if action is not None:
            actions.append(action)
    return tuple(actions)


def proposed_action_from_payload(payload: Mapping[str, Any]) -> ProposedAction | None:
    if not isinstance(payload, Mapping):
        logger.error(
            "agent.chat_session.invalid_proposed_action_payload type=%s",
            type(payload).__name__,
        )
        return None
    kind = str(payload.get("kind") or "").strip()
    if not kind:
        logger.error("agent.chat_session.proposed_action_missing_kind")
        return None
    return ProposedAction(
        action_id=str(payload.get("action_id") or payload.get("id") or kind),
        kind=kind,
        competence=str(payload.get("competence") or "agent"),
        human_title=str(payload.get("human_title") or payload.get("title") or kind),
        human_summary=str(payload.get("human_summary") or payload.get("summary") or ""),
        input_payload=_mapping(payload.get("input_payload")),
        preview_payload=_mapping(payload.get("preview_payload")),
        preview_token=str(payload.get("preview_token") or ""),
        risk_level=_risk_level(payload.get("risk_level")),
        permission_required=bool(payload.get("permission_required")),
        can_apply_directly=bool(payload.get("can_apply_directly")),
        revert_token=str(payload.get("revert_token") or ""),
    )


def _request_source(request: AgentChatRequest) -> str:
    invocation = _mapping(request.invocation_context)
    return str(invocation.get("surface") or invocation.get("source") or "workspace")


def _is_codegen_request(request: AgentChatRequest) -> bool:
    invocation = _mapping(request.invocation_context)
    competence = str(invocation.get("competence") or "").strip().lower()
    surface = str(invocation.get("surface") or "").strip().lower()
    role_hint = str(invocation.get("role_hint") or "").strip().lower()
    return competence == "codegen" or surface in {
        "codegen",
        "screph_code",
    } or role_hint == "codegen"


def _context_from_request(request: AgentChatRequest) -> AgentContextSnapshot:
    snapshot = _mapping(request.context_snapshot)
    payload = _mapping(snapshot.get("payload"))
    invocation = _mapping(request.invocation_context)
    return AgentContextSnapshot(
        source=str(payload.get("source") or invocation.get("surface") or "workspace"),
        competence=str(
            payload.get("competence") or invocation.get("competence") or "agent"
        ),
        subject_type=str(payload.get("subject_type") or ""),
        subject_id=str(payload.get("subject_id") or ""),
        project_path=str(payload.get("project_path") or ""),
        session_id=str(payload.get("session_id") or request.session_id),
        metadata=_mapping(payload.get("metadata")),
    )


def _status_from_response(response: AgentResponse) -> str:
    diagnostics = _mapping(response.diagnostics)
    code = str(diagnostics.get("code") or "")
    if diagnostics.get("status") in {"blocked", "failed", "cancelled"}:
        return str(diagnostics["status"])
    if code == ALL_STOPPED:
        return "cancelled"
    if code in {"agent.disabled", "agent.competence_disabled", "agent.policy_disabled",
                "agent.host_attachment_missing", "agent.confirmation_required"}:
        return "blocked"
    if code in {
        "agent.empty_task",
        "agent.task_router_not_implemented",
        "agent.unsupported_task",
    }:
        return "blocked"
    error_code = str(diagnostics.get("error_code") or "")
    if error_code:
        return "failed"
    return "completed"


def _proposed_action_payload(action: ProposedAction) -> dict[str, Any]:
    return {
        "action_id": action.action_id,
        "kind": action.kind,
        "competence": action.competence,
        "human_title": action.human_title,
        "human_summary": action.human_summary,
        "input_payload": dict(action.input_payload or {}),
        "preview_payload": dict(action.preview_payload or {}),
        "preview_token": action.preview_token,
        "risk_level": _risk_level_value(action.risk_level),
        "permission_required": bool(action.permission_required),
        "can_apply_directly": bool(action.can_apply_directly),
        "revert_token": action.revert_token,
    }


def _risk_level(value: Any) -> ActionRiskLevel:
    if isinstance(value, ActionRiskLevel):
        return value
    try:
        return ActionRiskLevel(str(value or ActionRiskLevel.READ_ONLY.value))
    except ValueError:
        logger.error("agent.chat_session.invalid_risk_level value=%s", value)
        return ActionRiskLevel.READ_ONLY


def _risk_level_value(value: Any) -> str:
    if isinstance(value, ActionRiskLevel):
        return value.value
    return str(value or "")


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
