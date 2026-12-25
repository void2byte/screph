"""Single capability vocabulary for every v2 adapter."""

from __future__ import annotations

from enum import StrEnum
from typing import Iterable

from .errors import InvalidContractError


class AgentCapability(StrEnum):
    WORKSPACE_READ = "workspace_read"
    WORKSPACE_WRITE = "workspace_write"
    RESOURCE_DELIVERY = "resource_delivery"
    IMAGE_INPUT = "image_input"
    TURN_SUBMIT = "turn_submit"
    TURN_EVENTS = "turn_events"
    DIFF_OBSERVE = "diff_observe"
    COMMAND_EXECUTE = "command_execute"
    SANDBOX_ROOTS = "sandbox_roots"
    APPROVAL_BRIDGE = "approval_bridge"
    RESULT_RETURN = "result_return"
    CANCELLATION = "cancellation"


def normalize_capabilities(
    values: Iterable[str | AgentCapability],
) -> tuple[AgentCapability, ...]:
    result: list[AgentCapability] = []
    seen: set[AgentCapability] = set()
    for value in values:
        try:
            capability = AgentCapability(str(value))
        except ValueError as exc:
            raise InvalidContractError(
                f"unknown agent capability: {value!r}"
            ) from exc
        if capability in seen:
            raise InvalidContractError(
                f"duplicate agent capability: {capability.value}"
            )
        seen.add(capability)
        result.append(capability)
    return tuple(result)
