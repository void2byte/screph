from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


CV_MODE_AGENT_CONTEXT_SCHEMA = "cv-mode-agent-context.v1"


@dataclass(frozen=True)
class CVModeAgentSnapshotRequest:
    plan: Any = None
    run: Any = None
    selection: dict[str, Any] = field(default_factory=dict)
    workspace_context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CVModeAgentCommand:
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    expected_context_revision: str = ""


@dataclass(frozen=True)
class CVModeAgentOutcome:
    status: str
    payload: dict[str, Any] = field(default_factory=dict)
    diagnostics: tuple[dict[str, Any], ...] = ()
    revert_token: dict[str, Any] = field(default_factory=dict)


class CVModeAgentProvider(Protocol):
    cv_mode: str

    def command_snapshot(self, command: CVModeAgentCommand) -> dict[str, Any]:
        """Return the exact owner state checked for this command's freshness."""
        ...

    def build_snapshot(
        self,
        request: CVModeAgentSnapshotRequest,
    ) -> dict[str, Any]:
        ...

    def preview(
        self,
        command: CVModeAgentCommand,
    ) -> CVModeAgentOutcome:
        ...

    def apply(
        self,
        command: CVModeAgentCommand,
    ) -> CVModeAgentOutcome:
        ...

    def revert(
        self,
        revert_token: dict[str, Any],
    ) -> CVModeAgentOutcome:
        ...
