"""Agent action validation and dispatch."""

from __future__ import annotations

from dataclasses import replace
import logging
import json
from typing import Mapping

from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop
from screen_selector.selector.application.change_author import AuthorKind, ChangeAuthor, changing_as, screph_agent

from .action_registry import AgentActionRegistry, build_default_action_registry
from .activity import agent_acting
from .adapters import build_default_adapters
from .adapters.base import AgentAdapter
from .contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec
from .errors import (
    AgentActionUnknownError,
    AgentActionValidationError,
    AgentConfirmationRequiredError,
    AgentPolicyDisabledError,
)
from .external.refusals import explanation
from .permissions import AgentPolicy, action_requires_confirmation
from .settings_access import agent_refusal_text

logger = logging.getLogger(__name__)


class AgentActionRouter:
    def __init__(
        self,
        *,
        registry: AgentActionRegistry | None = None,
        adapters: Mapping[str, AgentAdapter] | None = None,
        policy: AgentPolicy | None = None,
        settings_manager=None,
    ) -> None:
        self.registry = registry or build_default_action_registry()
        self.adapters = dict(
            build_default_adapters(settings_manager=settings_manager)
            if adapters is None
            else adapters
        )
        self.policy = policy or AgentPolicy()

    def preview(self, request: ActionRequest) -> ActionResult:
        spec, error = self._validate(request)
        if error is not None:
            return error
        assert spec is not None
        adapter = self.adapters.get(spec.adapter_key)
        if adapter is None:
            logger.error(
                "agent.router.adapter_missing kind=%s adapter_key=%s competence=%s",
                spec.kind,
                spec.adapter_key,
                spec.competence,
            )
            return ActionResult.not_implemented(
                kind=spec.kind,
                competence=spec.competence,
                adapter_key=spec.adapter_key,
            )
        return adapter.preview(request, spec)

    def apply(self, request: ActionRequest) -> ActionResult:
        spec, error = self._validate(request)
        if error is not None:
            return error
        assert spec is not None
        if action_requires_confirmation(spec) and not request.confirmed:
            exc = AgentConfirmationRequiredError(spec.kind)
            return ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=exc.code,
                message=exc.message,
                details=exc.details,
                requires_confirmation=True,
            )
        adapter = self.adapters.get(spec.adapter_key)
        if adapter is None:
            logger.error(
                "agent.router.adapter_missing kind=%s adapter_key=%s competence=%s",
                spec.kind,
                spec.adapter_key,
                spec.competence,
            )
            return ActionResult.not_implemented(
                kind=spec.kind,
                competence=spec.competence,
                adapter_key=spec.adapter_key,
            )
        if spec.risk_level == ActionRiskLevel.READ_ONLY:
            # A read shows nothing. An agent that reads the state every couple of seconds
            # would otherwise keep the mark up and claim every frame the user opens meanwhile.
            return adapter.apply(request, spec)
        # The last moment before the change: the person may have stopped the agents while it was prepared.
        if general_stop().active():
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence, code=ALL_STOPPED,
                                        message=agent_refusal_text(ALL_STOPPED), details=explanation(ALL_STOPPED))
        # What the action shows on screen belongs to the agent (image history, map stacks), and so does its change.
        with agent_acting(), changing_as(_author(request)) as recorded:
            result = adapter.apply(request, spec)
        return replace(result, changes=recorded.subjects) if recorded.subjects else result

    def _validate(
        self,
        request: ActionRequest,
    ) -> tuple[ActionSpec | None, ActionResult | None]:
        spec = self.registry.get(request.kind)
        if spec is None:
            exc = AgentActionUnknownError(request.kind)
            return None, ActionResult.failed(
                kind=request.kind,
                competence="unknown",
                code=exc.code,
                message=exc.message,
                details=exc.details,
            )
        if not self.policy.is_action_enabled(spec.kind):
            from PySide6.QtCore import QCoreApplication
            return spec, ActionResult.blocked(
                kind=spec.kind, competence=spec.competence,
                code="agent.action_disabled", message=QCoreApplication.translate(
                    "AgentToolSession", "Это действие отключено пользователем в настройках агента."))
        if not self.policy.is_gate_enabled(spec.policy_gate):
            exc = AgentPolicyDisabledError(spec.kind, spec.policy_gate)
            return spec, ActionResult.blocked(
                kind=spec.kind,
                competence=spec.competence,
                code=exc.code,
                message=exc.message,
                details=exc.details,
            )
        if spec.input_schema is not None:
            from jsonschema import Draft202012Validator, ValidationError

            try:
                json.dumps(dict(request.input_payload), allow_nan=False)
                Draft202012Validator(spec.input_schema).validate(dict(request.input_payload))
            except (ValidationError, ValueError, TypeError) as exc:
                return spec, ActionResult.failed(
                    kind=spec.kind, competence=spec.competence,
                    code="agent.invalid_tool_arguments",
                    message=str(exc.message if isinstance(exc, ValidationError) else exc),
                )
        missing = [
            key for key in spec.required_input_keys
            if not _payload_has_key_or_alias(
                request.input_payload,
                key,
                spec.input_aliases,
            )
        ]
        if missing:
            exc = AgentActionValidationError(spec.kind, missing)
            return spec, ActionResult.failed(
                kind=spec.kind,
                competence=spec.competence,
                code=exc.code,
                message=exc.message,
                details=exc.details,
            )
        return spec, None


def _author(request: ActionRequest) -> ChangeAuthor:
    context = request.context
    if context is not None and context.connected_agent:
        return ChangeAuthor(AuthorKind.AGENT, context.agent_name)
    return screph_agent()


def _payload_has_key_or_alias(
    payload: Mapping[str, object],
    key: str,
    aliases: Mapping[str, tuple[str, ...]],
) -> bool:
    if key in payload:
        return True
    return any(alias in payload for alias in aliases.get(key, ()))
