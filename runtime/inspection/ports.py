"""Transport-neutral ports for Run and inspect inspection data."""

from __future__ import annotations

from typing import Callable, Protocol, runtime_checkable

from .contracts import (
    EphemeralPayloadHandle,
    RuntimeChannelDescriptor,
    RuntimeChannelSample,
    RuntimeInspectionSnapshot,
)

RuntimeInspectionObserver = Callable[[RuntimeInspectionSnapshot], None]


@runtime_checkable
class InspectionSubscription(Protocol):
    """Successful close proves release; failed close retains an idempotent retry owner."""
    def close(self) -> None:
        """Stop snapshot delivery. Repeated calls must be safe."""
        ...


@runtime_checkable
class RuntimeInspectionPort(Protocol):
    """Read-only port consumed by Run and inspect."""

    def snapshot(self, session_id: str) -> RuntimeInspectionSnapshot: ...

    def subscribe(
        self,
        session_id: str,
        observer: RuntimeInspectionObserver,
    ) -> InspectionSubscription: ...

    def resolve_payload(self, handle: EphemeralPayloadHandle) -> bytes: ...


@runtime_checkable
class RuntimeInspectionPublisher(Protocol):
    """Owner-side publication port; it grants no control capability."""

    def register_session(
        self,
        session_id: str,
        channels: tuple[RuntimeChannelDescriptor, ...],
    ) -> RuntimeInspectionSnapshot: ...

    def publish(self, sample: RuntimeChannelSample) -> RuntimeInspectionSnapshot: ...

    def close_session(self, session_id: str) -> None: ...


__all__ = [
    "InspectionSubscription",
    "RuntimeInspectionObserver",
    "RuntimeInspectionPort",
    "RuntimeInspectionPublisher",
]
