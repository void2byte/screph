"""Typed contract for the controlled application update flow."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class UpdateFlowStatus(str, Enum):
    PREPARING = "preparing"
    STARTED = "started"
    CANCELLED = "cancelled"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    DISCOVERY_FAILED = "discovery_failed"


@dataclass(frozen=True)
class UpdateFlowResult:
    status: UpdateFlowStatus
    message: str

    @property
    def started(self) -> bool:
        return self.status is UpdateFlowStatus.STARTED


class UpdateDiscoveryError(RuntimeError):
    """Raised when safety-relevant application state cannot be inspected."""
