"""Bulk actions.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.bulk_mutation_planner import BulkMutationPlan
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ScreenElement,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.selector.ui.dataset_area_relation_warning import (
    DatasetRelationChoice,
    relation_for_dataset_choice,
)

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")


def selection_set_action_state(controller: CanvasController) -> dict[str, int]:
    plan = controller._selection_set_bulk_plan()
    delete_plan = controller._selection_set_delete_plan()
    parent_candidates = controller.selection_set_parent_candidates()
    hidden_count = sum(
        1
        for subject in plan.subjects
        if subject.id
        in (
            controller.hidden_element_ids
            if subject.kind == SelectionSubjectKind.ELEMENT
            else controller.hidden_feature_ids
        )
    )
    locked_count = sum(
        1
        for subject in plan.subjects
        if (subject.kind, subject.id) in controller.locked_canvas_objects
    )
    return {
        "count": len(plan.subjects),
        "element_count": len(plan.element_ids),
        "feature_count": len(plan.feature_ids),
        "hidden_count": hidden_count,
        "locked_count": locked_count,
        "conflict_count": len(plan.conflicts),
        "delete_conflict_count": len(delete_plan.conflicts),
        "parent_candidate_count": len(parent_candidates),
    }


def delete_selection_set(controller: CanvasController) -> bool:
    """Delete a mixed SelectionSet as one rollback-safe project mutation."""
    plan = controller._selection_set_delete_plan()
    return controller._delete_subject_plan(plan)


def delete_subjects(
    controller: CanvasController, subjects: tuple[SelectionSubject, ...]
) -> bool:
    """Delete explicit subjects without replacing the user's SelectionSet."""
    return controller._delete_subject_plan(controller.subject_delete_plan(subjects))


def delete_subject_plan(controller: CanvasController, plan: BulkMutationPlan) -> bool:
    if not controller._bulk_plan_can_apply(plan, operation="delete"):
        return False
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        logger.error(
            "CanvasController: SelectionSet delete requires "
            "CanvasProjectMutationGateway."
        )
        return False
    selection_before = controller.selection_set
    anchor_before = controller.selection_set_anchor

    def apply() -> bool:
        for feature_id in plan.feature_ids:
            controller._remove_feature_without_history(feature_id)
        for element_id in plan.element_ids:
            controller._remove_element_without_history(element_id)
        return True

    try:
        return bool(
            gateway.run(
                apply,
                label=QCoreApplication.translate("CanvasController", "Удалить набор"),
            )
        )
    except Exception:
        controller.set_selection_set(
            subjects=selection_before,
            anchor=anchor_before,
            reason="bulk_delete_rollback",
        )
        raise


def selection_set_parent_candidates(
    controller: CanvasController,
) -> tuple[tuple[str, str], ...]:
    plan = controller._selection_set_bulk_plan()
    if not plan.can_apply or plan.feature_ids or not plan.element_ids:
        return ()
    selected_ids = set(plan.element_ids)
    candidates: list[tuple[str, str]] = []
    for parent_id, parent in controller.elements_cache.items():
        normalized = str(parent_id or "").strip()
        if not normalized or normalized in selected_ids:
            continue
        if controller.is_object_locked(SelectionSubjectKind.ELEMENT, normalized):
            continue
        if any(
            controller._element_is_ancestor(child_id, normalized)
            for child_id in selected_ids
        ):
            continue
        name = str(getattr(parent, "name", "") or normalized)
        candidates.append((normalized, f"{name} [{normalized}]"))
    return tuple(sorted(candidates, key=lambda item: (item[1].lower(), item[0])))


def set_selection_set_parent(controller: CanvasController, parent_id: str) -> bool:
    plan = controller._selection_set_parent_plan(parent_id)
    if not controller._bulk_plan_can_apply(plan, operation="parent"):
        return False
    choice = controller.choose_dataset_area_relation((parent_id, *plan.element_ids))
    if choice is None:
        return False
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    relation_service = controller._relation_service()
    if gateway is None or relation_service is None:
        logger.error(
            "CanvasController: SelectionSet parent assignment requires "
            "project gateway and RelationService."
        )
        return False
    normalized_parent_id = str(parent_id or "").strip()

    def apply() -> bool:
        for child_id in plan.element_ids:
            source = EdgeEndpoint.element(normalized_parent_id)
            target = EdgeEndpoint.element(child_id)
            edge_type, properties = relation_for_dataset_choice(
                choice,
                source,
                target,
                EdgeType.HIERARCHY,
                controller.elements_cache,
                {"source": "selection_set_bulk_parent"},
            )
            edge = relation_service.create_edge(
                source,
                target,
                edge_type=edge_type,
                description="SelectionSet parent assignment",
                properties=properties,
            )
            if not isinstance(edge, Edge):
                raise RuntimeError(
                    f"Failed to assign parent {normalized_parent_id!r} "
                    f"to element {child_id!r}."
                )
        return True

    changed = bool(
        gateway.run(
            apply,
            label=QCoreApplication.translate(
                "CanvasController", "Назначить родителя набору"
            ),
        )
    )
    if changed:
        controller.elements_changed_signal.emit()
        controller.edges_changed_signal.emit()
        controller.update_view()
        controller.data_manager.trigger_auto_save()
    return changed


def create_structural_area_from_selection_set(
    controller: CanvasController,
    *,
    padding: int = 8,
) -> ScreenElement | None:
    return controller.create_structural_area_from_subjects(
        tuple(controller.selection_set), padding=padding
    )


def create_structural_area_from_subjects(
    controller: CanvasController,
    subjects: tuple[SelectionSubject, ...],
    *,
    padding: int = 8,
) -> ScreenElement | None:
    plan = controller._bulk_mutation_planner.plan(
        tuple(subjects),
        available_ids={
            SelectionSubjectKind.ELEMENT: set(controller.elements_cache),
            SelectionSubjectKind.FEATURE: set(controller.features_cache),
        },
    )
    if not controller._bulk_plan_can_apply(plan, operation="create_structural_area"):
        return None
    if not controller.require_objects_unlocked(
        [(subject.kind, subject.id) for subject in plan.subjects],
        operation="create_structural_area",
    ):
        return None
    choice = controller.choose_dataset_area_relation(plan.element_ids)
    if choice is None:
        return None
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    service = getattr(controller, "selection_area_service", None)
    if gateway is None or service is None:
        logger.error(
            "CanvasController: SelectionSet area creation requires project "
            "gateway and SelectionAreaService."
        )
        return None
    selection_before = controller.selection_set
    anchor_before = controller.selection_set_anchor

    def apply() -> ScreenElement:
        area = service.create_area_around_subjects(
            element_ids=plan.element_ids,
            feature_ids=plan.feature_ids,
            padding=max(0, int(padding)),
            reason="selection_set_create_structural_area",
            dataset_model=choice == DatasetRelationChoice.DATASET,
        )
        if not isinstance(area, ScreenElement):
            raise RuntimeError("Selection Area service returned no canonical area.")
        return area

    try:
        area = gateway.run(
            apply,
            label=QCoreApplication.translate(
                "CanvasController", "Создать структурную область из набора"
            ),
        )
    except Exception:
        controller.set_selection_set(
            subjects=selection_before,
            anchor=anchor_before,
            reason="bulk_create_area_rollback",
        )
        raise
    if not isinstance(area, ScreenElement):
        return None
    controller.clear_selection_set(reason="structural_area_created")
    controller.set_selection_subject(SelectionSubject.element(area.id))
    controller.elements_changed_signal.emit()
    controller.features_changed_signal.emit()
    controller.edges_changed_signal.emit()
    controller.update_view()
    controller.data_manager.trigger_auto_save()
    return area


def set_selection_set_visibility(controller: CanvasController, visible: bool) -> bool:
    plan = controller._selection_set_bulk_plan()
    if not controller._bulk_plan_can_apply(plan, operation="visibility"):
        return False
    selection_before = controller.selection_set
    anchor_before = controller.selection_set_anchor

    def apply() -> bool:
        changed = False
        if plan.element_ids:
            changed = (
                bool(
                    controller._set_element_visibility_without_history(
                        plan.element_ids,
                        visible,
                    )
                )
                or changed
            )
        if plan.feature_ids:
            changed = (
                bool(
                    controller._set_canvas_object_visibility(
                        SelectionSubjectKind.FEATURE,
                        plan.feature_ids,
                        visible,
                    )
                )
                or changed
            )
        return changed

    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None and plan.element_ids and plan.feature_ids:
        logger.error(
            "CanvasController: mixed SelectionSet visibility requires "
            "CanvasProjectMutationGateway."
        )
        return False
    try:
        if gateway is not None:
            return bool(
                gateway.run(
                    apply,
                    label=QCoreApplication.translate(
                        "CanvasController", "Изменить видимость набора"
                    ),
                )
            )
        return apply()
    except Exception:
        controller.set_selection_set(
            subjects=selection_before,
            anchor=anchor_before,
            reason="bulk_visibility_rollback",
        )
        raise


def set_selection_set_locked(controller: CanvasController, locked: bool) -> bool:
    plan = controller._selection_set_bulk_plan()
    if not controller._bulk_plan_can_apply(plan, operation="lock"):
        return False

    def apply() -> bool:
        changed = False
        if plan.element_ids:
            changed = (
                bool(
                    controller._set_objects_locked_without_history(
                        SelectionSubjectKind.ELEMENT,
                        plan.element_ids,
                        locked,
                    )
                )
                or changed
            )
        if plan.feature_ids:
            changed = (
                bool(
                    controller._set_objects_locked_without_history(
                        SelectionSubjectKind.FEATURE,
                        plan.feature_ids,
                        locked,
                    )
                )
                or changed
            )
        return changed

    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None and plan.element_ids and plan.feature_ids:
        logger.error(
            "CanvasController: mixed SelectionSet lock requires "
            "CanvasProjectMutationGateway."
        )
        return False
    if gateway is not None:
        keys = {(subject.kind, subject.id) for subject in plan.subjects}
        return bool(
            gateway.run_object_flag_mutation(
                "locked_canvas_objects",
                keys,
                apply,
                label=QCoreApplication.translate(
                    "CanvasController", "Изменить блокировку набора"
                ),
            )
        )
    return apply()


def selection_set_bulk_plan(controller: CanvasController) -> BulkMutationPlan:
    return controller._bulk_mutation_planner.plan(
        controller.selection_set,
        available_ids={
            SelectionSubjectKind.ELEMENT: set(controller.elements_cache),
            SelectionSubjectKind.FEATURE: set(controller.features_cache),
        },
    )


def selection_set_delete_plan(controller: CanvasController) -> BulkMutationPlan:
    return controller.subject_delete_plan(tuple(controller.selection_set))


def subject_delete_plan(
    controller: CanvasController, subjects: tuple[SelectionSubject, ...]
) -> BulkMutationPlan:
    """Validate the complete explicit set, including locks and group ownership."""
    subjects = tuple(subjects)
    available = {
        SelectionSubjectKind.ELEMENT: set(controller.elements_cache),
        SelectionSubjectKind.FEATURE: set(controller.features_cache),
    }
    base_plan = controller._bulk_mutation_planner.plan(
        subjects, available_ids=available
    )
    blockers: dict[SelectionSubject, str] = {}
    for subject in base_plan.subjects:
        allowed = (
            controller.require_element_delete_unlocked(subject.id)
            if subject.kind == SelectionSubjectKind.ELEMENT
            else controller.require_feature_delete_unlocked(subject.id)
        )
        if not allowed:
            blockers[subject] = "delete_guard_rejected"
    return controller._bulk_mutation_planner.plan(
        subjects,
        available_ids=available,
        blocked_subjects=blockers,
    )


def selection_set_parent_plan(
    controller: CanvasController, parent_id: str
) -> BulkMutationPlan:
    base_plan = controller._selection_set_bulk_plan()
    normalized_parent_id = str(parent_id or "").strip()
    blockers: dict[SelectionSubject, str] = {}
    parent_exists = normalized_parent_id in controller.elements_cache
    for subject in base_plan.subjects:
        reason = ""
        if subject.kind != SelectionSubjectKind.ELEMENT:
            reason = "parent_requires_elements"
        elif not parent_exists or subject.id == normalized_parent_id:
            reason = "invalid_parent"
        elif controller._element_is_ancestor(subject.id, normalized_parent_id):
            reason = "parent_cycle"
        else:
            child = controller.elements_cache[subject.id]
            refs: list[tuple[SelectionSubjectKind | str, str]] = [
                (SelectionSubjectKind.ELEMENT, normalized_parent_id),
                (SelectionSubjectKind.ELEMENT, subject.id),
            ]
            old_parent_id = str(getattr(child, "parent_id", "") or "")
            if old_parent_id:
                refs.append((SelectionSubjectKind.ELEMENT, old_parent_id))
            refs.extend(
                (SelectionSubjectKind.EDGE, str(edge_id))
                for edge_id, edge in controller.edges_map.items()
                if edge.edge_type == EdgeType.HIERARCHY
                and edge.target == EdgeEndpoint.element(subject.id)
            )
            if not controller.require_objects_unlocked(
                refs,
                operation="selection_set_parent",
            ):
                reason = "parent_guard_rejected"
        if reason:
            blockers[subject] = reason
    return controller._bulk_mutation_planner.plan(
        controller.selection_set,
        available_ids={
            SelectionSubjectKind.ELEMENT: set(controller.elements_cache),
            SelectionSubjectKind.FEATURE: set(controller.features_cache),
        },
        blocked_subjects=blockers,
    )


def element_is_ancestor(
    controller: CanvasController, ancestor_id: str, element_id: str
) -> bool:
    current = controller.elements_cache.get(str(element_id or ""))
    seen: set[str] = set()
    while isinstance(current, ScreenElement):
        parent_id = str(getattr(current, "parent_id", "") or "")
        if not parent_id or parent_id in seen:
            return False
        if parent_id == str(ancestor_id or ""):
            return True
        seen.add(parent_id)
        current = controller.elements_cache.get(parent_id)
    return False


def bulk_plan_can_apply(plan: BulkMutationPlan, *, operation: str) -> bool:
    if plan.can_apply:
        return True
    logger.warning(
        "CanvasController: SelectionSet bulk %s rejected subjects=%s conflicts=%s",
        operation,
        len(plan.subjects),
        plan.conflicts,
    )
    return False
