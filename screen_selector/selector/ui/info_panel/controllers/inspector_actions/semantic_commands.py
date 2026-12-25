"""Semantic commands.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP

from screen_selector.cv.markup_types import (
    MarkupTypeRef,
    active_markup_type_catalog_for_owner,
    require_markup_type_catalog,
    resolve_markup_type_ref,
)
from screen_selector.selector.domain.features import FeatureKind
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ElementType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_area import (
    is_open_path,
    is_selection_area,
    is_structural_selection_area,
    mark_as_selection_area,
    selection_area_has_image_payload,
    unmark_selection_area,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.domain.semantic_command_audit import (
    SEMANTIC_COMMAND_HISTORY_PROPERTY,
    compact_semantic_command_history,
    semantic_source_text_reference,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    DatasetRelationChoice,
    relation_for_dataset_choice,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)

from . import history, relations, subject_data


def append_semantic_command_history(
    target: object,
    *,
    target_kind: str,
    action: str,
    source_text: str = "",
    reason: str = "",
    before: object | None = None,
    after: object | None = None,
    metadata: dict[str, object] | None = None,
) -> dict[str, object] | None:
    if target is None:
        logger.error(
            "selection_semantics.audit_failed: target is missing for action=%s",
            action,
        )
        return None
    properties = getattr(target, "properties", None)
    if not isinstance(properties, dict):
        properties = {}
        try:
            setattr(target, "properties", properties)
        except Exception:
            logger.exception(
                "selection_semantics.audit_failed: cannot attach properties to target=%r action=%s",
                target,
                action,
            )
            return None
    raw_history = properties.get(SEMANTIC_COMMAND_HISTORY_PROPERTY)
    if raw_history is None:
        history: list[object] = []
    elif isinstance(raw_history, list):
        history = raw_history
    else:
        logger.error(
            "selection_semantics.audit_history_corrupt: reset non-list history target=%s action=%s",
            getattr(target, "id", ""),
            action,
        )
        history = []
    entry: dict[str, object] = {
        "source": "selection_semantics",
        "target_kind": str(target_kind or ""),
        "target_id": str(getattr(target, "id", "") or ""),
        "action": str(action or ""),
        "reason": str(reason or "semantic_command"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    entry.update(semantic_source_text_reference(str(source_text or "")))
    if before is not None:
        entry["before"] = before
    if after is not None:
        entry["after"] = after
    if metadata:
        entry["metadata"] = dict(metadata)
    history.append(entry)
    history = compact_semantic_command_history(history)
    properties[SEMANTIC_COMMAND_HISTORY_PROPERTY] = history
    return entry


def semantic_element_state(element: ScreenElement) -> dict[str, object]:
    element_type = getattr(element, "element_type", ElementType.GENERIC)
    return {
        "element_type": str(getattr(element_type, "value", element_type) or ""),
        "type_namespace": str(getattr(element, "type_namespace", "") or ""),
        "type_catalog_id": str(getattr(element, "type_catalog_id", "") or ""),
        "type_id": str(getattr(element, "type_id", "") or ""),
        "is_selection_area": is_selection_area(element),
        "selection_area_semantic_role": (
            "structural_container" if is_structural_selection_area(element) else ""
        ),
        "parent_id": str(getattr(element, "parent_id", "") or ""),
        "children_ids": list(getattr(element, "children_ids", []) or []),
    }


def semantic_feature_state(feature: object) -> dict[str, object]:
    kind = getattr(feature, "kind", "")
    return {
        "feature_kind": str(getattr(kind, "value", kind) or ""),
        "owner_element_id": str(getattr(feature, "owner_element_id", "") or ""),
        "authoring_selector_mode": str(
            getattr(feature, "authoring_selector_mode", "") or ""
        ),
    }


def semantic_edge_state(edge: Edge) -> dict[str, object]:
    edge_type = getattr(edge, "edge_type", EdgeType.ASSOCIATION)
    return {
        "edge_type": str(getattr(edge_type, "value", edge_type) or ""),
        "source": {"kind": edge.source.kind.value, "id": edge.source.id},
        "target": {"kind": edge.target.kind.value, "id": edge.target.id},
    }


def apply_element_type_from_semantic_command(
    controller: InfoPanelController,
    element_id: str,
    element_type_value: str,
    *,
    type_catalog_id: str = "",
    type_id: str = "",
    source_text: str = "",
    reason: str = "",
) -> bool:
    resolved_id = str(element_id or "").strip()
    if not resolved_id:
        logger.error(
            "selection_semantics.target_missing: element type command has no element id; text=%r",
            source_text,
        )
        return False
    element = controller.selection_manager.get_element_by_id(resolved_id)
    if not isinstance(element, ScreenElement):
        logger.error(
            "selection_semantics.target_element_missing: element=%s text=%r",
            resolved_id,
            source_text,
        )
        return False
    if not controller._require_object_unlocked(
        "element", resolved_id, "set_element_type"
    ):
        return False
    try:
        markup_ref = resolve_semantic_markup_type_ref(
            controller,
            element_type_value,
            type_catalog_id=type_catalog_id,
            type_id=type_id,
        )
    except ValueError as exc:
        logger.error(
            "selection_semantics.markup_type_invalid: element=%s value=%r catalog=%r type_id=%r text=%r error=%s",
            resolved_id,
            element_type_value,
            type_catalog_id,
            type_id,
            source_text,
            exc,
        )
        return False
    element_type = (
        ElementType.GENERIC
        if markup_ref is None
        else ElementType.from_string(markup_ref.legacy_element_type)
    )
    if element_type == ElementType.IMAGE and not getattr(element, "image", None):
        canvas = getattr(controller.main_window, "canvas_controller", None)
        has_source_image = False
        checker = getattr(canvas, "has_source_image", None)
        if callable(checker):
            has_source_image = bool(checker())
        if not has_source_image:
            logger.error(
                "selection_semantics.image_element_without_image: element=%s text=%r",
                resolved_id,
                source_text,
            )
            return False
    before_state = semantic_element_state(element)
    history_boundary = history.capture_canvas_project_history_boundary(controller)
    if element_type == ElementType.SELECTION_AREA:
        if selection_area_has_image_payload(element):
            logger.error(
                "selection_semantics.selection_area_has_image_payload: "
                "element=%s text=%r",
                resolved_id,
                source_text,
            )
            return False
        if is_open_path(element):
            logger.error(
                "selection_semantics.selection_area_from_open_path: "
                "element=%s text=%r",
                resolved_id,
                source_text,
            )
            return False
        if not controller._release_frame_capture_element(
            element.id,
            reason="semantic_command_set_selection_area",
        ):
            return False
        mark_as_selection_area(element)
        apply_markup_type_ref_to_element(element, markup_ref)
        service = controller._selection_area_service()
        if service is not None:
            service.mark_membership_stale_for_element(
                element.id,
                reason=reason or "semantic_command_set_selection_area",
            )
    else:
        if is_selection_area(element):
            unmark_selection_area(element)
        element.element_type = element_type
        apply_markup_type_ref_to_element(element, markup_ref)
    logger.info(
        "InfoPanelController: semantic command set element type element=%s type=%s catalog=%s type_id=%s text=%r",
        element.id,
        element_type.value,
        getattr(element, "type_catalog_id", ""),
        getattr(element, "type_id", ""),
        source_text,
    )
    append_semantic_command_history(
        element,
        target_kind="element",
        action="set_element_type",
        source_text=source_text,
        reason=reason,
        before=before_state,
        after=semantic_element_state(element),
        metadata={
            "requested_element_type": str(element_type_value or ""),
            "requested_type_catalog_id": str(type_catalog_id or ""),
            "requested_type_id": str(type_id or ""),
            "legacy_element_type": element_type.value,
        },
    )
    history.finalize_selection_area_project_mutation(
        controller,
        history_boundary,
        element_id=element.id,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить тип элемента"),
    )
    return True


def resolve_semantic_markup_type_ref(
    controller: InfoPanelController,
    element_type_value: str,
    *,
    type_catalog_id: str = "",
    type_id: str = "",
) -> MarkupTypeRef | None:
    requested = str(type_id or element_type_value or "").strip()
    if not requested or requested.lower() == ElementType.GENERIC.value:
        return None
    if str(type_catalog_id or "").strip():
        catalog = require_markup_type_catalog(type_catalog_id)
    else:
        catalog = active_markup_type_catalog_for_owner(controller)
    return resolve_markup_type_ref(
        catalog_id=catalog.catalog_id,
        type_value=requested,
    )


def apply_markup_type_ref_to_element(
    element: ScreenElement,
    markup_ref: MarkupTypeRef | None,
) -> None:
    if markup_ref is None:
        element.type_namespace = ""
        element.type_catalog_id = ""
        element.type_id = ""
    else:
        element.type_namespace = markup_ref.type_namespace
        element.type_catalog_id = markup_ref.type_catalog_id
        element.type_id = markup_ref.type_id
    properties = getattr(element, "properties", None)
    if not isinstance(properties, dict):
        return
    for key, value in (
        ("type_namespace", getattr(element, "type_namespace", "")),
        ("type_catalog_id", getattr(element, "type_catalog_id", "")),
        ("type_id", getattr(element, "type_id", "")),
    ):
        if value:
            properties[key] = value
        else:
            properties.pop(key, None)


def apply_feature_kind_from_semantic_command(
    controller: InfoPanelController,
    feature_id: str,
    feature_kind_value: str,
    *,
    source_text: str = "",
    reason: str = "",
) -> bool:
    resolved_id = str(feature_id or "").strip()
    feature = controller._features_map().get(resolved_id)
    if feature is None:
        logger.error(
            "selection_semantics.target_feature_missing: feature=%s text=%r",
            resolved_id,
            source_text,
        )
        return False
    if not controller._require_object_unlocked(
        "feature", resolved_id, "set_feature_kind"
    ):
        return False
    feature_kind = FeatureKind.from_string(str(feature_kind_value or ""))
    if feature_kind == FeatureKind.STATIC_DIFF:
        logger.error(
            "selection_semantics.static_diff_requires_base_compare: "
            "cannot assign static_diff to feature=%s from a single semantic command text=%r",
            resolved_id,
            source_text,
        )
        return False
    geometry_error = _semantic_feature_kind_geometry_error(feature, feature_kind)
    if geometry_error:
        logger.error(
            "selection_semantics.feature_geometry_incompatible: "
            "cannot assign feature_kind=%s to feature=%s reason=%s text=%r",
            feature_kind.value,
            resolved_id,
            geometry_error,
            source_text,
        )
        return False
    if feature.kind == feature_kind:
        return True
    before_state = semantic_feature_state(feature)
    history_boundary = history.capture_canvas_project_history_boundary(controller)
    feature.kind = feature_kind
    touch = getattr(feature, "touch", None)
    if callable(touch):
        touch()
    logger.info(
        "InfoPanelController: semantic command set feature kind feature=%s kind=%s text=%r reason=%s",
        resolved_id,
        feature_kind.value,
        source_text,
        reason,
    )
    append_semantic_command_history(
        feature,
        target_kind="feature",
        action="set_feature_kind",
        source_text=source_text,
        reason=reason,
        before=before_state,
        after=semantic_feature_state(feature),
        metadata={"requested_feature_kind": feature_kind.value},
    )
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas and hasattr(canvas, "features_changed_signal"):
        canvas.features_changed_signal.emit()
    if canvas and hasattr(canvas, "update_view"):
        canvas.update_view()
    if canvas and getattr(canvas, "data_manager", None):
        canvas.data_manager.trigger_auto_save()
    history.mark_dirty_for_legacy_host(controller)
    controller.refresh_element_tree()
    if controller.current_selected_feature_id == resolved_id:
        controller.update_for_new_feature_selection(resolved_id)
    history.record_canvas_project_history_boundary(
        *history_boundary,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить тип признака"),
    )
    return True


def apply_edge_type_from_semantic_command(
    controller: InfoPanelController,
    edge_id: str,
    edge_type_value: str,
    *,
    source_text: str = "",
    reason: str = "",
) -> bool:
    resolved_id = str(edge_id or "").strip()
    edge = controller._edges_map().get(resolved_id)
    if not isinstance(edge, Edge):
        logger.error(
            "selection_semantics.target_edge_missing: edge=%s text=%r",
            resolved_id,
            source_text,
        )
        return False
    if not controller._require_object_unlocked("edge", resolved_id, "set_edge_type"):
        return False
    edge_type = EdgeType.from_string(str(edge_type_value or ""))
    choice = (
        relations._choose_dataset_area_relation(
            controller,
            (
                endpoint.id
                for endpoint in (edge.source, edge.target)
                if endpoint.kind == SelectionSubjectKind.ELEMENT
            ),
            force_prompt=True,
        )
        if edge.edge_type != edge_type
        else DatasetRelationChoice.IMAGE
    )
    if choice is None:
        return False
    if edge.edge_type != edge_type:
        edge_type, properties = relation_for_dataset_choice(
            choice,
            edge.source,
            edge.target,
            edge_type,
            subject_data.elements_map(controller),
            edge.properties,
        )
    else:
        properties = dict(edge.properties)
    before_state = semantic_edge_state(edge)
    history_boundary = history.capture_canvas_project_history_boundary(controller)
    relation_service = controller._relation_service()
    updater = getattr(relation_service, "set_edge_type", None)
    updated = (
        updater(edge.id, edge_type, properties=properties)
        if callable(updater)
        else None
    )
    if not isinstance(updated, Edge):
        return False
    logger.info(
        "InfoPanelController: semantic command set edge type edge=%s type=%s text=%r reason=%s",
        resolved_id,
        edge_type.value,
        source_text,
        reason,
    )
    append_semantic_command_history(
        updated,
        target_kind="edge",
        action="set_edge_type",
        source_text=source_text,
        reason=reason,
        before=before_state,
        after=semantic_edge_state(updated),
        metadata={"requested_edge_type": edge_type.value},
    )
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas and hasattr(canvas, "update_view"):
        canvas.update_view()
    if canvas and getattr(canvas, "data_manager", None):
        canvas.data_manager.trigger_auto_save()
    history.mark_dirty_for_legacy_host(controller)
    controller.update_for_new_edge_selection(updated.id)
    history.record_canvas_project_history_boundary(
        *history_boundary,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить тип связи"),
    )
    return True


def apply_hierarchy_to_previous_from_semantic_command(
    controller: InfoPanelController,
    child_element_id: str,
    parent_element_id: str,
    *,
    source_text: str = "",
    reason: str = "",
) -> bool:
    child_id = str(child_element_id or "").strip()
    parent_id = str(parent_element_id or "").strip()
    if not child_id or not parent_id:
        logger.error(
            "selection_semantics.target_missing: hierarchy command requires child and previous parent child=%s parent=%s text=%r",
            child_id,
            parent_id,
            source_text,
        )
        return False
    if child_id == parent_id:
        logger.error(
            "selection_semantics.target_kind_mismatch: hierarchy command cannot link element to itself id=%s text=%r",
            child_id,
            source_text,
        )
        return False
    child = controller.selection_manager.get_element_by_id(child_id)
    parent = controller.selection_manager.get_element_by_id(parent_id)
    if not isinstance(child, ScreenElement):
        logger.error(
            "selection_semantics.target_element_missing: hierarchy child=%s text=%r",
            child_id,
            source_text,
        )
        return False
    if not isinstance(parent, ScreenElement):
        logger.error(
            "selection_semantics.target_element_missing: hierarchy parent=%s text=%r",
            parent_id,
            source_text,
        )
        return False
    choice = relations._choose_dataset_area_relation(controller, (parent.id, child.id))
    if choice is None:
        return False
    child_before_state = semantic_element_state(child)
    parent_before_state = semantic_element_state(parent)
    history_boundary = history.capture_canvas_project_history_boundary(controller)
    relation_service = controller._relation_service()
    updater = getattr(relation_service, "create_edge", None)
    if not callable(updater):
        logger.error(
            "selection_semantics.apply_failed: RelationService.create_edge is unavailable"
        )
        return False
    source, target = EdgeEndpoint.element(parent.id), EdgeEndpoint.element(child.id)
    edge_type, properties = relation_for_dataset_choice(
        choice,
        source,
        target,
        EdgeType.HIERARCHY,
        subject_data.elements_map(controller),
        {
            "source": "selection_semantics",
            "reason": reason or "semantic_command_hierarchy_to_previous",
            "source_text": source_text,
        },
    )
    edge = updater(
        source,
        target,
        edge_type=edge_type,
        description=f"semantic command {edge_type.value}",
        properties=properties,
    )
    if not isinstance(edge, Edge):
        logger.error(
            "selection_semantics.apply_failed: relation was not created source=%s target=%s text=%r",
            parent.id,
            child.id,
            source_text,
        )
        return False
    logger.info(
        "InfoPanelController: semantic command created relation source=%s target=%s edge=%s text=%r reason=%s",
        parent.id,
        child.id,
        edge.id,
        source_text,
        reason,
    )
    is_dataset_relation = edge.edge_type == EdgeType.DATASET_MODEL
    action = (
        "create_dataset_model_relation"
        if is_dataset_relation
        else "create_hierarchy_to_previous"
    )
    dataset_metadata = {
        "source_id": parent.id,
        "target_id": child.id,
        "edge_id": edge.id,
    }
    append_semantic_command_history(
        child,
        target_kind="element",
        action=action,
        source_text=source_text,
        reason=reason,
        before=child_before_state,
        after=semantic_element_state(child),
        metadata=(
            dataset_metadata
            if is_dataset_relation
            else {"parent_id": parent.id, "edge_id": edge.id}
        ),
    )
    append_semantic_command_history(
        parent,
        target_kind="element",
        action=action,
        source_text=source_text,
        reason=reason,
        before=parent_before_state,
        after=semantic_element_state(parent),
        metadata=(
            dataset_metadata
            if is_dataset_relation
            else {"child_id": child.id, "edge_id": edge.id}
        ),
    )
    append_semantic_command_history(
        edge,
        target_kind="edge",
        action=action,
        source_text=source_text,
        reason=reason,
        after=semantic_edge_state(edge),
        metadata=(
            dataset_metadata
            if is_dataset_relation
            else {"parent_id": parent.id, "child_id": child.id}
        ),
    )
    canvas = getattr(controller.main_window, "canvas_controller", None)
    if canvas and hasattr(canvas, "update_view"):
        canvas.update_view()
    if canvas and getattr(canvas, "data_manager", None):
        canvas.data_manager.trigger_auto_save()
    history.mark_dirty_for_legacy_host(controller)
    controller.update_tree_display()
    controller._update_view_for_selected_element(child.id)
    history.record_canvas_project_history_boundary(
        *history_boundary,
        label=(
            QCoreApplication.translate("RelationTypes", "Датасет → основная модель")
            if is_dataset_relation
            else QT_TRANSLATE_NOOP("HistoryEntry", "Создать иерархическую связь")
        ),
    )
    return True


def _semantic_feature_kind_geometry_error(
    feature: object,
    feature_kind: FeatureKind,
) -> str:
    if feature_kind == FeatureKind.PIXEL:
        if getattr(feature, "point", None) is None:
            return "pixel requires point geometry"
        return ""
    if feature_kind not in {
        FeatureKind.REGION,
        FeatureKind.PATTERN,
        FeatureKind.REGION_GRID,
    }:
        return ""
    geometry = getattr(feature, "geometry", None)
    if geometry is None:
        return f"{feature_kind.value} requires region geometry"
    width = int(getattr(geometry, "w", 0) or 0)
    height = int(getattr(geometry, "h", 0) or 0)
    if width <= 0 or height <= 0:
        return f"{feature_kind.value} requires positive region geometry"
    geometry_type = str(getattr(geometry, "type", "") or "").strip().lower()
    if (
        feature_kind in {FeatureKind.PATTERN, FeatureKind.REGION_GRID}
        and geometry_type != "rect"
    ):
        return f"{feature_kind.value} requires rect geometry"
    if geometry_type == "static_diff_pair":
        return f"{feature_kind.value} cannot reuse static_diff_pair geometry"
    return ""
