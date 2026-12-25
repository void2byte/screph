"""Typed lifecycle of one owner-assigned process. No PID, path, input or launch arguments on the wire."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from time import time

from runtime.host_capture.protocol import number, token

from .protocol import PROCESS_RESOURCE, Grant, Refused, digest, hex_string, require


RESOURCE = PROCESS_RESOURCE
STOP = "process.stop"
START = "process.start"
SCOPES = ((), (STOP,), (START,), (STOP, START))
MAX_AGE_NS = 5_000_000_000
HEARTBEAT_NS = 6_000_000_000


@dataclass(frozen=True, slots=True)
class ProcessGrant(Grant):
    """The process.windows.3 fingerprint includes max_age_ns. The owner checks live identity."""
    max_age_ns: int

    def __post_init__(self):
        Grant.__post_init__(self)
        require(self.max_age_ns == MAX_AGE_NS, "process.wrong_grant")


@dataclass(frozen=True, slots=True)
class ProcessPlan:
    """Only this public half of the local owner's assignment is visible to an application."""

    node: str
    client_id: str
    slot: str
    revision: str
    expires_at: int
    allowed: tuple[str, ...]

    def __post_init__(self):
        require(token(self.node) and token(self.slot) and hex_string(self.client_id, 32)
                and hex_string(self.revision) and number(self.expires_at, 1)
                and self.allowed in SCOPES, "process.invalid_plan")

    @classmethod
    def read(cls, row):
        try:
            require(isinstance(row, dict) and isinstance(row.get("allowed"), list), "process.invalid_plan")
            return cls(**dict(row, allowed=tuple(row["allowed"])))
        except TypeError:
            raise Refused("process.invalid_plan") from None

    @property
    def release(self):
        return "process.2." + digest(asdict(self))

    def check(self):
        require(time() < self.expires_at, "process.expired")


@dataclass(frozen=True, slots=True)
class ProcessBinding:
    plan: ProcessPlan
    operations: tuple[str, ...]

    def __post_init__(self):
        require(self.operations in SCOPES and set(self.operations) <= set(self.plan.allowed),
                "process.scope_denied")

    @property
    def digest(self):
        return digest(dict(resource=RESOURCE, release=self.plan.release, operations=self.operations))

    @classmethod
    def resolve(cls, plan, value):
        for operations in SCOPES:
            if set(operations) <= set(plan.allowed):
                binding = cls(plan, operations)
                if binding.digest == value:
                    return binding
        raise Refused("process.scope_denied")


@dataclass(frozen=True, slots=True)
class ProcessObservation:
    grant: str
    sequence: int
    observed_ns: int
    revision: str
    instance_id: str | None
    previous_instance_id: str | None

    def __post_init__(self):
        require(hex_string(self.grant) and number(self.sequence, 1) and number(self.observed_ns, 1)
                and hex_string(self.revision, 32) and (self.instance_id is None or hex_string(self.instance_id)),
                "process.invalid_observation")
        require(self.previous_instance_id is None or (
            hex_string(self.previous_instance_id) and self.previous_instance_id != self.instance_id),
            "process.invalid_predecessor")

    @property
    def state(self):
        return "running" if self.instance_id else "stopped"

    def same_instance(self, other):
        return (isinstance(other, ProcessObservation) and self.revision == other.revision
                and self.instance_id == other.instance_id and self.previous_instance_id == other.previous_instance_id)

    def permits(self, operation):
        require((operation == START and self.instance_id is None) or (operation == STOP and self.instance_id),
                "process.wrong_state")

    @classmethod
    def read(cls, row, grant):
        try:
            observation = cls(**row)
        except TypeError:
            raise Refused("process.invalid_observation") from None
        require(observation.grant == grant, "execution.grant_changed")
        return observation


@dataclass(frozen=True, slots=True)
class ProcessCommand:
    id: str
    step: str
    run: str
    operation: str
    before: ProcessObservation

    def __post_init__(self):
        require(all(hex_string(value, 32) for value in (self.id, self.step, self.run))
                and self.operation in (START, STOP) and isinstance(self.before, ProcessObservation),
                "process.invalid_command")
        self.before.permits(self.operation)

    @classmethod
    def read(cls, row, grant):
        try:
            require(isinstance(row, dict), "process.invalid_command")
            return cls(**dict(row, before=ProcessObservation.read(row["before"], grant)))
        except (KeyError, TypeError):
            raise Refused("process.invalid_command") from None

    def check_result(self, after, boundary):
        require(after.grant == self.before.grant and after.sequence > self.before.sequence
                and self.before.observed_ns < boundary < after.observed_ns
                and after.revision != self.before.revision
                and after.previous_instance_id == (self.before.instance_id or self.before.previous_instance_id)
                and (after.instance_id is not None) == (self.operation == START), "process.not_confirmed")
