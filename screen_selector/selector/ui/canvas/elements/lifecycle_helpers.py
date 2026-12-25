from __future__ import annotations

import logging
import uuid
from typing import Optional

from PySide6.QtCore import QRectF, QT_TRANSLATE_NOOP

from screen_selector.cv.markup_types import (
    active_markup_type_catalog_for_owner,
    quick_create_markup_type_ref,
)
from screen_selector.selector.application.annotation_requirement_policy import (
    ACTION_ELEMENT_CREATED,
    TARGET_KIND_ELEMENT,
    annotation_requirement_for_action,
)
from screen_selector.selector.domain.selection_area import (
    is_selection_area,
    mark_as_selection_area,
)
from screen_selector.selector.domain.models import ElementType, ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.application.region_draft import finalize_region_draft
from screen_selector.selector.application.creation_tools import (
    creation_modes_for,
    learning_handoff_route_from_properties,
    learning_handoff_properties_for_creation_mode,
    CreationIntent,
    SHAPE_POLYGON,
)
from screen_selector.selector.ui.canvas.interaction.creation_support import (
    current_region_draft_owner,
    reject_polygon_completion,
)

logger = logging.getLogger(__name__)


def finish_creating_element(
    controller,
    rect: QRectF,
    *,
    element_type: ElementType = ElementType.GENERIC,
    name_prefix: str = "Element",
    properties: dict | None = None,
) -> Optional[ScreenElement]:
    canonical_properties = dict(properties or {})
    canvas = getattr(controller, "canvas_controller", None)
    source_token = getattr(canvas, "geometry_source_revision_token", lambda: "")()
    if not source_token:
        raise RuntimeError("Element creation requires a geometry source revision.")
    from screen_selector.selector.application.canvas.source_identity import (
        source_properties,
    )

    canonical_properties.update(source_properties(canvas))
    canonical_properties["geometry_source_revision"] = source_token
    canonical_properties.setdefault(
        "geometry_coordinate_space",
        "screenshot_raw_px",
    )
    image_context = getattr(canvas, "image_context", None)
    source_size = dict(getattr(image_context, "raw_size_px", {}) or {})
    if int(source_size.get("w", 0) or 0) > 0 and int(source_size.get("h", 0) or 0) > 0:
        canonical_properties["geometry_source_size_px"] = {
            "w": int(source_size["w"]),
            "h": int(source_size["h"]),
        }
    new_element = ScreenElement(
        x1=int(rect.left()),
        y1=int(rect.top()),
        x2=int(rect.right()),
        y2=int(rect.bottom()),
        name=f"{name_prefix}_{str(uuid.uuid4())[:4]}",
        element_type=element_type,
        parent_id=None,
        properties=canonical_properties,
    )
    if element_type == ElementType.SELECTION_AREA:
        mark_as_selection_area(new_element)
        _apply_quick_create_markup_type(
            controller,
            new_element,
            purpose="selection_area",
        )

    controller.graph_manager.add_element(new_element)

    if not new_element.id:
        logger.error(
            "ElementController: GraphManager did not assign an ID to the new element with UUID %s",
            new_element.uuid_val,
        )
        return None

    logger.info(
        "ElementController: Finished element with numeric ID %s, UUID %s",
        new_element.id,
        new_element.uuid_val,
    )
    controller.elements_cache[new_element.id] = new_element

    return new_element


def _apply_quick_create_markup_type(
    controller,
    element: ScreenElement,
    *,
    purpose: str,
) -> None:
    try:
        catalog = active_markup_type_catalog_for_owner(controller)
        markup_ref = quick_create_markup_type_ref(
            catalog_id=catalog.catalog_id,
            purpose=purpose,
        )
    except Exception:
        logger.exception(
            "ElementController: failed to resolve quick-create markup type for purpose=%s",
            purpose,
        )
        raise
    element.type_namespace = markup_ref.type_namespace
    element.type_catalog_id = markup_ref.type_catalog_id
    element.type_id = markup_ref.type_id
    element.properties = dict(getattr(element, "properties", {}) or {})
    element.properties.update(markup_ref.to_dict())


def register_created_element(
    controller,
    new_element: ScreenElement | None,
    geometry_type: str,
    geometry_data=None,
    history_before: object | None = None,
) -> None:
    if not new_element:
        return

    setattr(new_element, "geometry_type", geometry_type)
    setattr(new_element, "geometry_data", geometry_data)
    controller.elements_cache[new_element.id] = new_element
    _apply_created_element_membership(controller, new_element)
    controller.element_created.emit(new_element.id)
    controller.canvas_controller.set_selection_subject(
        SelectionSubject.element(new_element.id)
    )
    controller.element_selected.emit(new_element.id)
    learning_handoff_route = learning_handoff_route_from_properties(
        getattr(new_element, "properties", {})
    )
    requirement = annotation_requirement_for_action(
        target_id=new_element.id,
        target_kind=TARGET_KIND_ELEMENT,
        action=ACTION_ELEMENT_CREATED,
        has_existing_annotation=bool(
            str(getattr(new_element, "description_human", "") or "").strip()
        ),
        creates_codegen_context=not bool(learning_handoff_route),
        metadata={
            "geometry_type": str(geometry_type or ""),
            **(
                {"learning_handoff_route": learning_handoff_route}
                if learning_handoff_route
                else {}
            ),
        },
    )
    if requirement.required:
        controller.voice_annotation_requested.emit(requirement.target_id)
        logger.debug(
            "ElementController: voice_annotation_requested emitted for element %s (type %s)",
            requirement.target_id,
            geometry_type,
        )
    if history_before is not None:
        gateway = getattr(
            getattr(controller, "canvas_controller", None),
            "_project_mutation_gateway",
            lambda: None,
        )()
        if gateway is not None:
            gateway.record_element_creation_applied(
                new_element,
                history_before,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать элемент"),
            )


def _apply_created_element_membership(
    controller,
    new_element: ScreenElement,
) -> None:
    service = getattr(controller.canvas_controller, "selection_area_service", None)
    if service is None:
        return
    try:
        service.mark_membership_stale_for_element(
            new_element.id,
            reason=(
                "selection_area_created"
                if is_selection_area(new_element)
                else "element_created"
            ),
        )
        service.auto_parent_created_element(
            new_element.id,
            reason="element_created",
        )
        if is_selection_area(new_element):
            service.auto_collect_contained_elements(
                new_element.id,
                reason="selection_area_created",
            )
    except Exception:
        logger.exception(
            "ElementController: failed to apply automatic membership for new element %s",
            getattr(new_element, "id", ""),
        )
        raise


def finish_polygon_creation(controller, force_close: bool = False) -> bool:
    draft = getattr(controller, "region_draft", None)
    if not controller.is_creating_polygon or draft is None or draft.shape != "polygon":
        return False
    del force_close  # Calling this function is the explicit polygon close action.
    draft = draft.close_explicitly()
    min_w, min_h = controller.settings_accessor.get_min_size()
    result = finalize_region_draft(
        draft,
        current_owner=current_region_draft_owner(controller),
        min_extent=min(min_w, min_h),
        min_area=float(min_w * min_h),
    )
    geometry = result.geometry
    if not result.accepted or geometry is None:
        logger.debug(
            "ElementController: polygon draft rejected: %s",
            [issue.code.value for issue in result.issues],
        )
        reject_polygon_completion(controller, result)
        return False
    bounds = geometry.bounds
    rect = QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
    mode = draft.context.spec.mode
    is_area_mode = mode in creation_modes_for(
        intents=(CreationIntent.SELECTION_AREA,),
        shapes=(SHAPE_POLYGON,),
    )
    history_before = None
    gateway = getattr(
        getattr(controller, "canvas_controller", None),
        "_project_mutation_gateway",
        lambda: None,
    )()
    if gateway is not None:
        history_before = gateway.begin_element_creation()
    new_element = finish_creating_element(
        controller,
        rect,
        element_type=(
            ElementType.SELECTION_AREA if is_area_mode else ElementType.GENERIC
        ),
        name_prefix="SelectionArea" if is_area_mode else "Element",
        properties=learning_handoff_properties_for_creation_mode(mode),
    )
    register_created_element(
        controller,
        new_element,
        geometry.kind.value,
        list(geometry.points),
        history_before=history_before,
    )

    controller.is_creating_polygon = False
    controller.region_draft = None
    return new_element is not None
