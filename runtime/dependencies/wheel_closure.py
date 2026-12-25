"""Admit a selected dependency graph from already inspected wheels.

This validator neither resolves versions nor discovers interpreters. Callers
provide the artifact inventory, explicit target, selected-interpreter facts and
roots; unselected optional wheels do not contribute runtime requirements.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Sequence

from packaging.markers import UndefinedComparison, UndefinedEnvironmentName
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import InvalidName, canonicalize_name
from packaging.version import Version

from runtime.pack_target import InterpreterObservation, NativePackTarget, validate_interpreter_target
from .pack_wheels import (
    MAX_COLLECTION_WHEELS,
    MAX_REQUIREMENTS,
    WheelCompatibilityError,
    WheelInspection,
    active_wheel_requirements,
    validate_wheel_interpreter,
)

MAX_ROOT_REQUIREMENTS = 4096
MAX_CLOSURE_REQUIREMENTS = 8192
MAX_REQUIREMENT_BYTES = 64 * 1024
MAX_PROJECT_EXTRAS = 64


class WheelDependencyClosureError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _requirement(value: str) -> Requirement:
    if type(value) is not str:
        raise WheelDependencyClosureError("wheel_dependency_invalid")
    try:
        if len(value.encode("utf-8")) > MAX_REQUIREMENT_BYTES:
            raise WheelDependencyClosureError("wheel_dependency_budget_exceeded")
        requirement = Requirement(value)
    except (InvalidRequirement, UnicodeError) as error:
        raise WheelDependencyClosureError("wheel_dependency_invalid") from error
    if requirement.url is not None:
        raise WheelDependencyClosureError("wheel_dependency_url_unsupported")
    return requirement


def validate_wheel_dependency_closure(
    wheels: Sequence[WheelInspection],
    *,
    target: NativePackTarget,
    observation: InterpreterObservation,
    root_requirements: Sequence[str],
) -> tuple[WheelInspection, ...]:
    """Return the admitted closure sorted by canonical project name.

    Roots use the observation's marker environment with an empty root ``extra``
    context. Requested project extras accumulate across dependency edges and
    cause re-evaluation when a previously visited project receives new extras.
    Every active constraint must match the one supplied wheel for that project.
    Direct URLs are unsupported; acquisition must bind source artifacts before
    passing their ordinary distribution requirements to this validator.
    """
    validate_interpreter_target(target, observation)
    return _walk_metadata(wheels, observation=observation, root_requirements=root_requirements,
                          requirements=lambda wheel, extras: validate_wheel_interpreter(
                              wheel, target, observation, extras=extras))


def inspect_wheel_dependency_closure(
    wheels: Sequence[WheelInspection], *, observation: InterpreterObservation,
    root_requirements: Sequence[str],
) -> tuple[WheelInspection, ...]:
    """Check an acquired candidate's metadata graph, without native admission.

    This proves marker/version/Requires-Python closure only. The offline producer
    and installer retain the stricter ``validate_wheel_dependency_closure`` gate.
    """
    if type(observation) is not InterpreterObservation:
        raise WheelDependencyClosureError("interpreter_observation_required")
    return _walk_metadata(wheels, observation=observation, root_requirements=root_requirements,
                          requirements=lambda wheel, extras: active_wheel_requirements(
                              wheel, observation, extras=extras))


def _walk_metadata(wheels, *, observation, root_requirements, requirements):
    if isinstance(wheels, (str, bytes)) or not isinstance(wheels, Sequence):
        raise WheelCompatibilityError("wheel_inspection_required")
    if len(wheels) > MAX_COLLECTION_WHEELS:
        raise WheelCompatibilityError("wheel_collection_budget_exceeded")
    inventory: dict[str, WheelInspection] = {}
    for wheel in wheels:
        if type(wheel) is not WheelInspection:
            raise WheelCompatibilityError("wheel_inspection_required")
        try:
            name = canonicalize_name(wheel.name, validate=True)
        except (InvalidName, TypeError) as error:
            raise WheelCompatibilityError("wheel_identity_mismatch") from error
        if name != wheel.name or type(wheel.version) is not Version:
            raise WheelCompatibilityError("wheel_identity_mismatch")
        if name in inventory:
            raise WheelCompatibilityError("wheel_project_ambiguous")
        if type(wheel.requires_dist) is not tuple:
            raise WheelDependencyClosureError("wheel_dependency_invalid")
        if len(wheel.requires_dist) > MAX_REQUIREMENTS:
            raise WheelDependencyClosureError("wheel_dependency_budget_exceeded")
        inventory[name] = wheel

    if isinstance(root_requirements, (str, bytes)) or not isinstance(root_requirements, Sequence):
        raise WheelDependencyClosureError("wheel_dependency_invalid")
    if len(root_requirements) > MAX_ROOT_REQUIREMENTS:
        raise WheelDependencyClosureError("wheel_dependency_budget_exceeded")
    environment = dict(observation.marker_environment, extra="")
    queue: deque[Requirement] = deque()
    enqueued = 0

    def enqueue(requirement: Requirement) -> None:
        nonlocal enqueued
        enqueued += 1
        if enqueued > MAX_CLOSURE_REQUIREMENTS or len(queue) >= MAX_CLOSURE_REQUIREMENTS:
            raise WheelDependencyClosureError("wheel_dependency_budget_exceeded")
        queue.append(requirement)

    for text in root_requirements:
        requirement = _requirement(text)
        try:
            active = requirement.marker is None or requirement.marker.evaluate(environment=environment)
        except (KeyError, ValueError) as error:
            raise WheelDependencyClosureError("wheel_dependency_invalid") from error
        if active:
            enqueue(requirement)
    if not queue:
        raise WheelDependencyClosureError("wheel_dependency_selection_empty")

    closure: dict[str, WheelInspection] = {}
    requested_extras: dict[str, set[str]] = {}
    evaluated_extras: dict[str, frozenset[str]] = {}
    while queue:
        requirement = queue.popleft()
        name = canonicalize_name(requirement.name)
        wheel = inventory.get(name)
        if wheel is None:
            raise WheelDependencyClosureError("wheel_dependency_missing")
        if not requirement.specifier.contains(wheel.version, prereleases=True):
            raise WheelDependencyClosureError("wheel_dependency_version_mismatch")
        extras = requested_extras.setdefault(name, set())
        extras.update(canonicalize_name(extra) for extra in requirement.extras)
        if len(extras) > MAX_PROJECT_EXTRAS:
            raise WheelDependencyClosureError("wheel_dependency_budget_exceeded")
        current_extras = frozenset(extras)
        if evaluated_extras.get(name) == current_extras:
            continue
        evaluated_extras[name] = current_extras
        try:
            dependencies = requirements(wheel, tuple(sorted(extras)))
        except (InvalidRequirement, UndefinedComparison, UndefinedEnvironmentName) as error:
            raise WheelDependencyClosureError("wheel_dependency_invalid") from error
        closure[name] = wheel
        for text in dependencies:
            enqueue(_requirement(text))
    return tuple(closure[name] for name in sorted(closure))


__all__ = ["WheelDependencyClosureError", "validate_wheel_dependency_closure", "inspect_wheel_dependency_closure"]
