"""Creation.

The service argument supplies graph maps, membership state and mutation guards.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QRectF

from screen_selector.cv.markup_types import (
    active_markup_type_catalog_for_owner,
    quick_create_markup_type_ref,
    require_markup_type_catalog,
)
from screen_selector.selector.domain.models import ElementType, ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area

if TYPE_CHECKING:
    from ..selection_area_service import SelectionAreaService

import logging

logger = logging.getLogger(
    "screen_selector.selector.application.selection_area_service"
)

from .geometry import _clean_ids, _rect_from_bbox, _rect_to_log_payload


def create_area_from_bbox(
    service: SelectionAreaService,
    bbox: Mapping[str, Any] | Sequence[Any] | QRectF,
    *,
    name_prefix: str = "SelectionArea",
    properties: Mapping[str, Any] | None = None,
    coordinate_space: str,
    source_revision: str,
    reason: str = "",
) -> ScreenElement:
    """Create a geometry-only selection area from an imported/programmatic bbox."""
    normalized_source_revision = str(source_revision or "").strip()
    normalized_coordinate_space = str(coordinate_space or "").strip()
    if not normalized_source_revision or not normalized_coordinate_space:
        raise ValueError(
            "Selection Area creation requires coordinate_space and source_revision."
        )
    rect = _rect_from_bbox(bbox)
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        logger.error(
            "SelectionAreaService: invalid selection area bbox: %s",
            bbox,
        )
        raise ValueError("Selection area bbox must have positive width and height.")

    add_element = getattr(service.graph_manager, "add_element", None)
    if not callable(add_element):
        logger.error(
            "SelectionAreaService: graph_manager.add_element is required for area creation."
        )
        raise RuntimeError(
            "SelectionAreaService requires graph_manager.add_element for area creation."
        )

    area_properties = dict(properties or {})
    area_properties["geometry_coordinate_space"] = normalized_coordinate_space
    area_properties["geometry_source_revision"] = normalized_source_revision
    area = ScreenElement(
        x1=int(round(rect.left())),
        y1=int(round(rect.top())),
        x2=int(round(rect.right())),
        y2=int(round(rect.bottom())),
        name=f"{name_prefix}_{uuid.uuid4().hex[:4]}",
        element_type=ElementType.SELECTION_AREA,
        parent_id=None,
        properties=area_properties,
    )
    mark_as_selection_area(area)
    service._apply_quick_create_markup_type(area, purpose="selection_area")
    add_element(area)
    if not area.id:
        logger.error(
            "SelectionAreaService: graph manager did not assign an id for selection area %s.",
            area.uuid_val,
        )
        raise RuntimeError("Graph manager did not assign an id for selection area.")
    service.elements_map[area.id] = area
    service._stale_area_ids.add(area.id)
    logger.info(
        "SelectionAreaService: created selection area=%s bbox=%s reason=%s",
        area.id,
        _rect_to_log_payload(rect),
        reason,
    )
    return area


def apply_quick_create_markup_type(
    service: SelectionAreaService,
    element: ScreenElement,
    *,
    purpose: str,
) -> None:
    try:
        if service.active_markup_catalog_id:
            catalog = require_markup_type_catalog(service.active_markup_catalog_id)
        else:
            catalog = active_markup_type_catalog_for_owner(
                service.markup_catalog_owner or service
            )
        markup_ref = quick_create_markup_type_ref(
            catalog_id=catalog.catalog_id,
            purpose=purpose,
        )
    except Exception:
        logger.exception(
            "SelectionAreaService: failed to resolve quick-create markup type "
            "purpose=%s active_catalog=%s",
            purpose,
            service.active_markup_catalog_id,
        )
        raise
    element.type_namespace = markup_ref.type_namespace
    element.type_catalog_id = markup_ref.type_catalog_id
    element.type_id = markup_ref.type_id
    element.properties = dict(getattr(element, "properties", {}) or {})
    element.properties.update(markup_ref.to_dict())


def create_area_from_action_bbox(
    service: SelectionAreaService,
    action_bbox: Mapping[str, Any] | Sequence[Any] | QRectF,
    *,
    name_prefix: str = "ActionArea",
    properties: Mapping[str, Any] | None = None,
    coordinate_space: str,
    source_revision: str,
    reason: str = "",
) -> ScreenElement:
    """Create a selection area from an action/click ROI bbox without sampling pixels."""
    return service.create_area_from_bbox(
        action_bbox,
        name_prefix=name_prefix,
        properties=properties,
        coordinate_space=coordinate_space,
        source_revision=source_revision,
        reason=reason or "selection_area_created_from_action_bbox",
    )


def create_area_around_subjects(
    service: SelectionAreaService,
    *,
    element_ids: Iterable[str] | None = None,
    feature_ids: Iterable[str] | None = None,
    padding: int = 8,
    name_prefix: str = "SelectionArea",
    properties: Mapping[str, Any] | None = None,
    reason: str = "",
    dataset_model: bool = False,
) -> ScreenElement:
    """Create an area around existing elements/features and attach them as members."""
    element_id_list = _clean_ids(element_ids)
    feature_id_list = _clean_ids(feature_ids)
    rect = service._union_rect_for_subjects(element_id_list, feature_id_list)
    if rect is None or rect.width() <= 0 or rect.height() <= 0:
        logger.error(
            "SelectionAreaService: cannot create area around empty subject set elements=%s features=%s",
            element_id_list,
            feature_id_list,
        )
        raise ValueError("Cannot create selection area around an empty subject set.")
    margin = max(0, int(padding or 0))
    rect.adjust(-margin, -margin, margin, margin)
    geometry_contexts = service._geometry_contexts_for_subjects(
        element_id_list,
        feature_id_list,
    )
    if len(geometry_contexts) != 1:
        raise ValueError(
            "Selection Area subjects must share one coordinate/source context."
        )
    coordinate_space, source_revision = next(iter(geometry_contexts))
    area = service.create_area_from_bbox(
        rect,
        name_prefix=name_prefix,
        properties=properties,
        coordinate_space=coordinate_space,
        source_revision=source_revision,
        reason=reason or "selection_area_created_from_subjects",
    )
    for element_id in element_id_list:
        if element_id == area.id:
            continue
        if not service.attach_to_area(
            area_id=area.id,
            subject_id=element_id,
            subject_kind="element",
            reason=reason or "create_area_around_subjects",
            dataset_model=dataset_model,
        ):
            raise RuntimeError(
                f"Failed to attach element {element_id!r} to new "
                f"structural area {area.id!r}."
            )
    for feature_id in feature_id_list:
        if not service.attach_to_area(
            area_id=area.id,
            subject_id=feature_id,
            subject_kind="feature",
            reason=reason or "create_area_around_subjects",
        ):
            raise RuntimeError(
                f"Failed to attach feature {feature_id!r} to new "
                f"structural area {area.id!r}."
            )
    return area
