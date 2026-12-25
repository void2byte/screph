"""Domain-neutral contracts for controlling an already running target.

The module is intentionally limited to immutable value objects and validation.
It must stay independent from Qt, computer vision, automation backends and
mode-specific Screph packages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Mapping

from runtime.portable_values import freeze_portable_mapping

CORE_CONTRACT_VERSION = "0.1"


class RuntimeControlError(ValueError):
    """Base error raised while validating runtime-control contracts."""


class ContractValidationError(RuntimeControlError):
    """A contract value is malformed or internally inconsistent."""


class TargetUnavailableError(RuntimeControlError):
    """The target cannot currently accept control commands."""


class UnsupportedCapabilityError(RuntimeControlError):
    """The target did not advertise the exact requested capability."""


class CapabilityUnavailableError(RuntimeControlError):
    """The capability exists but its owner currently marks it unavailable."""


class TargetIdentityMismatchError(RuntimeControlError):
    """A session, command or event belongs to another target/session."""


class StaleStateRevisionError(RuntimeControlError):
    """A command was based on an older or otherwise different state."""

    def __init__(self, expected_revision: int, actual_revision: int):
        self.expected_revision = expected_revision
        self.actual_revision = actual_revision
        super().__init__(
            "stale state revision: "
            f"expected {expected_revision}, actual {actual_revision}"
        )


class OutOfOrderControlEventError(RuntimeControlError):
    """A control event is duplicated, stale or skips an event sequence."""


class CapabilityEffect(str, Enum):
    """Whether invoking a capability can change the controlled target."""

    READ_ONLY = "read_only"
    SIDE_EFFECTING = "side_effecting"


class AckStatus(str, Enum):
    """Owner-confirmed command processing state."""

    RECEIVED = "received"
    ACCEPTED = "accepted"
    APPLIED = "applied"
    REJECTED = "rejected"
    FAILED = "failed"


def _required_text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


def _optional_text(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    return _required_text(value, field_name)


def _mapping_copy(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    return freeze_portable_mapping(value, field_name, error_type=ContractValidationError)


def _non_negative(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContractValidationError(f"{field_name} must be a non-negative integer")
    return value


def _positive(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ContractValidationError(f"{field_name} must be a positive integer")
    return value


@dataclass(frozen=True, slots=True)
class ControlCapabilityDescriptor:
    """An exact operation explicitly advertised by a target owner."""

    capability_id: str
    version: str
    effect: CapabilityEffect
    command_payload_schema: Mapping[str, Any] = field(default_factory=dict)
    acknowledgement_statuses: tuple[AckStatus, ...] = (
        AckStatus.RECEIVED,
        AckStatus.ACCEPTED,
        AckStatus.APPLIED,
        AckStatus.REJECTED,
        AckStatus.FAILED,
    )
    allowed_target_states: tuple[str, ...] = ()
    safety_metadata: Mapping[str, Any] = field(default_factory=dict)
    available: bool = True
    unavailable_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "capability_id", _required_text(self.capability_id, "capability_id")
        )
        object.__setattr__(self, "version", _required_text(self.version, "version"))
        try:
            effect = CapabilityEffect(self.effect)
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(
                f"unknown capability effect: {self.effect}"
            ) from exc
        object.__setattr__(self, "effect", effect)

        statuses: list[AckStatus] = []
        for status in self.acknowledgement_statuses:
            try:
                normalized = AckStatus(status)
            except (TypeError, ValueError) as exc:
                raise ContractValidationError(f"unknown ack status: {status}") from exc
            if normalized in statuses:
                raise ContractValidationError(
                    f"duplicate acknowledgement status: {normalized.value}"
                )
            statuses.append(normalized)
        if not statuses:
            raise ContractValidationError("acknowledgement_statuses must not be empty")
        object.__setattr__(self, "acknowledgement_statuses", tuple(statuses))

        states = tuple(
            _required_text(state, "allowed_target_states item")
            for state in self.allowed_target_states
        )
        if len(states) != len(set(states)):
            raise ContractValidationError("allowed_target_states contains duplicates")
        object.__setattr__(self, "allowed_target_states", states)
        object.__setattr__(
            self,
            "command_payload_schema",
            _mapping_copy(self.command_payload_schema, "command_payload_schema"),
        )
        object.__setattr__(
            self,
            "safety_metadata",
            _mapping_copy(self.safety_metadata, "safety_metadata"),
        )

        reason = _optional_text(self.unavailable_reason, "unavailable_reason")
        if not self.available and reason is None:
            raise ContractValidationError(
                "an unavailable capability requires unavailable_reason"
            )
        if self.available and reason is not None:
            raise ContractValidationError(
                "an available capability cannot have unavailable_reason"
            )
        object.__setattr__(self, "unavailable_reason", reason)


@dataclass(frozen=True, slots=True)
class RuntimeTargetDescriptor:
    """Owner-published identity, readiness and exact control surface."""

    target_kind: str
    target_instance_id: str
    owner_id: str
    display_name: str
    state_schema_version: str
    capabilities: tuple[ControlCapabilityDescriptor, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    available: bool = True
    ready: bool = True
    unavailable_reason: str | None = None
    contract_version: str = CORE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "target_kind",
            "target_instance_id",
            "owner_id",
            "display_name",
            "state_schema_version",
            "contract_version",
        ):
            object.__setattr__(
                self, field_name, _required_text(getattr(self, field_name), field_name)
            )

        capabilities = tuple(self.capabilities)
        identities = [
            (capability.capability_id, capability.version)
            for capability in capabilities
        ]
        if len(identities) != len(set(identities)):
            raise ContractValidationError(
                "capabilities contain duplicate id/version pairs"
            )
        object.__setattr__(self, "capabilities", capabilities)
        object.__setattr__(self, "metadata", _mapping_copy(self.metadata, "metadata"))

        reason = _optional_text(self.unavailable_reason, "unavailable_reason")
        if not self.available and reason is None:
            raise ContractValidationError(
                "an unavailable target requires unavailable_reason"
            )
        if self.available and reason is not None:
            raise ContractValidationError(
                "an available target cannot have unavailable_reason"
            )
        if not self.available and self.ready:
            raise ContractValidationError(
                "an unavailable target cannot be marked ready"
            )
        object.__setattr__(self, "unavailable_reason", reason)


@dataclass(frozen=True, slots=True)
class RuntimeSessionRef:
    """Transient attachment identity and its last observed state revision."""

    target_instance_id: str
    session_id: str
    state_revision: int
    backend_contract_version: str

    def __post_init__(self) -> None:
        for field_name in (
            "target_instance_id",
            "session_id",
            "backend_contract_version",
        ):
            object.__setattr__(
                self, field_name, _required_text(getattr(self, field_name), field_name)
            )
        object.__setattr__(
            self,
            "state_revision",
            _non_negative(self.state_revision, "state_revision"),
        )


@dataclass(frozen=True, slots=True)
class ControlCommandEnvelope:
    """A command addressed to one exact session and capability version."""

    command_id: str
    correlation_id: str
    session: RuntimeSessionRef
    capability_id: str
    capability_version: str
    expected_state_revision: int
    payload: Mapping[str, Any] = field(default_factory=dict)
    issued_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    clock_domain: str = "utc"
    contract_version: str = CORE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "command_id",
            "correlation_id",
            "capability_id",
            "capability_version",
            "clock_domain",
            "contract_version",
        ):
            object.__setattr__(
                self, field_name, _required_text(getattr(self, field_name), field_name)
            )
        revision = _non_negative(
            self.expected_state_revision, "expected_state_revision"
        )
        if revision != self.session.state_revision:
            raise ContractValidationError(
                "expected_state_revision must match session.state_revision"
            )
        object.__setattr__(self, "expected_state_revision", revision)
        object.__setattr__(self, "payload", _mapping_copy(self.payload, "payload"))
        if not isinstance(self.issued_at, datetime):
            raise ContractValidationError("issued_at must be a datetime")
        if self.issued_at.utcoffset() is None:
            raise ContractValidationError("issued_at must include a timezone")


@dataclass(frozen=True, slots=True)
class ControlAck:
    """The target owner's acknowledgement of a command."""

    command_id: str
    correlation_id: str
    status: AckStatus
    resulting_state_revision: int
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    owner_result_ref: str | None = None
    contract_version: str = CORE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in ("command_id", "correlation_id", "contract_version"):
            object.__setattr__(
                self, field_name, _required_text(getattr(self, field_name), field_name)
            )
        try:
            status = AckStatus(self.status)
        except (TypeError, ValueError) as exc:
            raise ContractValidationError(f"unknown ack status: {self.status}") from exc
        object.__setattr__(self, "status", status)
        object.__setattr__(
            self,
            "resulting_state_revision",
            _non_negative(self.resulting_state_revision, "resulting_state_revision"),
        )
        object.__setattr__(
            self,
            "diagnostics",
            _mapping_copy(self.diagnostics, "diagnostics"),
        )
        object.__setattr__(
            self,
            "owner_result_ref",
            _optional_text(self.owner_result_ref, "owner_result_ref"),
        )


@dataclass(frozen=True, slots=True)
class RuntimeStateSnapshot:
    """Revision-bound target state confirmed by its owner."""

    session: RuntimeSessionRef
    state_schema_version: str
    state: Mapping[str, Any] = field(default_factory=dict)
    available: bool = True
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = CORE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "state_schema_version",
            _required_text(self.state_schema_version, "state_schema_version"),
        )
        object.__setattr__(
            self,
            "contract_version",
            _required_text(self.contract_version, "contract_version"),
        )
        object.__setattr__(self, "state", _mapping_copy(self.state, "state"))
        object.__setattr__(
            self,
            "diagnostics",
            _mapping_copy(self.diagnostics, "diagnostics"),
        )


@dataclass(frozen=True, slots=True)
class RuntimeControlEvent:
    """An ordered, bounded control-plane event from one attached session."""

    target_instance_id: str
    session_id: str
    sequence: int
    event_type: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    correlation_id: str | None = None
    command_id: str | None = None
    emitted_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    contract_version: str = CORE_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "target_instance_id",
            "session_id",
            "event_type",
            "contract_version",
        ):
            object.__setattr__(
                self, field_name, _required_text(getattr(self, field_name), field_name)
            )
        object.__setattr__(self, "sequence", _positive(self.sequence, "sequence"))
        object.__setattr__(self, "payload", _mapping_copy(self.payload, "payload"))
        object.__setattr__(
            self,
            "correlation_id",
            _optional_text(self.correlation_id, "correlation_id"),
        )
        object.__setattr__(
            self, "command_id", _optional_text(self.command_id, "command_id")
        )
        if not isinstance(self.emitted_at, datetime):
            raise ContractValidationError("emitted_at must be a datetime")
        if self.emitted_at.utcoffset() is None:
            raise ContractValidationError("emitted_at must include a timezone")


def require_capability(
    target: RuntimeTargetDescriptor,
    capability_id: str,
    capability_version: str,
) -> ControlCapabilityDescriptor:
    """Resolve only an exact, currently available capability."""

    requested_id = _required_text(capability_id, "capability_id")
    requested_version = _required_text(capability_version, "capability_version")
    for capability in target.capabilities:
        if (
            capability.capability_id == requested_id
            and capability.version == requested_version
        ):
            if not capability.available:
                raise CapabilityUnavailableError(
                    f"capability {requested_id}@{requested_version} is unavailable: "
                    f"{capability.unavailable_reason}"
                )
            return capability
    raise UnsupportedCapabilityError(
        f"target does not advertise {requested_id}@{requested_version}"
    )


def ensure_current_revision(expected_revision: int, actual_revision: int) -> None:
    """Reject commands based on a state revision other than the owner's."""

    expected = _non_negative(expected_revision, "expected_revision")
    actual = _non_negative(actual_revision, "actual_revision")
    if expected != actual:
        raise StaleStateRevisionError(expected, actual)


def validate_command_route(
    target: RuntimeTargetDescriptor,
    command: ControlCommandEnvelope,
    *,
    actual_state_revision: int,
) -> ControlCapabilityDescriptor:
    """Validate target identity, revision and exact capability routing.

    Payload semantics and authorization remain the backend owner's
    responsibility; this function deliberately grants no execution right.
    """

    if not target.available or not target.ready:
        reason = target.unavailable_reason or "target is not ready"
        raise TargetUnavailableError(reason)
    if command.session.target_instance_id != target.target_instance_id:
        raise TargetIdentityMismatchError(
            "command session belongs to a different target instance"
        )
    if command.session.backend_contract_version != target.contract_version:
        raise TargetIdentityMismatchError(
            "session backend contract version does not match target contract"
        )
    ensure_current_revision(command.expected_state_revision, actual_state_revision)
    return require_capability(target, command.capability_id, command.capability_version)


def validate_next_event(
    session: RuntimeSessionRef,
    previous_sequence: int,
    event: RuntimeControlEvent,
) -> None:
    """Require exact session identity and contiguous event ordering."""

    previous = _non_negative(previous_sequence, "previous_sequence")
    if (
        event.target_instance_id != session.target_instance_id
        or event.session_id != session.session_id
    ):
        raise TargetIdentityMismatchError(
            "control event belongs to a different target or session"
        )
    expected = previous + 1
    if event.sequence != expected:
        raise OutOfOrderControlEventError(
            f"expected control event sequence {expected}, got {event.sequence}"
        )
