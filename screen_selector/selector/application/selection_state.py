"""Transient, Qt-free selection state for Selector interaction surfaces."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)


_SET_KINDS = frozenset(
    {
        SelectionSubjectKind.ELEMENT,
        SelectionSubjectKind.FEATURE,
    }
)


class SelectorSelectionState:
    """Own one active subject and an ordered, non-persistent selection set."""

    def __init__(self) -> None:
        self._active = SelectionSubject.none()
        self._selection_set: list[SelectionSubject] = []
        self._anchor = SelectionSubject.none()

    @property
    def active(self) -> SelectionSubject:
        return self._active

    @property
    def selection_set(self) -> tuple[SelectionSubject, ...]:
        return tuple(self._selection_set)

    @property
    def anchor(self) -> SelectionSubject:
        return self._anchor

    def set_active(self, subject: SelectionSubject | None) -> bool:
        normalized = subject or SelectionSubject.none()
        if normalized == self._active:
            return False
        self._active = normalized
        return True

    def replace_selection_set(
        self,
        subjects: Iterable[SelectionSubject],
        *,
        anchor: SelectionSubject | None = None,
    ) -> bool:
        normalized = _ordered_selection_subjects(subjects)
        resolved_anchor = anchor or SelectionSubject.none()
        if resolved_anchor not in normalized:
            resolved_anchor = normalized[-1] if normalized else SelectionSubject.none()
        if normalized == self._selection_set and resolved_anchor == self._anchor:
            return False
        self._selection_set = normalized
        self._anchor = resolved_anchor
        return True

    def toggle(self, subject: SelectionSubject) -> bool:
        normalized = _selection_subject(subject)
        next_subjects = list(self._selection_set)
        if normalized in next_subjects:
            next_subjects.remove(normalized)
            anchor = self._anchor if self._anchor != normalized else None
        else:
            next_subjects.append(normalized)
            anchor = normalized
        return self.replace_selection_set(next_subjects, anchor=anchor)

    def clear_selection_set(self) -> bool:
        return self.replace_selection_set(())

    def prune(self, exists: Callable[[SelectionSubject], bool]) -> bool:
        return self.replace_selection_set(
            (subject for subject in self._selection_set if exists(subject)),
            anchor=self._anchor,
        )

    def ids(self, kind: SelectionSubjectKind) -> list[str]:
        return [subject.id for subject in self._selection_set if subject.kind == kind]


def _ordered_selection_subjects(
    subjects: Iterable[SelectionSubject],
) -> list[SelectionSubject]:
    result: list[SelectionSubject] = []
    for subject in subjects:
        normalized = _selection_subject(subject)
        if normalized not in result:
            result.append(normalized)
    return result


def _selection_subject(subject: SelectionSubject) -> SelectionSubject:
    if not isinstance(subject, SelectionSubject):
        raise TypeError("SelectionSet accepts SelectionSubject values only")
    if subject.kind not in _SET_KINDS or subject.is_none:
        raise ValueError("SelectionSet accepts non-empty element/feature subjects only")
    return subject


__all__ = ["SelectorSelectionState"]
