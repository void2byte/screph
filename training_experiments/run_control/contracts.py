"""Exact lifecycle transitions and platform process births for the current run protocol."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
import re

from screph_process.linux_process_identity import LinuxProcessBirth

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")


class RunState(StrEnum):
    CREATED = "created"
    PREFLIGHT = "preflight"
    QUEUED = "queued"
    RUNNING = "running"
    EVALUATING = "evaluating"
    EXPORTING = "exporting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class AttemptState(StrEnum):
    CREATED = "created"
    PREPARING = "preparing"
    RUNNING = "running"
    VALIDATING = "validating"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class CommandState(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    APPLIED = "applied"


RUN_TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    RunState.CREATED: frozenset({RunState.PREFLIGHT, RunState.CANCELLED}),
    RunState.PREFLIGHT: frozenset(
        {RunState.QUEUED, RunState.FAILED, RunState.CANCELLED}
    ),
    RunState.QUEUED: frozenset(
        {
            RunState.RUNNING,
            RunState.FAILED,
            RunState.CANCELLED,
            RunState.INTERRUPTED,
        }
    ),
    RunState.RUNNING: frozenset(
        {RunState.EVALUATING, RunState.FAILED, RunState.CANCELLED, RunState.INTERRUPTED}
    ),
    RunState.EVALUATING: frozenset(
        {RunState.EXPORTING, RunState.FAILED, RunState.CANCELLED, RunState.INTERRUPTED}
    ),
    RunState.EXPORTING: frozenset(
        {RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED, RunState.INTERRUPTED}
    ),
    RunState.INTERRUPTED: frozenset(
        {RunState.QUEUED, RunState.FAILED, RunState.CANCELLED}
    ),
    RunState.COMPLETED: frozenset(),
    RunState.FAILED: frozenset(),
    RunState.CANCELLED: frozenset(),
}

ATTEMPT_TRANSITIONS: dict[AttemptState, frozenset[AttemptState]] = {
    AttemptState.CREATED: frozenset({AttemptState.PREPARING, AttemptState.CANCELLED}),
    AttemptState.PREPARING: frozenset(
        {
            AttemptState.RUNNING,
            AttemptState.FAILED,
            AttemptState.CANCELLED,
            AttemptState.INTERRUPTED,
        }
    ),
    AttemptState.RUNNING: frozenset(
        {
            AttemptState.VALIDATING,
            AttemptState.CANCELLING,
            AttemptState.FAILED,
            AttemptState.INTERRUPTED,
        }
    ),
    AttemptState.VALIDATING: frozenset(
        {
            AttemptState.RUNNING,
            AttemptState.CANCELLING,
            AttemptState.COMPLETED,
            AttemptState.FAILED,
            AttemptState.INTERRUPTED,
        }
    ),
    AttemptState.CANCELLING: frozenset(
        {AttemptState.CANCELLED, AttemptState.FAILED, AttemptState.INTERRUPTED}
    ),
    AttemptState.COMPLETED: frozenset(),
    AttemptState.FAILED: frozenset(),
    AttemptState.CANCELLED: frozenset(),
    AttemptState.INTERRUPTED: frozenset(),
}

COMMAND_TRANSITIONS: dict[CommandState, frozenset[CommandState]] = {
    CommandState.PENDING: frozenset({CommandState.ACCEPTED}),
    CommandState.ACCEPTED: frozenset({CommandState.APPLIED}),
    CommandState.APPLIED: frozenset(),
}


class RunControlTransitionError(ValueError):
    """A lifecycle change is absent from the accepted transition table."""


def validate_stable_identifier(value: object, *, field_name: str = "identifier") -> str:
    """Require the exact stable-id spelling shared by run wire contracts."""

    if type(value) is not str or _IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise ValueError(f"{field_name} must be a stable identifier")
    return value


def _ensure_transition(
    current: StrEnum, target: StrEnum, table: dict, noun: str
) -> None:
    if target not in table[current]:
        raise RunControlTransitionError(
            f"Unsupported {noun} transition {current.value!r} -> {target.value!r}"
        )


def ensure_run_transition(current: RunState, target: RunState) -> None:
    _ensure_transition(RunState(current), RunState(target), RUN_TRANSITIONS, "run")


def ensure_attempt_transition(current: AttemptState, target: AttemptState) -> None:
    _ensure_transition(
        AttemptState(current), AttemptState(target), ATTEMPT_TRANSITIONS, "attempt"
    )


def ensure_command_transition(current: CommandState, target: CommandState) -> None:
    _ensure_transition(
        CommandState(current), CommandState(target), COMMAND_TRANSITIONS, "command"
    )


@dataclass(frozen=True, slots=True)
class WindowsProcessBirth:
    """Portable Windows PID and exact process creation-time evidence."""

    pid: int
    process_create_time: int | float

    def __post_init__(self) -> None:
        if type(self.pid) is not int or not 1 <= self.pid <= (1 << 31) - 1:
            raise ValueError("pid must be an integer in 1..INT32_MAX")
        value = self.process_create_time
        if type(value) not in {int, float} or value <= 0:
            raise ValueError("process_create_time must be positive and finite")
        if type(value) is int and value > (1 << 63) - 1:
            raise ValueError("integer process_create_time exceeds the canonical signed64 range")
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError("process_create_time must be positive and finite")

    def to_document(self) -> dict[str, object]:
        return {"pid": self.pid, "process_create_time": self.process_create_time}

    @classmethod
    def from_document(cls, document: object) -> WindowsProcessBirth:
        if type(document) is not dict or set(document) != {"pid", "process_create_time"}:
            raise ValueError("Invalid Windows process birth document")
        return cls(**document)


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    """Immutable platform birth observation bound to one training attempt."""

    birth: WindowsProcessBirth | LinuxProcessBirth
    launch_nonce: str
    attempt_id: str

    def __post_init__(self) -> None:
        if type(self.birth) not in {WindowsProcessBirth, LinuxProcessBirth}:
            raise ValueError("birth must be an exact Windows or Linux process birth")
        validate_stable_identifier(self.launch_nonce, field_name="launch_nonce")
        validate_stable_identifier(self.attempt_id, field_name="attempt_id")

    @property
    def pid(self) -> int:
        return self.birth.pid

    @property
    def platform(self) -> str:
        return "windows" if type(self.birth) is WindowsProcessBirth else "linux"

    def to_document(self) -> dict[str, object]:
        return {
            "platform": self.platform,
            "birth": self.birth.to_document(),
            "launch_nonce": self.launch_nonce,
            "attempt_id": self.attempt_id,
        }

    @classmethod
    def from_document(cls, document: object) -> ProcessIdentity:
        if type(document) is not dict or set(document) != {
            "platform", "birth", "launch_nonce", "attempt_id"
        }:
            raise ValueError("Invalid process identity document")
        platform = document["platform"]
        if type(platform) is not str or platform not in {"windows", "linux"}:
            raise ValueError("Unsupported process identity platform")
        birth_type = WindowsProcessBirth if platform == "windows" else LinuxProcessBirth
        return cls(
            birth=birth_type.from_document(document["birth"]),
            launch_nonce=document["launch_nonce"],
            attempt_id=document["attempt_id"],
        )


__all__ = [
    "ATTEMPT_TRANSITIONS",
    "COMMAND_TRANSITIONS",
    "RUN_TRANSITIONS",
    "AttemptState",
    "CommandState",
    "ProcessIdentity",
    "WindowsProcessBirth",
    "LinuxProcessBirth",
    "RunControlTransitionError",
    "RunState",
    "ensure_attempt_transition",
    "ensure_command_transition",
    "ensure_run_transition",
    "validate_stable_identifier",
]
