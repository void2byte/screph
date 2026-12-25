"""Base adapter contracts for agent competencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from ai_agent.contracts import ActionRequest, ActionResult, ActionSpec


class AgentAdapter(Protocol):
    key: str
    competence: str

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        ...

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        ...

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        ...


@dataclass(frozen=True)
class MissingAttachmentAgentAdapter:
    key: str
    competence: str
    required_attachment: str

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._blocked(spec.kind, spec.competence)

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._blocked(spec.kind, spec.competence)

    def revert(
        self,
        revert_token: Mapping[str, Any],
        *,
        context: object | None = None,
    ) -> ActionResult:
        kind = str(revert_token.get("kind") or "agent.revert")
        return self._blocked(kind, self.competence)

    def _blocked(self, kind: str, competence: str) -> ActionResult:
        return ActionResult.blocked(
            kind=kind,
            competence=competence,
            code="agent.host_attachment_missing",
            message=(
                f"Agent host attachment `{self.required_attachment}` is missing "
                f"for competence `{self.competence}`."
            ),
            details={
                "adapter_key": self.key,
                "required_attachment": self.required_attachment,
                "competence": self.competence,
            },
        )
