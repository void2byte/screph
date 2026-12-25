from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..agent_ide import (
    AgentIdeActionRecord,
    AgentIdeActionRequest,
    AgentIdeActionRequestStore,
)
from .contracts import CodegenChatRequest
from screph_process.messages import translate


OPENHANDS_SECURITY_CONFIRMATION_KIND = "openhands.security.confirmation"
SCREPH_WINDOWS_HIGH_RISK_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (
        r"\b(?:remove-item|del|erase|rd|rmdir)\b",
        "Windows/PowerShell file deletion",
        "screph.windows.file_delete",
    ),
    (
        r"\b(?:shutil\.rmtree|\[io\.file\]::delete)\s*\(?",
        "Programmatic file deletion",
        "screph.windows.programmatic_delete",
    ),
    (
        r"\b(?:format-volume|clear-disk|initialize-disk|remove-partition|diskpart)\b",
        "Windows disk or partition mutation",
        "screph.windows.disk_mutation",
    ),
    (
        r"\b(?:invoke-expression|iex)\b",
        "PowerShell dynamic expression execution",
        "screph.windows.invoke_expression",
    ),
    (
        r"\b(?:invoke-webrequest|iwr)\b.{0,300}\|\s*(?:invoke-expression|iex)\b",
        "PowerShell download and execute",
        "screph.windows.download_execute",
    ),
    (
        r"\bgit\s+(?:clean\s+-[a-z]*f|reset\s+--hard|checkout\s+--)\b",
        "Git command discarding workspace changes",
        "screph.windows.git_discard",
    ),
    (
        r"\b(?:reg(?:\.exe)?\s+delete|remove-itemproperty)\b",
        "Windows registry deletion",
        "screph.windows.registry_delete",
    ),
    (
        r"\b(?:stop-computer|restart-computer|shutdown(?:\.exe)?)\b",
        "Host shutdown or restart",
        "screph.windows.host_shutdown",
    ),
)
SCREPH_WINDOWS_MEDIUM_RISK_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (
        r"\b(?:invoke-webrequest|iwr|start-bitstransfer)\b.{0,300}https?://",
        "PowerShell network download",
        "screph.windows.network_download",
    ),
    (
        r"\bset-executionpolicy\b.{0,200}\b(?:bypass|unrestricted)\b",
        "PowerShell execution-policy weakening",
        "screph.windows.execution_policy",
    ),
)


@dataclass(frozen=True)
class OpenHandsConfirmationState:
    record: AgentIdeActionRecord
    actions: tuple[dict[str, Any], ...]

    @property
    def decision(self) -> str:
        if self.record.status == "pending":
            return "pending"
        if self.record.status == "resolved":
            return "approved"
        return "rejected"


def configure_openhands_native_security(
    *,
    conversation: Any,
    primitives: Mapping[str, Any],
    tool_policy: str,
    permission_mode: str,
) -> None:
    """Attach SDK-native risk analysis and confirmation to one conversation."""

    from runtime.agent_hosts.codex.permission_policy import permission_policy_for_mode
    permission_policy = permission_policy_for_mode(permission_mode)
    pattern_analyzer_class = primitives["PatternSecurityAnalyzer"]
    default_pattern_analyzer = pattern_analyzer_class()
    pattern_analyzer = pattern_analyzer_class(
        high_patterns=[
            *list(default_pattern_analyzer.high_patterns),
            *SCREPH_WINDOWS_HIGH_RISK_PATTERNS,
        ],
        medium_patterns=[
            *list(default_pattern_analyzer.medium_patterns),
            *SCREPH_WINDOWS_MEDIUM_RISK_PATTERNS,
        ],
    )
    analyzer = primitives["EnsembleSecurityAnalyzer"](
        analyzers=[
            primitives["PolicyRailSecurityAnalyzer"](),
            pattern_analyzer,
        ],
        propagate_unknown=True,
    )
    conversation.set_security_analyzer(analyzer)
    if tool_policy == "full" and not permission_policy.full_access:
        policy = primitives["ConfirmRisky"](
            threshold=primitives["SecurityRisk"].HIGH,
            confirm_unknown=True,
        )
    else:
        policy = primitives["NeverConfirm"]()
    conversation.set_confirmation_policy(policy)


def pending_openhands_actions(
    *,
    conversation: Any,
    primitives: Mapping[str, Any],
) -> tuple[Any, ...]:
    status = getattr(conversation.state, "execution_status", None)
    waiting = primitives["ConversationExecutionStatus"].WAITING_FOR_CONFIRMATION
    if status != waiting:
        return ()
    return tuple(
        primitives["ConversationState"].get_unmatched_actions(
            conversation.state.events
        )
    )


def ensure_openhands_confirmation_request(
    *,
    request: CodegenChatRequest,
    pending_actions: Sequence[Any],
) -> OpenHandsConfirmationState:
    if not pending_actions:
        raise ValueError("pending_actions must not be empty")
    if request.action_request_store_path is None:
        raise RuntimeError(
            "OpenHands risky action requires an action request store."
        )
    session_id = str(request.session_id or "").strip()
    conversation_id = str(request.conversation_id or "").strip()
    if not session_id or not conversation_id:
        raise RuntimeError(
            "OpenHands risky action requires stable session/conversation identity."
        )

    actions = tuple(_serialize_pending_action(item) for item in pending_actions)
    action_ids = tuple(str(item["action_id"]) for item in actions)
    request_id = _confirmation_request_id(
        conversation_id=conversation_id,
        action_ids=action_ids,
    )
    store = AgentIdeActionRequestStore(request.action_request_store_path)
    try:
        existing = store.get(request_id)
    except FileNotFoundError:
        existing = None
    if existing is not None:
        existing_actions = list(existing.request.payload.get("actions") or ())
        existing_action_ids = tuple(
            str(item.get("action_id") or "")
            for item in existing_actions
            if isinstance(item, Mapping)
        )
        if (
            existing.request.action_kind
            != OPENHANDS_SECURITY_CONFIRMATION_KIND
            or existing.request.conversation_id != conversation_id
            or existing_action_ids != action_ids
        ):
            raise ValueError(
                "OpenHands confirmation request identity collision."
            )
        return OpenHandsConfirmationState(
            record=existing,
            actions=actions,
        )
    prompt_lines = [
        translate(
            "CodeIntegrationMessages",
            "OpenHands остановил выполнение и запросил подтверждение опасного действия.",
        ),
        translate("CodeIntegrationMessages", "Проверьте команды и разрешите или отклоните их:"),
    ]
    for action in actions:
        summary = str(action.get("summary") or action.get("tool_name") or "action")
        arguments = json.dumps(
            action.get("arguments") or {},
            ensure_ascii=False,
            sort_keys=True,
        )
        prompt_lines.append(f"- {summary}: {arguments}")

    action_request = AgentIdeActionRequest.create(
        request_id=request_id,
        session_id=session_id,
        conversation_id=conversation_id,
        target="user",
        kind="approval",
        title=translate("CodeIntegrationMessages", "Подтверждение опасного действия OpenHands"),
        prompt="\n".join(prompt_lines),
        action_kind=OPENHANDS_SECURITY_CONFIRMATION_KIND,
        payload={
            "tool_policy": str(request.tool_policy or ""),
            "turn_id": str(request.turn_id or ""),
            "actions": list(actions),
        },
        requires_confirmation=True,
    )
    record = store.submit(action_request)
    return OpenHandsConfirmationState(record=record, actions=actions)


def reject_openhands_pending_actions(
    *,
    conversation: Any,
    confirmation: OpenHandsConfirmationState,
) -> None:
    resolution = confirmation.record.resolution
    reason = (
        str(resolution.message or "").strip()
        if resolution is not None
        else ""
    )
    conversation.reject_pending_actions(
        reason or "User rejected the risky OpenHands action."
    )


def _confirmation_request_id(
    *,
    conversation_id: str,
    action_ids: Sequence[str],
) -> str:
    material = "\0".join((conversation_id, *action_ids)).encode("utf-8")
    digest = hashlib.sha256(material).hexdigest()[:32]
    return f"openhands_confirm_{digest}"


def _serialize_pending_action(event: Any) -> dict[str, Any]:
    action_id = str(getattr(event, "id", "") or "").strip()
    if not action_id:
        raise ValueError("OpenHands pending action has no stable action id.")
    action = getattr(event, "action", None)
    arguments: dict[str, Any]
    if action is None:
        arguments = {}
    elif hasattr(action, "model_dump"):
        raw_arguments = action.model_dump(mode="json")
        arguments = dict(raw_arguments) if isinstance(raw_arguments, Mapping) else {}
    elif isinstance(action, Mapping):
        arguments = dict(action)
    else:
        arguments = {
            key: value
            for key, value in vars(action).items()
            if not str(key).startswith("_")
        }
    serialized = {
        "action_id": action_id,
        "tool_call_id": str(getattr(event, "tool_call_id", "") or ""),
        "tool_name": str(getattr(event, "tool_name", "") or ""),
        "summary": str(getattr(event, "summary", "") or ""),
        "security_risk": _risk_text(getattr(event, "security_risk", "")),
        "arguments": arguments,
    }
    encoded = json.dumps(
        serialized,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > 48 * 1024:
        raise ValueError("OpenHands confirmation action payload is too large.")
    return serialized


def _risk_text(value: Any) -> str:
    raw = getattr(value, "value", value)
    return str(raw or "unknown").strip().lower()


__all__ = [
    "OPENHANDS_SECURITY_CONFIRMATION_KIND",
    "SCREPH_WINDOWS_HIGH_RISK_PATTERNS",
    "SCREPH_WINDOWS_MEDIUM_RISK_PATTERNS",
    "OpenHandsConfirmationState",
    "configure_openhands_native_security",
    "ensure_openhands_confirmation_request",
    "pending_openhands_actions",
    "reject_openhands_pending_actions",
]
