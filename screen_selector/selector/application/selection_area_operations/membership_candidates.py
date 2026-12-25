"""Membership candidates.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaPolicyError,
    is_membership_locked,
    is_selection_area,
    is_structural_selection_area,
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

from .membership_commands import _set_membership_lock


def set_membership_locked(
    service: SelectionAreaService,
    *,
    subject_id: str,
    subject_kind: str = "element",
    locked: bool = True,
    reason: str = "",
) -> bool:
    subject_kind = str(subject_kind or "element").strip().lower()
    subject_id = str(subject_id or "")
    subject = service._subject_by_kind(subject_id, subject_kind)
    if subject is None:
        logger.warning(
            "SelectionAreaService: membership lock skipped, subject not found kind=%s id=%s",
            subject_kind,
            subject_id,
        )
        return False
    if not service._allowed(
        [(subject_kind, subject_id)],
        "set_selection_area_membership_lock",
    ):
        return False
    _set_membership_lock(subject, bool(locked))
    touch = getattr(subject, "touch", None)
    if callable(touch):
        touch()
    logger.info(
        "SelectionAreaService: membership lock updated kind=%s id=%s locked=%s reason=%s",
        subject_kind,
        subject_id,
        bool(locked),
        reason,
    )
    return True


def membership_lock_candidates(
    service: SelectionAreaService, area_id: str
) -> list[dict[str, str]]:
    """Return attached and contained subjects whose auto-membership can be locked."""
    area = service.elements_map.get(str(area_id or ""))
    if not is_structural_selection_area(area):
        return []
    candidates: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add_candidate(
        *,
        subject_kind: str,
        subject_id: str,
        name: str,
        subject: object,
        attached: bool,
    ) -> None:
        key = (subject_kind, subject_id)
        if not subject_id or key in seen:
            return
        seen.add(key)
        candidates.append(
            {
                "kind": subject_kind,
                "id": subject_id,
                "name": str(name or subject_id),
                "locked": "true" if is_membership_locked(subject) else "false",
                "attached": "true" if attached else "false",
            }
        )

    for child_id in list(getattr(area, "children_ids", []) or []):
        child = service.elements_map.get(str(child_id or ""))
        if not isinstance(child, ScreenElement):
            continue
        add_candidate(
            subject_kind="element",
            subject_id=child.id,
            name=str(getattr(child, "name", "") or child.id),
            subject=child,
            attached=True,
        )
    for feature in service.features_map.values():
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        if str(getattr(feature, "owner_element_id", "") or "") != str(area.id):
            continue
        add_candidate(
            subject_kind="feature",
            subject_id=feature.id,
            name=str(getattr(feature, "name", "") or feature.id),
            subject=feature,
            attached=True,
        )
    for item in service.manual_attach_candidates(area.id):
        subject_kind = str(item.get("kind") or "")
        subject_id = str(item.get("id") or "")
        subject = service._subject_by_kind(subject_id, subject_kind)
        if subject is None:
            continue
        add_candidate(
            subject_kind=subject_kind,
            subject_id=subject_id,
            name=str(item.get("name") or subject_id),
            subject=subject,
            attached=False,
        )
    return candidates


def manual_attach_candidates(
    service: SelectionAreaService, area_id: str
) -> list[dict[str, str]]:
    """Return contained but currently unattached subjects for explicit user attach."""
    area = service.elements_map.get(str(area_id or ""))
    if not is_structural_selection_area(area):
        return []
    try:
        policy = selection_area_membership_policy(area)
    except SelectionAreaPolicyError:
        return []
    candidates: list[dict[str, str]] = []
    for element in service.elements_map.values():
        if not isinstance(element, ScreenElement) or element.id == area.id:
            continue
        if is_selection_area(element) and not is_structural_selection_area(element):
            continue
        if service._is_descendant_of_area(element.id, area.id):
            continue
        if service._is_ancestor_of_area(element.id, area.id):
            continue
        if is_selection_area(element) and not policy.allow_nested_areas:
            continue
        try:
            contained = selection_area_contains_element(area, element)
        except SelectionAreaPolicyError:
            continue
        if not contained:
            continue
        candidates.append(
            {
                "kind": "element",
                "id": element.id,
                "name": str(getattr(element, "name", "") or element.id),
                "locked": "true" if is_membership_locked(element) else "false",
            }
        )
    if service._feature_manual_owner_enabled("manual_attach_candidates"):
        for feature in service.features_map.values():
            if not isinstance(feature, ImagePrimitiveFeature):
                continue
            if str(getattr(feature, "owner_element_id", "") or "") == area.id:
                continue
            try:
                contained = selection_area_contains_feature(area, feature)
            except SelectionAreaPolicyError:
                continue
            if not contained:
                continue
            candidates.append(
                {
                    "kind": "feature",
                    "id": feature.id,
                    "name": str(getattr(feature, "name", "") or feature.id),
                    "locked": "true" if is_membership_locked(feature) else "false",
                }
            )
    return candidates
