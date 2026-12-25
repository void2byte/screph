"""Stable contracts for capability definitions, probes, and snapshots."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any, Protocol, runtime_checkable

from .redaction import sanitize_evidence_facts


CAPABILITY_SCHEMA_VERSION = "0.1.0"
_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]*$")


class CapabilityState(str, Enum):
    READY = "ready"
    NEEDS_SETUP = "needs_setup"
    BLOCKED = "blocked"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"
    CHECKING = "checking"
    ERROR = "error"


class ProbeClass(str, Enum):
    PASSIVE = "passive"
    PASSIVE_IO = "passive_io"
    ACTIVE_LOCAL = "active_local"
    NETWORK = "network"


@dataclass(frozen=True, slots=True)
class CapabilityDefinition:
    capability_id: str
    title: str
    category: str
    owner_id: str
    description: str = ""
    maturity: str = "active"
    required_capability_ids: tuple[str, ...] = ()
    optional_capability_ids: tuple[str, ...] = ()
    repair_action_ids: tuple[str, ...] = ()
    task_ids: tuple[str, ...] = ()
    schema_version: str = CAPABILITY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.capability_id, field_name="capability_id")
        _validate_id(self.owner_id, field_name="owner_id")
        if not str(self.title or "").strip():
            raise ValueError("Capability title must not be empty.")
        if not str(self.category or "").strip():
            raise ValueError("Capability category must not be empty.")
        for dependency_id in (
            *self.required_capability_ids,
            *self.optional_capability_ids,
        ):
            _validate_id(dependency_id, field_name="dependency capability id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capability_id": self.capability_id,
            "title": self.title,
            "description": self.description,
            "category": self.category,
            "owner_id": self.owner_id,
            "maturity": self.maturity,
            "required_capability_ids": list(self.required_capability_ids),
            "optional_capability_ids": list(self.optional_capability_ids),
            "repair_action_ids": list(self.repair_action_ids),
            "task_ids": list(self.task_ids),
        }


@dataclass(frozen=True, slots=True)
class CapabilityBlocker:
    code: str
    message: str
    severity: str = "error"
    source_id: str = ""
    repair_action_id: str = ""
    retryable: bool = True

    def __post_init__(self) -> None:
        _validate_id(self.code, field_name="blocker code")
        if self.source_id:
            _validate_id(self.source_id, field_name="blocker source_id")

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "source_id": self.source_id,
            "repair_action_id": self.repair_action_id,
            "retryable": self.retryable,
        }


@dataclass(frozen=True, slots=True)
class CapabilityEvidence:
    probe_id: str
    facts: Mapping[str, Any] = field(default_factory=dict)
    probe_version: str = "1"

    def __post_init__(self) -> None:
        _validate_id(self.probe_id, field_name="probe_id")
        object.__setattr__(
            self,
            "facts",
            sanitize_evidence_facts(dict(self.facts or {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "probe_version": self.probe_version,
            "facts": dict(self.facts),
        }


@dataclass(frozen=True, slots=True)
class CapabilitySnapshot:
    capability_id: str
    provider_id: str
    state: CapabilityState
    checked_at: str
    ttl_seconds: int = 300
    blockers: tuple[CapabilityBlocker, ...] = ()
    warnings: tuple[str, ...] = ()
    evidence: tuple[CapabilityEvidence, ...] = ()
    stale: bool = False
    incomplete: bool = False
    duration_ms: float = 0.0
    schema_version: str = CAPABILITY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.capability_id, field_name="capability_id")
        _validate_id(self.provider_id, field_name="provider_id")
        state = (
            self.state
            if isinstance(self.state, CapabilityState)
            else CapabilityState(str(self.state))
        )
        object.__setattr__(self, "state", state)
        object.__setattr__(self, "ttl_seconds", max(0, int(self.ttl_seconds)))
        object.__setattr__(self, "duration_ms", max(0.0, float(self.duration_ms)))

    @classmethod
    def unknown(
        cls,
        capability_id: str,
        provider_id: str,
        *,
        warning: str = "",
        incomplete: bool = True,
    ) -> "CapabilitySnapshot":
        return cls(
            capability_id=capability_id,
            provider_id=provider_id,
            state=CapabilityState.UNKNOWN,
            checked_at=utc_now_iso(),
            warnings=((warning,) if warning else ()),
            incomplete=incomplete,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "capability_id": self.capability_id,
            "provider_id": self.provider_id,
            "state": self.state.value,
            "checked_at": self.checked_at,
            "ttl_seconds": self.ttl_seconds,
            "blockers": [item.to_dict() for item in self.blockers],
            "warnings": list(self.warnings),
            "evidence": [item.to_dict() for item in self.evidence],
            "stale": self.stale,
            "incomplete": self.incomplete,
            "duration_ms": self.duration_ms,
        }

    def is_fresh(self, *, at: datetime | None = None) -> bool:
        """Assess the observation without probing or rewriting its evidence."""
        if self.stale:
            return False
        try:
            checked_at = datetime.fromisoformat(self.checked_at)
            now = at if at is not None else datetime.now(timezone.utc)
            if checked_at.utcoffset() is None or now.utcoffset() is None:
                return False
            age = (now - checked_at).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return False
        return 0 <= age < self.ttl_seconds

    def effective_state(self, *, at: datetime | None = None) -> CapabilityState:
        """Return current readiness separately from the recorded owner state."""
        if self.incomplete or not self.is_fresh(at=at):
            return CapabilityState.UNKNOWN
        return self.state


@dataclass(frozen=True, slots=True)
class ProbeRequest:
    probe_class: ProbeClass = ProbeClass.PASSIVE
    context: Mapping[str, Any] = field(default_factory=dict)
    is_cancelled: Callable[[], bool] = field(
        default=lambda: False,
        repr=False,
        compare=False,
    )


@runtime_checkable
class CapabilityProvider(Protocol):
    provider_id: str
    supported_probe_classes: frozenset[ProbeClass]

    def definitions(self) -> Sequence[CapabilityDefinition]:
        ...

    def probe(self, request: ProbeRequest) -> Sequence[CapabilitySnapshot]:
        ...


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_id(value: object, *, field_name: str) -> None:
    text = str(value or "").strip()
    if not text or _ID_PATTERN.fullmatch(text) is None:
        raise ValueError(
            f"{field_name} must use lowercase namespaced characters: {value!r}."
        )
