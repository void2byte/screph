"""Capability-backed task/recipe readiness without owning any probes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from capability_registry.contracts import CapabilitySnapshot

from .contracts import (
    CatalogReadinessState,
    RecipeDefinition,
    RecipeSupport,
    TaskDefinition,
    TaskMaturity,
)


class CapabilitySnapshotReader(Protocol):
    def get_snapshot(self, capability_id: str) -> CapabilitySnapshot | None:
        ...


@dataclass(frozen=True, slots=True)
class CatalogReadiness:
    task_id: str
    recipe_id: str
    state: CatalogReadinessState
    required_capability_ids: tuple[str, ...]
    blocker_codes: tuple[str, ...] = ()
    warning_codes: tuple[str, ...] = ()
    runnable: bool = False
    can_open_draft: bool = True


def evaluate_readiness(
    task: TaskDefinition,
    recipe: RecipeDefinition,
    reader: CapabilitySnapshotReader | None,
) -> CatalogReadiness:
    required = tuple(
        dict.fromkeys(
            (*task.required_capability_ids, *recipe.required_capability_ids)
        )
    )
    optional = tuple(
        dict.fromkeys(
            (*task.optional_capability_ids, *recipe.optional_capability_ids)
        )
    )
    if reader is None:
        return CatalogReadiness(
            task_id=task.task_id,
            recipe_id=recipe.recipe_id,
            state=CatalogReadinessState.UNKNOWN,
            required_capability_ids=required,
            blocker_codes=("capability_registry_unavailable",),
            runnable=False,
        )

    required_states: list[tuple[str, str]] = []
    blockers: list[str] = []
    warnings: list[str] = []
    for capability_id in required:
        snapshot = reader.get_snapshot(capability_id)
        state = _snapshot_state(snapshot)
        required_states.append((capability_id, state))
        if state != "ready":
            blockers.append(f"{capability_id}:{state}")
    for capability_id in optional:
        snapshot = reader.get_snapshot(capability_id)
        state = _snapshot_state(snapshot)
        if state != "ready":
            warnings.append(f"{capability_id}:{state}")

    state = _aggregate_state(state for _capability_id, state in required_states)
    maturity_blocks_run = (
        task.maturity
        in {
            TaskMaturity.INTERNAL,
            TaskMaturity.DEFERRED,
            TaskMaturity.DEPRECATED,
        }
        or recipe.support_state is RecipeSupport.DEPRECATED
    )
    runnable = (
        state is CatalogReadinessState.READY
        and not maturity_blocks_run
    )
    return CatalogReadiness(
        task_id=task.task_id,
        recipe_id=recipe.recipe_id,
        state=state,
        required_capability_ids=required,
        blocker_codes=tuple(blockers),
        warning_codes=tuple(warnings),
        runnable=runnable,
        can_open_draft=recipe.support_state is not RecipeSupport.DEPRECATED,
    )


def _snapshot_state(snapshot: CapabilitySnapshot | None) -> str:
    if snapshot is None:
        return "unknown"
    return snapshot.effective_state().value


def _aggregate_state(states) -> CatalogReadinessState:
    values = tuple(states)
    if not values:
        return CatalogReadinessState.READY
    precedence = (
        ("error", CatalogReadinessState.ERROR),
        ("unavailable", CatalogReadinessState.UNAVAILABLE),
        ("blocked", CatalogReadinessState.BLOCKED),
        ("needs_setup", CatalogReadinessState.NEEDS_SETUP),
        ("checking", CatalogReadinessState.CHECKING),
        ("unknown", CatalogReadinessState.UNKNOWN),
        ("degraded", CatalogReadinessState.DEGRADED),
    )
    for raw_state, result in precedence:
        if raw_state in values:
            return result
    return CatalogReadinessState.READY
