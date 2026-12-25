"""Qt-free port for resolving source selections."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from .contracts import SourceSpec, SourceTimingMode


class SourceResolutionError(RuntimeError):
    """An owner could not resolve the requested source exactly."""


class SourceResolutionCancelled(SourceResolutionError):
    """Source hashing/probing was cancelled before an exact spec existed."""


@runtime_checkable
class SourceResolver(Protocol):
    """Owner port for resolving user selections into immutable source specs."""

    @property
    def provider_id(self) -> str: ...

    def supported_file_extensions(self) -> tuple[str, ...]: ...

    def resolve_file(
        self,
        path: str,
        *,
        timing: SourceTimingMode,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> SourceSpec: ...

    def snapshot_current(self) -> SourceSpec: ...


__all__ = [
    "SourceResolutionCancelled",
    "SourceResolutionError",
    "SourceResolver",
]
