from __future__ import annotations

import copy
from collections.abc import Callable, Mapping

from screen_selector.selector.domain.markup_groups import MarkupGroup
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind


class MarkupGroupService:
    """Single mutation boundary for selector-owned canonical markup groups."""

    def __init__(
        self,
        *,
        groups_map: dict[str, MarkupGroup],
        elements_map: Mapping[str, object],
        features_map: Mapping[str, object],
        mutation_guard: Callable[..., bool] | None = None,
    ) -> None:
        self.groups_map = groups_map
        self.elements_map = elements_map
        self.features_map = features_map
        self.mutation_guard = mutation_guard

    def add(self, group: MarkupGroup) -> MarkupGroup:
        stored = self._validated_copy(group)
        if stored.id in self.groups_map:
            raise ValueError(f"Canonical markup group id already exists: {stored.id}")
        self._require_members(stored)
        self._require_mutation(stored, "add_markup_group")
        self.groups_map[stored.id] = stored
        return stored

    def update(self, group: MarkupGroup) -> MarkupGroup:
        stored = self._validated_copy(group)
        if stored.id not in self.groups_map:
            raise ValueError(f"Canonical markup group is missing: {stored.id}")
        self._require_members(stored)
        self._require_mutation(
            stored,
            "update_markup_group",
            previous=self.groups_map[stored.id],
        )
        self.groups_map[stored.id] = stored
        return stored

    def remove(self, group_id: str) -> MarkupGroup:
        normalized = str(group_id or "").strip()
        group = self.groups_map.get(normalized)
        if group is None:
            raise ValueError(f"Canonical markup group is missing: {normalized}")
        self._require_mutation(group, "remove_markup_group")
        return self.groups_map.pop(normalized)

    @staticmethod
    def _require_group(group: MarkupGroup) -> None:
        if not isinstance(group, MarkupGroup):
            raise TypeError("MarkupGroupService requires MarkupGroup values.")

    @classmethod
    def _validated_copy(cls, group: MarkupGroup) -> MarkupGroup:
        cls._require_group(group)
        stored = copy.deepcopy(group)
        stored.__post_init__()
        return stored

    def _require_members(self, group: MarkupGroup) -> None:
        missing = []
        for member in group.members:
            owner = (
                self.elements_map
                if member.target_kind == SelectionSubjectKind.ELEMENT
                else self.features_map
            )
            if member.target_ref not in owner:
                missing.append(f"{member.target_kind.value}:{member.target_ref}")
        if missing:
            raise ValueError(
                "Canonical markup group references missing members: "
                + ", ".join(missing)
            )

    def _require_mutation(
        self,
        group: MarkupGroup,
        operation: str,
        *,
        previous: MarkupGroup | None = None,
    ) -> None:
        if self.mutation_guard is None:
            return
        refs = list(
            dict.fromkeys(
                [
                    *(member.ref for member in (previous.members if previous else ())),
                    *(member.ref for member in group.members),
                ]
            )
        )
        if not bool(self.mutation_guard(refs, operation=operation)):
            raise PermissionError(
                f"Canonical markup group mutation is blocked: {operation}"
            )


__all__ = ["MarkupGroupService"]
