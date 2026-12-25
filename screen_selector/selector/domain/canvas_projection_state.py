"""Public immutable projection identity exposed by a Canvas view."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CanvasViewProjectionState:
    pane_id: str
    read_only: bool
    source_revision: int
    context_revision: int
    render_revision: int

    def matches(self, *, source_revision: int, context_revision: int) -> bool:
        return bool(
            self.source_revision == int(source_revision)
            and self.context_revision == int(context_revision)
        )
