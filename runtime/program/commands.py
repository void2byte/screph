"""Immutable request and receipt values shared by resource owners and their callers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

from runtime.inspection import FrameReference
from runtime.portable_values import freeze_portable_mapping


@dataclass(frozen=True, slots=True)
class Decision:
    reason: str
    operation: str = ""
    arguments: Mapping = field(default_factory=dict)

    def __post_init__(self):
        if (not isinstance(self.reason, str) or not self.reason.strip()
                or not isinstance(self.operation, str) or (not self.operation and self.arguments)):
            raise ValueError("program.invalid_decision")
        object.__setattr__(self, "arguments", freeze_portable_mapping(self.arguments, "arguments"))


@dataclass(frozen=True, slots=True)
class Target:
    instance_id: str
    generation: str
    operations: tuple[str, ...]

    def __post_init__(self):
        if (not isinstance(self.operations, tuple) or not self.operations
                or not all(isinstance(s, str) and s.strip()
                           for s in (self.instance_id, self.generation, *self.operations))
                or len(set(self.operations)) != len(self.operations)):
            raise ValueError("program.invalid_target")


@dataclass(frozen=True, slots=True)
class Command:
    run_id: str
    step_id: str
    command_id: str
    target: Target
    frame: FrameReference
    decision: Decision


@dataclass(frozen=True, slots=True)
class DispatchEvidence:
    """Facts reported by the owner of the resource, in the clock of the bound source."""

    phase: str
    release: Literal["not_held", "confirmed", "unknown"]
    state_version: int
    boundary_ns: int | None
    code: str


@dataclass(frozen=True, slots=True)
class Receipt:
    command_id: str
    target: Target
    status: Literal["rejected", "accepted", "completed", "unknown", "interrupted"]
    evidence: DispatchEvidence | None = None


@dataclass(frozen=True, slots=True)
class ProcessExitCondition:
    """A positive observation can only come from the owner of the pinned process."""
    request_id: str
    instance_id: str

    def __post_init__(self):
        if not (_identifier(self.request_id, 32) and _identifier(self.instance_id, 64)):
            raise ValueError("program.invalid_exit_condition")


def _identifier(value, size):
    return isinstance(value, str) and len(value) == size and all(c in "0123456789abcdef" for c in value)


@dataclass(frozen=True, slots=True)
class ProcessExitProof(ProcessExitCondition):
    command_id: str
    grant: str
    boundary_ns: int
    observed_ns: int

    def __post_init__(self):
        ProcessExitCondition.__post_init__(self)
        if not (_identifier(self.command_id, 32) and self.command_id != self.request_id
                and _identifier(self.grant, 64) and type(self.boundary_ns) is type(self.observed_ns) is int
                and 0 < self.boundary_ns < self.observed_ns):
            raise ValueError("program.invalid_exit_proof")
