"""Explicit AI agent errors."""

from __future__ import annotations

from typing import Any


class AIAgentError(RuntimeError):
    """Base exception with a stable user-visible error code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.details = dict(details or {})

    def as_diagnostic(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": dict(self.details),
        }


class AgentActionUnknownError(AIAgentError):
    def __init__(self, action_kind: str) -> None:
        super().__init__(
            "agent.action_unknown",
            f"Agent action is not registered: {action_kind}",
            details={"action_kind": action_kind},
        )


class AgentActionValidationError(AIAgentError):
    def __init__(self, action_kind: str, missing_keys: list[str]) -> None:
        super().__init__(
            "agent.invalid_action_payload",
            "Agent action payload does not match the registered contract.",
            details={"action_kind": action_kind, "missing_keys": missing_keys},
        )


class AgentPolicyDisabledError(AIAgentError):
    def __init__(self, action_kind: str, policy_gate: str) -> None:
        super().__init__(
            "agent.policy_disabled",
            "Agent action is disabled by policy settings.",
            details={"action_kind": action_kind, "policy_gate": policy_gate},
        )


class AgentConfirmationRequiredError(AIAgentError):
    def __init__(self, action_kind: str) -> None:
        super().__init__(
            "agent.confirmation_required",
            "Agent action requires explicit user confirmation.",
            details={"action_kind": action_kind},
        )


class AgentAdapterNotImplementedError(AIAgentError):
    def __init__(self, adapter_key: str, action_kind: str) -> None:
        super().__init__(
            "agent.adapter_not_implemented",
            "Agent adapter is registered but not implemented yet.",
            details={"adapter_key": adapter_key, "action_kind": action_kind},
        )
