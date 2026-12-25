"""Deterministic holdout selection that keeps correlated source samples together."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
from typing import Mapping, Sequence

from .image_draft import require_stable_id
from .source_evidence import parse_source_evidence_link


def stable_source_split_group_id(
    *,
    source_sha256: str = "",
    source_ref: str = "",
) -> str:
    """Build one group identity shared by direct and derived source imports."""

    digest = str(source_sha256 or "").strip().lower().removeprefix("sha256:")
    if len(digest) == 64 and all(
        character in "0123456789abcdef" for character in digest
    ):
        return f"source:{digest[:40]}"
    normalized_ref = str(source_ref or "").strip()
    if normalized_ref:
        digest = hashlib.sha256(normalized_ref.encode("utf-8")).hexdigest()
        return f"source:{digest[:40]}"
    raise ValueError("Stable source split grouping requires a digest or source ref")


@dataclass(frozen=True, slots=True)
class DatasetSplitGroup:
    group_id: str
    sample_ids: tuple[str, ...]
    class_ids: frozenset[str]

    def __post_init__(self) -> None:
        require_stable_id(self.group_id, "group_id")
        if not self.sample_ids:
            raise ValueError("A dataset split group must contain samples")
        for sample_id in self.sample_ids:
            require_stable_id(sample_id, "sample_id")
        if len(set(self.sample_ids)) != len(self.sample_ids):
            raise ValueError("Dataset split group sample IDs must be unique")
        for class_id in self.class_ids:
            require_stable_id(class_id, "class_id")

    @property
    def sample_count(self) -> int:
        return len(self.sample_ids)


def source_split_group_id(*, sample_id: str, source_ref: str) -> str:
    """Resolve an explicit evidence group or keep an ordinary image independent."""

    require_stable_id(sample_id, "sample_id")
    evidence = parse_source_evidence_link(source_ref)
    return evidence.split_group_id if evidence is not None else sample_id


def build_split_groups(
    sample_ids: Sequence[str],
    *,
    source_refs: Mapping[str, str],
    classes_by_sample: Mapping[str, set[str] | frozenset[str]],
) -> tuple[DatasetSplitGroup, ...]:
    members: dict[str, list[str]] = {}
    classes: dict[str, set[str]] = {}
    for sample_id in sample_ids:
        group_id = source_split_group_id(
            sample_id=sample_id,
            source_ref=source_refs[sample_id],
        )
        members.setdefault(group_id, []).append(sample_id)
        classes.setdefault(group_id, set()).update(classes_by_sample[sample_id])
    return tuple(
        DatasetSplitGroup(
            group_id=group_id,
            sample_ids=tuple(sorted(members[group_id])),
            class_ids=frozenset(classes[group_id]),
        )
        for group_id in sorted(members)
    )


def class_group_support(
    groups: Sequence[DatasetSplitGroup],
) -> Counter[str]:
    return Counter(class_id for group in groups for class_id in group.class_ids)


def select_holdout_groups(
    groups: Sequence[DatasetSplitGroup],
    *,
    available_group_ids: set[str],
    remaining_support: dict[str, int],
    required_classes: set[str],
    target_sample_count: int,
    minimum_remaining_support: int,
    minimum_remaining_group_count: int,
    seed: int,
) -> set[str] | None:
    """Select whole groups while retaining class and group support for later roles."""

    available = tuple(
        group for group in groups if group.group_id in available_group_ids
    )
    selected: set[str] = set()
    selected_sample_count = 0
    covered: set[str] = set()
    while selected_sample_count < target_sample_count or covered != required_classes:
        candidates = []
        for group in available:
            if group.group_id in selected:
                continue
            if (
                len(available_group_ids) - len(selected) - 1
                < minimum_remaining_group_count
            ):
                continue
            if any(
                remaining_support[class_id] <= minimum_remaining_support
                for class_id in group.class_ids
            ):
                continue
            gain = len(group.class_ids - covered)
            resulting_count = selected_sample_count + group.sample_count
            distance = abs(target_sample_count - resulting_count)
            digest = hashlib.sha256(
                f"{seed}\0{group.group_id}".encode("utf-8")
            ).digest()
            candidates.append(
                (-gain, distance, digest, group.group_id, group.sample_count)
            )
        if not candidates:
            return None
        _gain, _distance, _digest, group_id, sample_count = min(candidates)
        group = next(item for item in available if item.group_id == group_id)
        selected.add(group_id)
        selected_sample_count += sample_count
        covered.update(group.class_ids)
        for class_id in group.class_ids:
            remaining_support[class_id] -= 1
    return selected


def expand_group_roles(
    groups: Sequence[DatasetSplitGroup],
    *,
    validation_group_ids: set[str],
    test_group_ids: set[str],
) -> tuple[dict[str, str], dict[str, str]]:
    sample_roles: dict[str, str] = {}
    group_roles: dict[str, str] = {}
    for group in groups:
        role = (
            "test"
            if group.group_id in test_group_ids
            else "validation" if group.group_id in validation_group_ids else "train"
        )
        group_roles[group.group_id] = role
        sample_roles.update({sample_id: role for sample_id in group.sample_ids})
    return sample_roles, group_roles


__all__ = [
    "DatasetSplitGroup",
    "build_split_groups",
    "class_group_support",
    "expand_group_roles",
    "select_holdout_groups",
    "stable_source_split_group_id",
    "source_split_group_id",
]
