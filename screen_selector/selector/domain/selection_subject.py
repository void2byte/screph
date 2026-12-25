from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class SelectionSubjectKind(str, Enum):
    NONE = "none"
    ELEMENT = "element"
    FEATURE = "feature"
    EDGE = "edge"
    MEASUREMENT = "measurement"


@dataclass(frozen=True)
class SelectionSubject:
    kind: SelectionSubjectKind = SelectionSubjectKind.NONE
    id: str = ""

    @classmethod
    def none(cls) -> "SelectionSubject":
        return cls()

    @classmethod
    def element(cls, subject_id: str | None) -> "SelectionSubject":
        value = str(subject_id or "").strip()
        kind = SelectionSubjectKind.ELEMENT
        return cls(
            kind if value else SelectionSubjectKind.NONE,
            value,
        )

    @classmethod
    def feature(cls, subject_id: str | None) -> "SelectionSubject":
        value = str(subject_id or "").strip()
        kind = SelectionSubjectKind.FEATURE
        return cls(
            kind if value else SelectionSubjectKind.NONE,
            value,
        )

    @classmethod
    def edge(cls, subject_id: str | None) -> "SelectionSubject":
        value = str(subject_id or "").strip()
        return cls(
            SelectionSubjectKind.EDGE if value else SelectionSubjectKind.NONE,
            value,
        )

    @classmethod
    def measurement(cls, subject_id: str | None) -> "SelectionSubject":
        value = str(subject_id or "").strip()
        kind = SelectionSubjectKind.MEASUREMENT
        return cls(
            kind if value else SelectionSubjectKind.NONE,
            value,
        )

    @property
    def is_none(self) -> bool:
        return self.kind == SelectionSubjectKind.NONE or not self.id
