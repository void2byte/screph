"""Preflight SelectionSet refs before one canonical bulk mutation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)


@dataclass(frozen=True)
class BulkMutationPlan:
    subjects: tuple[SelectionSubject, ...]
    element_ids: tuple[str, ...]
    feature_ids: tuple[str, ...]
    conflicts: tuple[str, ...]

    @property
    def can_apply(self) -> bool:
        return bool(self.subjects) and not self.conflicts


class BulkMutationPlanner:
    """Resolve an ordered SelectionSet against the current object revision."""

    def plan(
        self,
        subjects: Iterable[SelectionSubject],
        *,
        available_ids: Mapping[SelectionSubjectKind, set[str]],
        blocked_subjects: Mapping[SelectionSubject, str] | None = None,
    ) -> BulkMutationPlan:
        resolved: list[SelectionSubject] = []
        conflicts: list[str] = []
        blockers = dict(blocked_subjects or {})
        for subject in subjects:
            if subject in resolved:
                continue
            if subject.kind not in {
                SelectionSubjectKind.ELEMENT,
                SelectionSubjectKind.FEATURE,
            }:
                conflicts.append(f"unsupported_kind:{subject.kind.value}:{subject.id}")
                continue
            if subject.id not in available_ids.get(subject.kind, set()):
                conflicts.append(f"missing:{subject.kind.value}:{subject.id}")
                continue
            blocked_reason = str(blockers.get(subject) or "").strip()
            if blocked_reason:
                conflicts.append(
                    f"blocked:{subject.kind.value}:{subject.id}:{blocked_reason}"
                )
                continue
            resolved.append(subject)
        return BulkMutationPlan(
            subjects=tuple(resolved),
            element_ids=tuple(
                subject.id
                for subject in resolved
                if subject.kind == SelectionSubjectKind.ELEMENT
            ),
            feature_ids=tuple(
                subject.id
                for subject in resolved
                if subject.kind == SelectionSubjectKind.FEATURE
            ),
            conflicts=tuple(conflicts),
        )


__all__ = ["BulkMutationPlan", "BulkMutationPlanner"]
