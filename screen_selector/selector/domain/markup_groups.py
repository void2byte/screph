from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .selection_subject import SelectionSubjectKind


@dataclass(frozen=True)
class MarkupGroupMember:
    """Typed reference from a canonical group to selector-owned markup."""

    target_kind: SelectionSubjectKind
    target_ref: str
    role: str = "member"
    sequence_index: int | None = None
    properties: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        kind = self.target_kind
        if isinstance(kind, str):
            try:
                kind = SelectionSubjectKind(kind)
            except ValueError as exc:
                raise ValueError(
                    f"Unsupported markup group member kind: {kind!r}."
                ) from exc
        if kind not in {
            SelectionSubjectKind.ELEMENT,
            SelectionSubjectKind.FEATURE,
        }:
            raise ValueError(
                "Markup group members must reference canonical elements or features."
            )
        target_ref = str(self.target_ref or "").strip()
        if not target_ref:
            raise ValueError("Markup group member target_ref is required.")
        role = str(self.role or "member").strip() or "member"
        sequence_index = self.sequence_index
        if sequence_index is not None:
            try:
                sequence_index = int(sequence_index)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "Markup group member sequence_index must be an integer."
                ) from exc
            if sequence_index < 0:
                raise ValueError(
                    "Markup group member sequence_index must be non-negative."
                )
        properties = _json_mapping(self.properties, "member properties")
        object.__setattr__(self, "target_kind", kind)
        object.__setattr__(self, "target_ref", target_ref)
        object.__setattr__(self, "role", role)
        object.__setattr__(self, "sequence_index", sequence_index)
        object.__setattr__(self, "properties", properties)

    @property
    def ref(self) -> tuple[str, str]:
        return self.target_kind.value, self.target_ref


@dataclass
class MarkupGroup:
    """Selector-owned canonical aggregate of existing markup subjects."""

    id: str
    name: str
    group_kind: str = "collection"
    members: tuple[MarkupGroupMember, ...] = ()
    description_human: str = ""
    type_namespace: str = ""
    type_catalog_id: str = ""
    type_id: str = ""
    properties: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.id = str(self.id or "").strip()
        self.name = str(self.name or "").strip()
        self.group_kind = str(self.group_kind or "collection").strip()
        self.description_human = str(self.description_human or "")
        self.type_namespace = str(self.type_namespace or "").strip()
        self.type_catalog_id = str(self.type_catalog_id or "").strip()
        self.type_id = str(self.type_id or "").strip()
        if not self.id:
            raise ValueError("Markup group id is required.")
        if not self.name:
            raise ValueError("Markup group name is required.")
        if not self.group_kind:
            raise ValueError("Markup group kind is required.")
        members = tuple(
            item
            if isinstance(item, MarkupGroupMember)
            else markup_group_member_from_mapping(item)
            for item in tuple(self.members or ())
        )
        if not members:
            raise ValueError("Markup group requires at least one canonical member.")
        refs = [item.ref for item in members]
        if len(refs) != len(set(refs)):
            raise ValueError("Markup group member refs must be unique.")
        sequence_indexes = [
            item.sequence_index
            for item in members
            if item.sequence_index is not None
        ]
        if len(sequence_indexes) != len(set(sequence_indexes)):
            raise ValueError(
                "Markup group member sequence_index values must be unique."
            )
        self.members = members
        self.properties = _json_mapping(self.properties, "properties")


def markup_group_member_from_mapping(value: object) -> MarkupGroupMember:
    if not isinstance(value, Mapping):
        raise ValueError("Markup group member must be an object.")
    return MarkupGroupMember(
        target_kind=str(value.get("target_kind") or value.get("kind") or ""),
        target_ref=str(value.get("target_ref") or value.get("id") or ""),
        role=str(value.get("role") or "member"),
        sequence_index=value.get("sequence_index"),
        properties=dict(value.get("properties", {}) or {}),
    )


def _json_mapping(value: object, field_name: str) -> dict[str, Any]:
    if value in (None, ""):
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"Markup group {field_name} must be an object.")
    return dict(value)


__all__ = ["MarkupGroup", "MarkupGroupMember", "markup_group_member_from_mapping"]
