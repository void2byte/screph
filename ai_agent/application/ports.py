"""Narrow application port used by deterministic domain task routing."""

from __future__ import annotations
from typing import Protocol
from ai_agent.action_router import AgentActionRouter
from ai_agent.contracts import ActionRequest, ActionResult


class TaskActionPort(Protocol):
    action_router: AgentActionRouter

    def preview_action(self, request: ActionRequest) -> ActionResult: ...
