"""Typed contracts for the built-in AI agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class ActionRiskLevel(str, Enum):
    READ_ONLY = "read_only"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    DESTRUCTIVE = "destructive"


class ActionStatus(str, Enum):
    PREVIEW = "preview"
    APPLIED = "applied"
    BLOCKED = "blocked"
    FAILED = "failed"


@dataclass(frozen=True)
class AgentContextSnapshot:
    """Lightweight context captured by a UI adapter before invoking agent."""

    source: str
    competence: str = "agent"
    subject_type: str = ""
    subject_id: str = ""
    project_path: str = ""
    session_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)
    # The work is run by an agent which the person connected, not by Screph's own.
    # The program sets it by who opened the task; the agent itself never names it.
    connected_agent: bool = False
    agent_name: str = ""  # of a connected agent, as people know it; set together with ``connected_agent``


@dataclass(frozen=True)
class ActionSpec:
    """Allowlisted agent action contract."""

    kind: str
    competence: str
    title: str
    summary: str = ""
    adapter_key: str = ""
    risk_level: ActionRiskLevel = ActionRiskLevel.READ_ONLY
    permission_required: bool = False
    can_apply_directly: bool = False
    required_input_keys: tuple[str, ...] = ()
    input_aliases: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    policy_gate: str = ""
    input_schema: Mapping[str, Any] | None = None
    requires_user_response: bool = False
    # The action starts the model which Screph calls itself, whoever asked for it.
    needs_screph_agent: bool = False

    def __post_init__(self) -> None:
        if not self.kind or "." not in self.kind:
            raise ValueError("ActionSpec.kind must be a stable dotted action id")
        if not self.competence:
            raise ValueError("ActionSpec.competence must not be empty")
        if not self.adapter_key:
            object.__setattr__(self, "adapter_key", self.competence)
        if not isinstance(self.risk_level, ActionRiskLevel):
            object.__setattr__(
                self,
                "risk_level",
                ActionRiskLevel(str(self.risk_level)),
            )


@dataclass(frozen=True)
class ActionRequest:
    """User-approved or preview-only request to the agent router."""

    kind: str
    input_payload: Mapping[str, Any] = field(default_factory=dict)
    context: AgentContextSnapshot | None = None
    confirmed: bool = False
    request_id: str = ""
    preview_token: str = ""


@dataclass(frozen=True)
class ActionResult:
    """Structured result returned by an agent action adapter."""

    status: ActionStatus
    kind: str
    competence: str
    message: str = ""
    preview_payload: Mapping[str, Any] = field(default_factory=dict)
    output_payload: Mapping[str, Any] = field(default_factory=dict)
    preview_token: str = ""
    warnings: tuple[str, ...] = ()
    error_code: str = ""
    requires_confirmation: bool = False
    # What the history of the project has recorded meanwhile: ``SubjectRef``. For the person, not for the agent.
    changes: tuple[Any, ...] = ()

    @classmethod
    def failed(
        cls,
        *,
        kind: str,
        competence: str,
        code: str,
        message: str,
        details: Mapping[str, Any] | None = None,
    ) -> "ActionResult":
        return cls(
            status=ActionStatus.FAILED,
            kind=kind,
            competence=competence,
            message=message,
            output_payload=dict(details or {}),
            error_code=code,
        )

    @classmethod
    def blocked(
        cls,
        *,
        kind: str,
        competence: str,
        code: str,
        message: str,
        details: Mapping[str, Any] | None = None,
        requires_confirmation: bool = False,
    ) -> "ActionResult":
        return cls(
            status=ActionStatus.BLOCKED,
            kind=kind,
            competence=competence,
            message=message,
            output_payload=dict(details or {}),
            error_code=code,
            requires_confirmation=requires_confirmation,
        )

    @classmethod
    def not_implemented(
        cls,
        *,
        kind: str,
        competence: str,
        adapter_key: str,
    ) -> "ActionResult":
        return cls(
            status=ActionStatus.FAILED,
            kind=kind,
            competence=competence,
            message=(
                "Agent action cannot run because its adapter is unavailable "
                "or does not implement this route."
            ),
            output_payload={
                "adapter_key": adapter_key,
                "failure_reason": "adapter_not_implemented",
            },
            error_code="agent.adapter_not_implemented",
        )

    @classmethod
    def unsupported_action(
        cls,
        *,
        kind: str,
        competence: str,
        adapter_key: str,
    ) -> "ActionResult":
        return cls(
            status=ActionStatus.FAILED,
            kind=kind,
            competence=competence,
            message=(
                "Agent adapter received an action kind that is not supported "
                "by this adapter."
            ),
            output_payload={
                "adapter_key": adapter_key,
                "failure_reason": "unsupported_action",
            },
            error_code="agent.unsupported_action",
        )


@dataclass(frozen=True)
class ProposedAction:
    action_id: str
    kind: str
    competence: str
    human_title: str
    human_summary: str = ""
    input_payload: Mapping[str, Any] = field(default_factory=dict)
    preview_payload: Mapping[str, Any] = field(default_factory=dict)
    preview_token: str = ""
    risk_level: ActionRiskLevel = ActionRiskLevel.READ_ONLY
    permission_required: bool = False
    can_apply_directly: bool = False
    revert_token: str = ""


@dataclass(frozen=True)
class AgentResponse:
    answer: str = ""
    warnings: tuple[str, ...] = ()
    proposed_actions: tuple[ProposedAction, ...] = ()
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
