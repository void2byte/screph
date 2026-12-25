"""Object state.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from contextlib import nullcontext
from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP
from screen_selector.selector.domain.canvas_object_state import CanvasObjectProjectState
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")

from screen_selector.selector.ui.canvas.actions.selection import _active_subject


def hidden_element_ids_for_tree(controller: CanvasController) -> set[str]:
    controller._prune_hidden_element_ids()
    return set(controller.hidden_element_ids)


def tree_modules_for_project(controller: CanvasController) -> list[dict]:
    return [
        dict(entry)
        for entry in list(getattr(controller, "tree_modules_registry", []) or [])
        if isinstance(entry, dict)
    ]


def set_tree_modules_for_project(controller: CanvasController, entries: object) -> None:
    if not isinstance(entries, list):
        controller.tree_modules_registry = []
        return
    controller.tree_modules_registry = [
        dict(entry) for entry in entries if isinstance(entry, dict)
    ]


def project_canvas_object_state(controller: CanvasController) -> dict[str, object]:
    controller._prune_canvas_object_state()
    valid_ids = {
        SelectionSubjectKind.ELEMENT: set(controller.elements_cache),
        SelectionSubjectKind.FEATURE: set(controller.features_cache),
        SelectionSubjectKind.EDGE: set(controller.edges_map),
    }
    payload = CanvasObjectProjectState.create(
        hidden_by_kind={
            SelectionSubjectKind.ELEMENT: set(controller.hidden_element_ids),
            SelectionSubjectKind.FEATURE: set(controller.hidden_feature_ids),
            SelectionSubjectKind.EDGE: set(controller.hidden_edge_ids),
        },
        locked_objects=set(controller.locked_canvas_objects),
        last_roi_element_id=controller.last_roi_element_id,
    ).to_payload()
    return CanvasObjectProjectState.from_payload(
        payload,
        valid_ids=valid_ids,
    ).to_payload()


def restore_project_canvas_object_state(
    controller: CanvasController, payload: object
) -> None:
    state = CanvasObjectProjectState.from_payload(
        payload,
        valid_ids={
            SelectionSubjectKind.ELEMENT: set(controller.elements_cache),
            SelectionSubjectKind.FEATURE: set(controller.features_cache),
            SelectionSubjectKind.EDGE: set(controller.edges_map),
        },
    )
    hidden_by_kind = dict(state.hidden_ids)
    controller.hidden_element_ids = set(hidden_by_kind[SelectionSubjectKind.ELEMENT])
    controller.hidden_feature_ids = set(hidden_by_kind[SelectionSubjectKind.FEATURE])
    controller.hidden_edge_ids = set(hidden_by_kind[SelectionSubjectKind.EDGE])
    controller.locked_canvas_objects = set(state.locked_objects)
    controller.last_roi_element_id = state.last_roi_element_id
    controller._prune_canvas_object_state()
    controller.canvas_object_state_changed.emit(
        controller.project_canvas_object_state()
    )
    controller.update_view()


def remember_roi_element(controller: CanvasController, element_id: str) -> bool:
    normalized = str(element_id or "").strip()
    if (
        not normalized
        or normalized not in controller.elements_cache
        or normalized in controller.hidden_element_ids
        or normalized == controller.last_roi_element_id
    ):
        return False
    controller.last_roi_element_id = normalized
    controller.canvas_object_state_changed.emit({"last_roi_element_id": normalized})
    # Where the user looks is not an edit: the recovery copy keeps it and the
    # next save stores it, but the project stays saved.
    controller.data_manager.schedule_focus_auto_save()
    return True


def project_canvas_layer_state(owner: CanvasController) -> dict[str, object]:
    controller = getattr(owner, "canvas_layer_controller", None)
    if controller is None:
        raise RuntimeError("Canvas layer controller is not initialized.")
    return controller.project_state()


def restore_project_canvas_layer_state(
    owner: CanvasController, payload: object
) -> None:
    controller = getattr(owner, "canvas_layer_controller", None)
    if controller is None:
        raise RuntimeError("Canvas layer controller is not initialized.")
    controller.restore_project_state(payload)
    owner.update_view()


def prune_hidden_element_ids(controller: CanvasController) -> None:
    stale_ids = {
        element_id
        for element_id in controller.hidden_element_ids
        if element_id not in controller.elements_cache
    }
    if not stale_ids:
        return
    logger.warning(
        "CanvasController: removing stale hidden element ids: %s",
        sorted(stale_ids),
    )
    controller.hidden_element_ids.difference_update(stale_ids)


def set_element_branch_visibility(controller: CanvasController, root_ids, visible: bool) -> bool:
    """Change a hierarchy branch and its owned features in one undo step."""
    from screen_selector.selector.application.authoring.subtree import element_subtree_ids

    elements = set(element_subtree_ids(controller.elements_cache, root_ids)).intersection(controller.elements_cache)
    features = {identifier for identifier, feature in controller.features_cache.items()
                if feature.owner_element_id in elements}
    changed_elements = (elements & controller.hidden_element_ids if visible
                        else elements - controller.hidden_element_ids)
    changed_features = (features & controller.hidden_feature_ids if visible
                        else features - controller.hidden_feature_ids)
    if not changed_elements and not changed_features:
        return False
    history = getattr(controller.main_window_logic, "project_undo_service", None)
    transaction = history.transaction(QCoreApplication.translate(
        "CanvasController", "Изменить видимость ветки"
    )) if history is not None else nullcontext()
    with controller.data_manager.auto_save_transaction(), transaction:
        if changed_elements:
            controller.set_element_visibility(elements, visible)
        if changed_features:
            controller.set_feature_visibility(features, visible)
    return True


def set_element_visibility(
    controller: CanvasController,
    element_ids: list[str] | tuple[str, ...] | set[str],
    visible: bool,
) -> bool:
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    mutator = getattr(controller, "_set_element_visibility_without_history", None)
    if not callable(mutator):
        mutator = lambda ids, state: set_element_visibility_without_history(
            controller,
            ids,
            state,
        )
    requested_ids = {str(item) for item in (element_ids or ()) if str(item or "")}
    if gateway is not None and requested_ids:
        return bool(
            gateway.run_object_flag_mutation(
                "hidden_element_ids",
                requested_ids,
                lambda: mutator(
                    element_ids,
                    visible,
                ),
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить видимость элементов"),
            )
        )
    return bool(mutator(element_ids, visible))


def set_element_visibility_without_history(
    controller: CanvasController,
    element_ids: list[str] | tuple[str, ...] | set[str],
    visible: bool,
) -> bool:
    requested_ids = {str(item) for item in (element_ids or []) if str(item or "")}
    if not requested_ids:
        logger.error("CanvasController: empty element id set for visibility change.")
        return False
    missing_ids = requested_ids.difference(controller.elements_cache)
    if missing_ids:
        logger.error(
            "CanvasController: visibility change references missing elements: %s",
            sorted(missing_ids),
        )
    target_ids = requested_ids.intersection(controller.elements_cache)
    if not target_ids:
        return False

    before = set(controller.hidden_element_ids)
    if visible:
        controller.hidden_element_ids.difference_update(target_ids)
    else:
        controller.hidden_element_ids.update(target_ids)

    changed = before != controller.hidden_element_ids
    if not changed:
        return False
    if not visible:
        from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
            invalidate_objects,
        )

        invalidate_objects(controller, SelectionSubjectKind.ELEMENT, target_ids)
    controller._prune_canvas_object_state()

    active_subject = _active_subject(controller)
    selected_id = (
        active_subject.id
        if active_subject.kind == SelectionSubjectKind.ELEMENT
        else None
    )
    if selected_id and str(selected_id) in controller.hidden_element_ids:
        controller.set_selection_subject(SelectionSubject.none())
        controller.element_selected_on_canvas.emit(None)

    if (
        getattr(controller, "hover_element_id", None)
        and controller.hover_element_id in controller.hidden_element_ids
    ):
        controller.hover_element_id = None

    controller._prune_selection_set(
        reason="element_visibility",
        exclude_hidden=True,
    )

    edge_controller = getattr(controller, "edge_controller", None)
    drag_subject = getattr(edge_controller, "drag_edge_start_subject", None)
    if (
        edge_controller is not None
        and isinstance(drag_subject, SelectionSubject)
        and drag_subject.kind == SelectionSubjectKind.ELEMENT
        and drag_subject.id in controller.hidden_element_ids
    ):
        edge_controller.reset_state()

    logger.info(
        "CanvasController: element visibility changed: visible=%s "
        "target_count=%s hidden_total=%s",
        visible,
        len(target_ids),
        len(controller.hidden_element_ids),
    )
    controller.element_visibility_changed.emit(
        {
            "visible": bool(visible),
            "element_ids": sorted(target_ids),
            "hidden_ids": sorted(controller.hidden_element_ids),
        }
    )
    controller._mark_canvas_object_state_changed()
    controller.update_view()
    return True


def prune_canvas_object_state(controller: CanvasController) -> None:
    controller.hidden_feature_ids.intersection_update(controller.features_cache)
    controller.hidden_edge_ids.intersection_update(controller.edges_map)
    valid_ids = {
        SelectionSubjectKind.ELEMENT: controller.elements_cache,
        SelectionSubjectKind.FEATURE: controller.features_cache,
        SelectionSubjectKind.EDGE: controller.edges_map,
    }
    controller.locked_canvas_objects = {
        (kind, object_id)
        for kind, object_id in controller.locked_canvas_objects
        if object_id in valid_ids.get(kind, ())
    }
    if (
        controller.last_roi_element_id not in controller.elements_cache
        or controller.last_roi_element_id in controller.hidden_element_ids
    ):
        controller.last_roi_element_id = None


def is_edge_visible(controller: CanvasController, edge_id: str | None) -> bool:
    if not edge_id:
        return False
    controller._prune_canvas_object_state()
    resolved_id = str(edge_id)
    if resolved_id in controller.hidden_edge_ids:
        return False
    return any(
        str(getattr(edge, "id", "") or "") == resolved_id
        for edge in controller.visible_edges_list()
    )


def set_feature_visibility(
    controller: CanvasController,
    feature_ids: list[str] | tuple[str, ...] | set[str],
    visible: bool,
) -> bool:
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    requested_ids = {str(item) for item in (feature_ids or ()) if str(item or "")}
    if gateway is not None and requested_ids:
        return bool(
            gateway.run_object_flag_mutation(
                "hidden_feature_ids",
                requested_ids,
                lambda: controller._set_canvas_object_visibility(
                    SelectionSubjectKind.FEATURE,
                    feature_ids,
                    visible,
                ),
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить видимость признаков"),
            )
        )
    return controller._set_canvas_object_visibility(
        SelectionSubjectKind.FEATURE,
        feature_ids,
        visible,
    )


def set_edge_visibility(
    controller: CanvasController,
    edge_ids: list[str] | tuple[str, ...] | set[str],
    visible: bool,
) -> bool:
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    requested_ids = {str(item) for item in (edge_ids or ()) if str(item or "")}
    if gateway is not None and requested_ids:
        return bool(
            gateway.run_object_flag_mutation(
                "hidden_edge_ids",
                requested_ids,
                lambda: controller._set_canvas_object_visibility(
                    SelectionSubjectKind.EDGE,
                    edge_ids,
                    visible,
                ),
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить видимость связей"),
            )
        )
    return controller._set_canvas_object_visibility(
        SelectionSubjectKind.EDGE,
        edge_ids,
        visible,
    )


def set_canvas_object_visibility(
    controller: CanvasController,
    kind: SelectionSubjectKind,
    object_ids: list[str] | tuple[str, ...] | set[str],
    visible: bool,
) -> bool:
    requested_ids = {str(item) for item in (object_ids or ()) if str(item or "")}
    source = (
        controller.features_cache
        if kind == SelectionSubjectKind.FEATURE
        else controller.edges_map
    )
    target_ids = requested_ids.intersection(source)
    missing_ids = requested_ids.difference(source)
    if missing_ids:
        logger.error(
            "CanvasController: %s visibility references missing objects: %s",
            kind.value,
            sorted(missing_ids),
        )
    if not target_ids:
        return False
    hidden_ids = (
        controller.hidden_feature_ids
        if kind == SelectionSubjectKind.FEATURE
        else controller.hidden_edge_ids
    )
    before = set(hidden_ids)
    if visible:
        hidden_ids.difference_update(target_ids)
    else:
        hidden_ids.update(target_ids)
    if before == hidden_ids:
        return False
    if not visible:
        from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
            invalidate_objects,
        )

        invalidate_objects(controller, kind, target_ids)
    prune_selection = getattr(controller, "_prune_selection_set", None)
    if callable(prune_selection):
        prune_selection(
            reason=f"{kind.value}_visibility",
            exclude_hidden=True,
        )
    active_subject = _active_subject(controller)
    if active_subject.kind == kind and active_subject.id in hidden_ids:
        if kind == SelectionSubjectKind.FEATURE:
            controller.feature_controller.reset_state()
            controller.selected_feature_id = None
            controller.feature_selected_on_canvas.emit(None)
        controller.set_selection_subject(SelectionSubject.none())
    edge_controller = getattr(controller, "edge_controller", None)
    drag_subject = getattr(edge_controller, "drag_edge_start_subject", None)
    if (
        edge_controller is not None
        and isinstance(drag_subject, SelectionSubject)
        and drag_subject.kind == kind
        and drag_subject.id in hidden_ids
    ):
        edge_controller.reset_state()
    controller.canvas_object_state_changed.emit(
        {
            "kind": kind.value,
            "object_ids": sorted(target_ids),
            "visible": bool(visible),
        }
    )
    controller._mark_canvas_object_state_changed()
    controller.update_view()
    return True


def is_object_locked(
    controller: CanvasController,
    kind: SelectionSubjectKind | str,
    object_id: str | None,
) -> bool:
    if not object_id:
        return False
    resolved_kind = (
        kind
        if isinstance(kind, SelectionSubjectKind)
        else SelectionSubjectKind(str(getattr(kind, "value", kind)))
    )
    controller._prune_canvas_object_state()
    return (resolved_kind, str(object_id)) in controller.locked_canvas_objects


def require_objects_unlocked(
    controller: CanvasController,
    object_refs: list[tuple[SelectionSubjectKind | str, str]],
    *,
    operation: str,
) -> bool:
    locked: list[tuple[str, str]] = []
    try:
        for kind, object_id in object_refs:
            resolved_id = str(object_id or "").strip()
            if not resolved_id:
                raise ValueError("Object lock guard received an empty object id.")
            if getattr(kind, "value", kind) == "dataset_model":
                continue
            resolved_kind = (
                kind
                if isinstance(kind, SelectionSubjectKind)
                else SelectionSubjectKind(str(getattr(kind, "value", kind)))
            )
            if controller.is_object_locked(resolved_kind, resolved_id):
                locked.append((resolved_kind.value, resolved_id))
    except (TypeError, ValueError):
        logger.exception(
            "CanvasController: invalid object lock guard request for %s.",
            operation,
        )
        return False
    if not locked:
        return True
    from PySide6.QtCore import QCoreApplication
    from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
        report_block,
    )

    report_block(
        controller,
        QCoreApplication.translate(
            "CanvasAuthoring",
            "Операция недоступна: часть выбранных объектов заблокирована.",
        ),
    )
    logger.warning(
        "CanvasController: operation %s blocked by locked objects: %s",
        operation,
        locked,
    )
    return False


def require_element_delete_unlocked(
    controller: CanvasController, element_id: str
) -> bool:
    resolved_id = str(element_id or "").strip()
    element = controller.elements_cache.get(resolved_id)
    if element is None:
        logger.error(
            "CanvasController: deletion guard target element is missing: %s",
            resolved_id,
        )
        return False
    if not controller.require_group_member_delete_allowed("element", resolved_id):
        return False
    refs: list[tuple[SelectionSubjectKind | str, str]] = [
        (SelectionSubjectKind.ELEMENT, resolved_id)
    ]
    related_element_ids = {
        str(getattr(element, "parent_id", "") or ""),
        *(
            str(child_id or "")
            for child_id in list(getattr(element, "children_ids", []) or [])
        ),
    }
    refs.extend(
        (SelectionSubjectKind.ELEMENT, related_id)
        for related_id in sorted(related_element_ids)
        if related_id
    )
    refs.extend(
        (SelectionSubjectKind.FEATURE, str(feature_id))
        for feature_id, feature in controller.features_cache.items()
        if str(getattr(feature, "owner_element_id", "") or "") == resolved_id
    )
    for edge_id, edge in controller.edges_map.items():
        if any(
            endpoint.kind == SelectionSubjectKind.ELEMENT and endpoint.id == resolved_id
            for endpoint in (edge.source, edge.target)
        ):
            refs.append((SelectionSubjectKind.EDGE, str(edge_id)))
    return controller.require_objects_unlocked(
        refs,
        operation="delete_element",
    )


def require_feature_delete_unlocked(
    controller: CanvasController, feature_id: str
) -> bool:
    resolved_id = str(feature_id or "").strip()
    if resolved_id not in controller.features_cache:
        logger.error(
            "CanvasController: deletion guard target feature is missing: %s",
            resolved_id,
        )
        return False
    if not controller.require_group_member_delete_allowed("feature", resolved_id):
        return False
    refs: list[tuple[SelectionSubjectKind | str, str]] = [
        (SelectionSubjectKind.FEATURE, resolved_id)
    ]
    for edge_id, edge in controller.edges_map.items():
        if any(
            endpoint.kind == SelectionSubjectKind.FEATURE and endpoint.id == resolved_id
            for endpoint in (edge.source, edge.target)
        ):
            refs.append((SelectionSubjectKind.EDGE, str(edge_id)))
    for match_id, match in controller.feature_matches_map.items():
        if str(getattr(match, "feature_id", "") or "") == resolved_id:
            refs.append((SelectionSubjectKind.FEATURE_MATCH, str(match_id)))
    return controller.require_objects_unlocked(
        refs,
        operation="delete_feature",
    )


def require_group_member_delete_allowed(
    controller: CanvasController,
    target_kind: SelectionSubjectKind | str,
    target_ref: str,
) -> bool:
    kind = (
        target_kind
        if isinstance(target_kind, SelectionSubjectKind)
        else SelectionSubjectKind(str(target_kind))
    )
    normalized = str(target_ref or "").strip()
    owners = [
        group.id
        for group in controller.markup_groups_cache.values()
        if any(
            member.target_kind == kind and member.target_ref == normalized
            for member in group.members
        )
    ]
    if not owners:
        return True
    logger.warning(
        "CanvasController: cannot delete canonical %s %s while markup groups "
        "reference it: %s",
        kind.value,
        normalized,
        owners,
    )
    return False


def set_object_locked(
    controller: CanvasController,
    kind: SelectionSubjectKind | str,
    object_id: str,
    locked: bool,
) -> bool:
    return controller.set_objects_locked(kind, [object_id], locked)


def set_objects_locked(
    controller: CanvasController,
    kind: SelectionSubjectKind | str,
    object_ids: list[str] | tuple[str, ...] | set[str],
    locked: bool,
) -> bool:
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    resolved_kind = (
        kind
        if isinstance(kind, SelectionSubjectKind)
        else SelectionSubjectKind(str(getattr(kind, "value", kind)))
    )
    requested_keys = {
        (resolved_kind, str(item)) for item in (object_ids or ()) if str(item or "")
    }
    if gateway is not None and requested_keys:
        return bool(
            gateway.run_object_flag_mutation(
                "locked_canvas_objects",
                requested_keys,
                lambda: controller._set_objects_locked_without_history(
                    kind,
                    object_ids,
                    locked,
                ),
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить блокировку объектов"),
            )
        )
    return controller._set_objects_locked_without_history(kind, object_ids, locked)


def set_objects_locked_without_history(
    controller: CanvasController,
    kind: SelectionSubjectKind | str,
    object_ids: list[str] | tuple[str, ...] | set[str],
    locked: bool,
) -> bool:
    resolved_kind = (
        kind
        if isinstance(kind, SelectionSubjectKind)
        else SelectionSubjectKind(str(getattr(kind, "value", kind)))
    )
    requested_ids = {str(item) for item in (object_ids or ()) if str(item or "")}
    sources = {
        SelectionSubjectKind.ELEMENT: controller.elements_cache,
        SelectionSubjectKind.FEATURE: controller.features_cache,
        SelectionSubjectKind.EDGE: controller.edges_map,
    }
    source = sources.get(resolved_kind)
    if source is None:
        logger.error(
            "CanvasController: unsupported object kind for lock: %s",
            resolved_kind.value,
        )
        return False
    target_ids = requested_ids.intersection(source)
    missing_ids = requested_ids.difference(source)
    if missing_ids:
        logger.error(
            "CanvasController: cannot lock missing %s objects: %s",
            resolved_kind.value,
            sorted(missing_ids),
        )
    if not target_ids:
        return False
    keys = {(resolved_kind, object_id) for object_id in target_ids}
    before = set(controller.locked_canvas_objects)
    if locked:
        controller.locked_canvas_objects.update(keys)
    else:
        controller.locked_canvas_objects.difference_update(keys)
    if before == controller.locked_canvas_objects:
        return False
    if locked:
        from screen_selector.selector.ui.canvas.interaction.frames.resizing import (
            invalidate_objects,
        )

        invalidate_objects(controller, resolved_kind, target_ids)
    controller.canvas_object_state_changed.emit(
        {
            "kind": resolved_kind.value,
            "object_ids": sorted(target_ids),
            "locked": bool(locked),
        }
    )
    controller._mark_canvas_object_state_changed()
    controller.update_view()
    return True


def mark_canvas_object_state_changed(controller: CanvasController) -> None:
    controller.data_manager.trigger_auto_save()
    marker = getattr(controller.main_window_logic, "mark_dirty", None)
    if not callable(marker):
        logger.error("CanvasController: main window cannot mark object state dirty.")
        return
    marker()


def mark_canvas_layer_state_changed(
    controller: CanvasController, _payload: object
) -> None:
    controller.data_manager.trigger_auto_save()
    marker = getattr(controller.main_window_logic, "mark_dirty", None)
    if not callable(marker):
        logger.error("CanvasController: main window cannot mark layer state dirty.")
        return
    marker()
