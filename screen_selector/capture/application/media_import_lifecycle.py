"""Qt-free authority for synchronous and asynchronous source replacement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from ..domain.frame_manager import FrameManager


@dataclass(frozen=True, slots=True)
class MediaImportCommit:
    expected_timeline_id: str
    expected_timeline_revision: int
    on_committed: Callable[[], None]

    def matches(self, frame_manager: FrameManager) -> bool:
        return (
            frame_manager.timeline_id == self.expected_timeline_id
            and frame_manager.timeline_revision == self.expected_timeline_revision
        )


@dataclass(frozen=True, slots=True)
class MediaImportOperation:
    generation: int


@dataclass(frozen=True, slots=True)
class PendingMediaImport:
    operation: MediaImportOperation
    job_id: int
    focus_frame_index: int | None
    timeline_identity: tuple[str, int] | None
    commit: MediaImportCommit | None


class MediaImportLifecycle:
    """One operation remains authoritative across callbacks and job completion.

    Finishing an async job clears its pending entry, but keeps its operation
    current while completion notifications run. A replacement or cancellation
    revokes both synchronous and asynchronous callers with the same token.
    """

    def __init__(self) -> None:
        self.operation = MediaImportOperation(0)
        self.pending: PendingMediaImport | None = None

    def begin(self) -> MediaImportOperation:
        self.operation = MediaImportOperation(self.operation.generation + 1)
        return self.operation

    def is_current(self, operation: MediaImportOperation) -> bool:
        return self.operation is operation

    def is_pending(self, pending: PendingMediaImport) -> bool:
        return self.pending is pending and self.is_current(pending.operation)

    def take_pending(self) -> PendingMediaImport | None:
        pending, self.pending = self.pending, None
        return pending
