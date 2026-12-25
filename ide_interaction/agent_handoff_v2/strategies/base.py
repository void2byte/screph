"""Deterministic projection plans for immutable Agent Handoff bundles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..contracts import AgentTask, ResourceDescriptor
from ..cv_resources import cv_resource_availability


DEFAULT_STARTUP_DOCUMENTS = (
    "task.json",
    "transport.json",
    "generation_manifest.json",
    "agent_index.json",
    "canonical.json",
)


@dataclass(frozen=True)
class ProjectionResource:
    resource_id: str
    availability: str


@dataclass(frozen=True)
class ProjectionPlan:
    strategy_id: str
    strategy_version: str
    resources: tuple[ProjectionResource, ...]
    prompt_style: str
    startup_documents: tuple[str, ...]


class HandoffProjectionStrategy(Protocol):
    strategy_id: str
    version: str
    prompt_style: str
    startup_documents: tuple[str, ...]

    def plan(
        self,
        *,
        task: AgentTask,
        resources: tuple[ResourceDescriptor, ...],
    ) -> ProjectionPlan:
        """Return a pure plan without changing task or project identity."""


def resource_plan(
    *,
    strategy_id: str,
    version: str,
    resources: tuple[ResourceDescriptor, ...],
    availability_for,
    prompt_style: str,
    startup_documents: tuple[str, ...] = DEFAULT_STARTUP_DOCUMENTS,
) -> ProjectionPlan:
    planned = tuple(
        ProjectionResource(
            resource_id=item.resource_id,
            availability=cv_resource_availability(item) or str(availability_for(item)),
        )
        for item in resources
    )
    if any(item.availability not in {"startup", "on_demand"} for item in planned):
        raise ValueError("projection strategy returned invalid availability")
    startup = tuple(str(item) for item in startup_documents)
    if (
        not startup
        or len(startup) != len(set(startup))
        or any(item not in DEFAULT_STARTUP_DOCUMENTS for item in startup)
        or "task.json" not in startup
        or "transport.json" not in startup
    ):
        raise ValueError("projection strategy returned invalid startup documents")
    return ProjectionPlan(
        strategy_id=strategy_id,
        strategy_version=version,
        resources=planned,
        prompt_style=prompt_style,
        startup_documents=startup,
    )
