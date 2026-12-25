"""Automatic membership.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaPolicyError,
    area_sort_key,
    is_membership_locked,
    selection_area_contains_element,
    selection_area_contains_feature,
    selection_area_membership_policy,
)

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService

import logging

logger = logging.getLogger(
    "screen_selector.selector.application.selection_area_service"
)


def auto_parent_created_element(
    service: SelectionAreaService,
    element_id: str,
    *,
    reason: str = "",
) -> str:
    """Attach a newly created element to its nearest containing area."""
    element = service.elements_map.get(str(element_id or ""))
    if (
        not isinstance(element, ScreenElement)
        or is_membership_locked(element)
        or is_dataset_area(element)
    ):
        return ""
    candidates: list[ScreenElement] = []
    for area in service._areas():
        if area.id == element.id:
            continue
        try:
            policy = selection_area_membership_policy(area)
            if policy.collect_elements and selection_area_contains_element(
                area,
                element,
            ):
                candidates.append(area)
        except SelectionAreaPolicyError:
            continue
    target = service._nearest_area_for_element(element, candidates)
    if target is None:
        return ""
    previous_parent_id = str(element.parent_id or "")
    if previous_parent_id and previous_parent_id != target.id:
        previous_edge = service._element_membership_edge(
            previous_parent_id,
            element.id,
        )
        if not service._membership_edge_is_auto(previous_edge):
            return ""
    edge_present = service._element_membership_edge(target.id, element.id)
    if previous_parent_id == target.id and edge_present is not None:
        return target.id
    service._apply_auto_element_changes(
        ((element.id, previous_parent_id, target.id),),
        reason=reason or "created_element_auto_parent",
    )
    return target.id


def auto_collect_contained_elements(
    service: SelectionAreaService,
    area_id: str,
    *,
    reason: str = "",
) -> tuple[str, ...]:
    """Attach fully contained elements using the canonical nearest-area plan."""
    preview = service.preview_area(
        area_id,
        reason=reason or "created_area_auto_collect",
    )
    element_blockers = tuple(
        issue
        for issue in preview.blocking_issues
        if issue[0] in {"area", "element", "plan"}
    )
    if element_blockers:
        logger.warning(
            "SelectionAreaService: auto-collect blocked area=%s issues=%s",
            area_id,
            element_blockers,
        )
        return ()
    changes = tuple(preview.element_changes)
    if not changes:
        return ()
    service._apply_auto_element_changes(
        changes,
        reason=reason or "created_area_auto_collect",
    )
    return tuple(
        child_id
        for child_id, _previous_parent_id, target_parent_id in changes
        if target_parent_id
    )


def apply_auto_element_changes(
    service: SelectionAreaService,
    changes: Sequence[tuple[str, str, str]],
    *,
    reason: str,
) -> None:
    relation_service = service._relation_service()
    revision = relation_service.revision
    preflight = relation_service.preflight_hierarchy_changes(
        tuple(changes),
        expected_revision=revision,
        operation="auto_selection_area_membership",
    )
    if not preflight.ok:
        raise RuntimeError(
            "Selection Area automatic hierarchy preflight failed: " f"{preflight.code}."
        )
    applied = relation_service.apply_hierarchy_changes(
        preflight,
        description="selection area automatic membership",
        properties={
            "source": "selection_area_auto_collect",
            "reason": str(reason or ""),
        },
    )
    if applied is None:
        raise RuntimeError("Selection Area automatic hierarchy apply failed.")
    logger.info(
        "SelectionAreaService: automatic element membership applied "
        "reason=%s changes=%s",
        reason,
        tuple(changes),
    )


def validate_loaded_membership(service: SelectionAreaService) -> list[dict[str, str]]:
    """Report persisted hierarchy inconsistencies without authoring changes."""

    issues: list[dict[str, str]] = []
    for area in sorted(service._areas(), key=area_sort_key):
        try:
            selection_area_membership_policy(area)
            policy_issue = ""
        except SelectionAreaPolicyError as exc:
            policy_issue = exc.code
            issues.append(
                {
                    "area_id": area.id,
                    "subject_kind": "area",
                    "subject_id": area.id,
                    "reason": exc.code,
                }
            )
        child_ids = {str(item or "") for item in list(area.children_ids or [])}
        for child_id in sorted(child_ids):
            child = service.elements_map.get(child_id)
            if not isinstance(child, ScreenElement):
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "element",
                        "subject_id": child_id,
                        "reason": "child_missing",
                    }
                )
                continue
            if str(child.parent_id or "") != area.id:
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "element",
                        "subject_id": child_id,
                        "reason": "parent_projection_mismatch",
                    }
                )
            if policy_issue:
                continue
            try:
                contained = selection_area_contains_element(area, child)
            except SelectionAreaPolicyError as exc:
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "element",
                        "subject_id": child.id,
                        "reason": exc.code,
                    }
                )
                continue
            if not contained:
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "element",
                        "subject_id": child_id,
                        "reason": "persisted_child_outside_area",
                    }
                )
        for child in service.elements_map.values():
            if not isinstance(child, ScreenElement):
                continue
            if str(child.parent_id or "") == area.id and child.id not in child_ids:
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "element",
                        "subject_id": child.id,
                        "reason": "children_projection_missing",
                    }
                )
        for feature in service.features_map.values():
            if not isinstance(feature, ImagePrimitiveFeature):
                continue
            if str(getattr(feature, "owner_element_id", "") or "") != area.id:
                continue
            if policy_issue:
                continue
            try:
                contained = selection_area_contains_feature(area, feature)
            except SelectionAreaPolicyError as exc:
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "feature",
                        "subject_id": feature.id,
                        "reason": exc.code,
                    }
                )
                continue
            if not contained:
                issues.append(
                    {
                        "area_id": area.id,
                        "subject_kind": "feature",
                        "subject_id": feature.id,
                        "reason": "persisted_owner_outside_area",
                    }
                )
    return issues
