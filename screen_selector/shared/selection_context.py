"""Cross-module identity for Selector-owned image selections.

The token is deliberately Qt-free.  Selector provides the canonical element
and geometry revision, Capture provides source/timeline identity, and CV stores
the immutable snapshot with derived results.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping


SELECTION_CONTEXT_SCHEMA_VERSION = "selection-context.v1"


@dataclass(frozen=True, slots=True)
class SelectionContextToken:
    project_ref: str = ""
    element_id: str = ""
    geometry_revision: int = 0
    source_revision: int = 0
    source_ref: str = ""
    frame_ref: str = ""
    timeline_id: str = ""
    timeline_revision: int = 0
    frame_index: int = -1
    schema_version: str = SELECTION_CONTEXT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("geometry_revision", "source_revision", "timeline_revision"):
            if int(getattr(self, name)) < 0:
                raise ValueError(f"{name} must be non-negative")
        if int(self.frame_index) < -1:
            raise ValueError("frame_index must be -1 or non-negative")

    @property
    def subject_key(self) -> tuple[str, str]:
        return str(self.project_ref or ""), str(self.element_id or "")

    @property
    def stable_key(self) -> str:
        values = (
            self.project_ref,
            self.element_id,
            self.geometry_revision,
            self.source_revision,
            self.source_ref,
            self.frame_ref,
            self.timeline_id,
            self.timeline_revision,
            self.frame_index,
        )
        return "|".join(str(value) for value in values)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_value(cls, value: object) -> "SelectionContextToken":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            return cls()
        raw_frame_index = value.get("frame_index", -1)
        frame_index = -1 if raw_frame_index is None else int(raw_frame_index)
        return cls(
            project_ref=str(value.get("project_ref") or ""),
            element_id=str(value.get("element_id") or ""),
            geometry_revision=int(value.get("geometry_revision") or 0),
            source_revision=int(value.get("source_revision") or 0),
            source_ref=str(value.get("source_ref") or ""),
            frame_ref=str(value.get("frame_ref") or ""),
            timeline_id=str(value.get("timeline_id") or ""),
            timeline_revision=int(value.get("timeline_revision") or 0),
            frame_index=frame_index,
            schema_version=str(
                value.get("schema_version") or SELECTION_CONTEXT_SCHEMA_VERSION
            ),
        )

    def stale_reason_against(self, current: object) -> str:
        other = self.from_value(current)
        if self.project_ref != other.project_ref:
            return "project_changed"
        if self.element_id != other.element_id:
            return "selection_changed"
        if self.geometry_revision != other.geometry_revision:
            return "geometry_changed"
        if (
            self.source_revision != other.source_revision
            or self.source_ref != other.source_ref
            or self.frame_ref != other.frame_ref
        ):
            return "source_changed"
        if (
            self.timeline_id != other.timeline_id
            or self.timeline_revision != other.timeline_revision
            or self.frame_index != other.frame_index
        ):
            return "timeline_changed"
        return ""


@dataclass(frozen=True, slots=True)
class SelectionContextChange:
    reason: str
    previous: SelectionContextToken
    current: SelectionContextToken
    affected_element_ids: tuple[str, ...] = ()
    refresh_targets: tuple[str, ...] = ()

    @property
    def is_current(self) -> bool:
        return not self.previous.stale_reason_against(self.current)

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": str(self.reason or ""),
            "previous": self.previous.to_dict(),
            "current": self.current.to_dict(),
            "affected_element_ids": list(self.affected_element_ids),
            "refresh_targets": list(self.refresh_targets),
        }
