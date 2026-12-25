"""Owner-neutral pull ports for resolved sources."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .contracts import SourceFrame, SourceGap, SourceKind, SourceSpec

SourcePacket = SourceFrame | SourceGap


@runtime_checkable
class SourceSession(Protocol):
    @property
    def spec(self) -> SourceSpec: ...

    def read_next(self, timeout: float | None = None) -> SourcePacket | None: ...

    @property
    def cleanup_complete(self) -> bool:
        """Cached resource-release proof; inspection must not wait for I/O."""
        ...

    def request_stop(self, reason: str) -> None:
        """Request cancellation without native I/O or waiting for the reader."""
        ...

    def close(self, reason: str) -> None:
        """Request cancellation from any thread.

        The reading thread must also close the session in its finally block so
        providers can release thread-affine native resources on that owner.
        """
        ...


@runtime_checkable
class SourceProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    def supported_kinds(self) -> tuple[SourceKind, ...]: ...

    def open_source(
        self,
        spec: SourceSpec,
        *,
        session_id: str,
    ) -> SourceSession: ...


__all__ = [
    "SourcePacket",
    "SourceProvider",
    "SourceSession",
]
