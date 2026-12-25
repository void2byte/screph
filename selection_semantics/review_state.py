"""Ephemeral preconditions for one reviewed Selector invocation."""

from __future__ import annotations

from dataclasses import dataclass
from weakref import ReferenceType


@dataclass(frozen=True)
class SemanticReviewState:
    digest: str
    project_generation: int
    source_revision: int
    source_token: str
    target_refs: tuple[tuple[str, str], ...]
    owners: tuple[ReferenceType, ...]

    def matches(self, current: "SemanticReviewState") -> bool:
        return (
            self.digest == current.digest
            and len(self.owners) == len(current.owners)
            and all(
                old() is not None and old() is new()
                for old, new in zip(self.owners, current.owners)
            )
        )

    def to_dict(self) -> dict:
        return {
            "state_digest": self.digest,
            "project_generation": self.project_generation,
            "source_revision": self.source_revision,
            "source_token": self.source_token,
            "target_refs": [
                {"kind": kind, "id": identity} for kind, identity in self.target_refs
            ],
        }
