"""Window-level contracts consumed by desktop composition."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class SelectorShutdownParticipant(Protocol):
    def has_unsaved_project_changes(self) -> bool: ...

    def save_project_for_update(self) -> bool: ...

    def close_for_update(self) -> bool: ...
