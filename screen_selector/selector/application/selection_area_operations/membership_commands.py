"""Membership commands.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.dataset_relations import dataset_model_properties
from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_area import (
    SelectionAreaMembershipReport,
    is_selection_area,
    is_structural_selection_area,
)

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService

import logging

logger = logging.getLogger(
    "screen_selector.selector.application.selection_area_service"
)


def attach_to_area(
    service: SelectionAreaService,
    *,
    area_id: str,
    subject_id: str,
    subject_kind: str = "element",
    reason: str = "",
    dataset_model: bool = False,
) -> bool:
    area_id = str(area_id or "")
    subject_id = str(subject_id or "")
    subject_kind = str(subject_kind or "element").strip().lower()
    area = service.elements_map.get(area_id)
    if not is_structural_selection_area(area):
        logger.warning(
            "SelectionAreaService: manual attach skipped, area not found: %s",
            area_id,
        )
        return False
    if dataset_model and (
        is_dataset_area(area)
        or (
            subject_kind == "element"
            and is_dataset_area(service.elements_map.get(subject_id))
        )
    ):
        source = EdgeEndpoint.element(area_id)
        target = (
            EdgeEndpoint.feature(subject_id)
            if subject_kind == "feature"
            else EdgeEndpoint.element(subject_id)
        )
        edge = service._relation_service().create_edge(
            source,
            target,
            edge_type=EdgeType.DATASET_MODEL,
            properties=dataset_model_properties(source, target, service.elements_map),
        )
        return isinstance(edge, Edge)
    if subject_kind == "feature":
        return service._attach_feature_to_area(area_id, subject_id, reason=reason)
    return service._attach_element_to_area(area_id, subject_id, reason=reason)


def attach_all_candidates(
    service: SelectionAreaService,
    area_id: str,
    *,
    reason: str = "",
    dataset_model: bool = False,
) -> SelectionAreaMembershipReport:
    """Attach every contained but currently unattached subject to an area."""
    area_id = str(area_id or "")
    report = SelectionAreaMembershipReport(
        area_id=area_id,
        reason=str(reason or "manual_attach_all"),
    )
    if not is_structural_selection_area(service.elements_map.get(area_id)):
        report.skipped.append(
            {"kind": "area", "id": area_id, "reason": "not_selection_area"}
        )
        logger.warning(
            "SelectionAreaService: attach_all skipped, area not found: %s",
            area_id,
        )
        return report
    for item in service.manual_attach_candidates(area_id):
        subject_kind = str(item.get("kind") or "")
        subject_id = str(item.get("id") or "")
        attached = service.attach_to_area(
            area_id=area_id,
            subject_id=subject_id,
            subject_kind=subject_kind,
            reason=reason or "manual_attach_all",
            dataset_model=dataset_model,
        )
        if not attached:
            report.skipped.append(
                {
                    "kind": subject_kind,
                    "id": subject_id,
                    "reason": "manual_attach_failed",
                }
            )
            continue
        if subject_kind == "feature":
            report.attached_feature_ids.append(subject_id)
        else:
            report.attached_element_ids.append(subject_id)
    logger.info(
        "SelectionAreaService: attach_all area=%s reason=%s elements=%s features=%s skipped=%s",
        area_id,
        report.reason,
        len(report.attached_element_ids),
        len(report.attached_feature_ids),
        len(report.skipped),
    )
    return report


def detach_from_area(
    service: SelectionAreaService,
    *,
    area_id: str,
    subject_id: str,
    subject_kind: str = "element",
    reason: str = "",
) -> bool:
    area_id = str(area_id or "")
    subject_id = str(subject_id or "")
    subject_kind = str(subject_kind or "element").strip().lower()
    if not is_structural_selection_area(service.elements_map.get(area_id)):
        logger.warning(
            "SelectionAreaService: detach skipped, area not found: %s",
            area_id,
        )
        return False
    if subject_kind == "feature":
        return service._detach_feature(area_id, subject_id, reason=reason)
    return service._detach_element(area_id, subject_id, reason=reason)


def detach_feature(
    service: SelectionAreaService, area_id: str, feature_id: str, *, reason: str
) -> bool:
    feature = service.features_map.get(feature_id)
    if not isinstance(feature, ImagePrimitiveFeature):
        logger.warning(
            "SelectionAreaService: feature detach skipped, not found: %s",
            feature_id,
        )
        return False
    if str(feature.owner_element_id or "") != area_id:
        logger.warning(
            "SelectionAreaService: feature %s is not owned by area %s",
            feature_id,
            area_id,
        )
        return False
    if not service._allowed([("feature", feature.id)], "detach_area_feature"):
        return False
    feature.owner_element_id = ""
    feature.properties = dict(getattr(feature, "properties", {}) or {})
    feature.properties["membership_locked"] = True
    service._set_feature_owner_assignment(feature, "detached")
    feature.touch()
    logger.info(
        "SelectionAreaService: detached feature=%s from area=%s reason=%s",
        feature_id,
        area_id,
        reason,
    )
    return True


def detach_element(
    service: SelectionAreaService, area_id: str, element_id: str, *, reason: str
) -> bool:
    element = service.elements_map.get(element_id)
    if not isinstance(element, ScreenElement):
        logger.warning(
            "SelectionAreaService: element detach skipped, not found: %s",
            element_id,
        )
        return False
    detached = service._relation_service().detach_hierarchy(area_id, element_id)
    if detached:
        element.properties = dict(getattr(element, "properties", {}) or {})
        element.properties["membership_locked"] = True
        logger.info(
            "SelectionAreaService: detached element=%s from area=%s reason=%s",
            element_id,
            area_id,
            reason,
        )
    return detached


def attach_element_to_area(
    service: SelectionAreaService,
    area_id: str,
    element_id: str,
    *,
    reason: str,
) -> bool:
    element = service.elements_map.get(element_id)
    if not isinstance(element, ScreenElement):
        logger.warning(
            "SelectionAreaService: manual element attach skipped, not found: %s",
            element_id,
        )
        return False
    if is_selection_area(element) and not is_structural_selection_area(element):
        logger.warning(
            "SelectionAreaService: unsupported Selection Area role cannot be "
            "attached as a hierarchy member: %s",
            element_id,
        )
        return False
    if element.id == area_id or service._is_ancestor_of_area(element.id, area_id):
        logger.warning(
            "SelectionAreaService: manual element attach would create a cycle: area=%s child=%s",
            area_id,
            element_id,
        )
        return False
    edge = service._relation_service().establish_hierarchy(
        area_id,
        element.id,
        description="selection area manual-membership",
        properties={"source": "selection_area_manual_attach", "reason": reason},
    )
    if not isinstance(edge, Edge):
        return False
    _clear_membership_lock(element)
    logger.info(
        "SelectionAreaService: manually attached element=%s to area=%s reason=%s",
        element.id,
        area_id,
        reason,
    )
    return True


def attach_feature_to_area(
    service: SelectionAreaService,
    area_id: str,
    feature_id: str,
    *,
    reason: str,
) -> bool:
    if not service._feature_manual_owner_enabled("attach_area_feature"):
        logger.error(
            "SelectionAreaService: manual feature attach blocked by app mode "
            "profile area=%s feature=%s reason=%s",
            area_id,
            feature_id,
            reason,
        )
        return False
    feature = service.features_map.get(feature_id)
    if not isinstance(feature, ImagePrimitiveFeature):
        logger.warning(
            "SelectionAreaService: manual feature attach skipped, not found: %s",
            feature_id,
        )
        return False
    if not service._allowed([("feature", feature.id)], "attach_area_feature"):
        return False
    feature.owner_element_id = area_id
    _clear_membership_lock(feature)
    service._set_feature_owner_assignment(feature, "manual")
    feature.touch()
    logger.info(
        "SelectionAreaService: manually attached feature=%s to area=%s reason=%s",
        feature.id,
        area_id,
        reason,
    )
    return True


def detach_features_from_removed_owner(
    service: SelectionAreaService,
    owner_element_id: str,
    *,
    reason: str,
) -> tuple[str, ...]:
    owner_id = str(owner_element_id or "").strip()
    if not owner_id:
        raise ValueError("Removed feature owner id must not be empty.")
    detached: list[str] = []
    for feature in service.features_map.values():
        if not isinstance(feature, ImagePrimitiveFeature):
            continue
        if str(feature.owner_element_id or "") != owner_id:
            continue
        feature.owner_element_id = ""
        service._set_feature_owner_assignment(feature, "")
        feature.touch()
        detached.append(feature.id)
    if detached:
        logger.info(
            "SelectionAreaService: detached features from removed owner=%s "
            "features=%s reason=%s",
            owner_id,
            detached,
            reason,
        )
    return tuple(detached)


def _clear_membership_lock(subject: object) -> None:
    _set_membership_lock(subject, False)


def _set_membership_lock(subject: object, locked: bool) -> None:
    props = dict(getattr(subject, "properties", {}) or {})
    if locked:
        props["membership_locked"] = True
    else:
        props.pop("membership_locked", None)
    setattr(subject, "properties", props)
