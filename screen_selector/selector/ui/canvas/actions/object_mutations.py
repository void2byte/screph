"""Object mutations.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
    SelectionSubjectKind,
)
from screen_selector.shared.selection_context import SelectionContextChange
from screph_process.messages import QT_TRANSLATE_NOOP

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")

from screen_selector.selector.ui.canvas.actions.selection import _active_subject


def project_mutation_gateway(controller: CanvasController):
    """Return the project-history gateway when this is a user mutation.

    Loaders, history restores and explicit bulk operations set one of the
    suspension flags and continue through the legacy implementation.  This
    keeps the canonical mutation methods usable before MainWindow has
    finished wiring the project history service.
    """
    controller.data_manager.require_project_mutation_allowed()
    if bool(getattr(controller, "_history_replaying", False)):
        return None
    if controller.mutation_scope.active:
        return None
    main_window = getattr(controller, "main_window_logic", None)
    service = getattr(main_window, "project_undo_service", None)
    if service is None:
        return None
    from screen_selector.selector.application.undo.canvas.gateway import (
        CanvasProjectMutationGateway,
    )

    return CanvasProjectMutationGateway(controller, service)


def run_project_mutation(controller: CanvasController, operation, *, label: str):
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return operation()
    return gateway.run(operation, label=label)


def create_element(
    owner: CanvasController, element: ScreenElement, *, skip_signal: bool = False
):
    """Create an element through the canonical canvas mutation boundary.

    CV and other producers must not call ``GraphManager.add_element`` and
    then try to attach the result to the canvas: the project-history
    snapshot would start *after* the graph mutation.  This entry point
    owns both graph registration and cache registration, so the complete
    creation is one reversible project operation.
    """

    def operation():
        added_id = owner.graph_manager.add_element(element)
        if not added_id or not getattr(element, "id", None):
            raise RuntimeError("GraphManager failed to create canonical element.")
        controller = getattr(owner, "element_controller", None)
        add_element = getattr(controller, "add_element_programmatically", None)
        if not callable(add_element) or not add_element(
            element,
            skip_signal=skip_signal,
        ):
            raise RuntimeError(
                f"CanvasController failed to register canonical element {element.id!r}."
            )
        owner.update_view()
        return str(element.id)

    gateway = getattr(owner, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return operation()
    return gateway.run_element_creation(
        element,
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать элемент"),
    )


def add_element(
    controller: CanvasController, element: ScreenElement, skip_signal: bool = False
) -> None:
    if not skip_signal:
        run_project_mutation(
            controller,
            lambda: add_element_without_history(
                controller,
                element,
                skip_signal=skip_signal,
            ),
            label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать элемент"),
        )
        return
    add_element_without_history(
        controller,
        element,
        skip_signal=skip_signal,
    )


def add_element_without_history(
    owner: CanvasController,
    element: ScreenElement,
    skip_signal: bool = False,
) -> None:
    logger.debug(
        f"CanvasController: Adding element {element.id} programmatically. Skip signal: {skip_signal}"
    )
    controller = getattr(owner, "element_controller", None)
    add_element = getattr(controller, "add_element_programmatically", None)
    if not callable(add_element):
        raise RuntimeError(
            "CanvasController element_controller.add_element_programmatically "
            "is required."
        )
    if not add_element(element, skip_signal=skip_signal):
        raise RuntimeError(
            f"CanvasController failed to add canonical element {element.id!r}."
        )
    owner.update_view()


def remove_element(controller: CanvasController, element_id: str) -> None:
    normalized = str(element_id or "").strip()
    operation = lambda: remove_element_without_history(
        controller,
        normalized,
    )
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        return operation()
    return gateway.run_element_deletion(
        normalized,
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить элемент"),
    )


def remove_element_without_history(
    controller: CanvasController, element_id: str
) -> None:
    normalized = str(element_id or "").strip()
    if not normalized or normalized not in controller.elements_cache:
        raise ValueError(f"Canonical element does not exist: {normalized!r}.")
    if not controller.require_group_member_delete_allowed("element", normalized):
        raise RuntimeError(
            f"Canonical element {normalized!r} is referenced by a markup group."
        )
    if not controller.require_objects_unlocked(
        [("element", normalized)],
        operation="remove_element",
    ):
        raise RuntimeError(f"Canonical element {normalized!r} is locked.")
    remove = getattr(controller.graph_manager, "remove_element", None)
    if not callable(remove) or not remove(normalized):
        raise RuntimeError(
            f"GraphManager failed to remove canonical element {normalized!r}."
        )
    if controller.elements_cache is not getattr(
        controller.graph_manager, "elements", None
    ):
        controller.elements_cache.pop(normalized, None)
    if controller.last_roi_element_id == normalized:
        controller.last_roi_element_id = None
    controller._prune_selection_set(reason="element_removed")
    selection_subject = _active_subject(controller)
    if (
        selection_subject.kind == SelectionSubjectKind.ELEMENT
        and selection_subject.id == normalized
    ):
        controller.set_selection_subject(SelectionSubject.none())
    membership_service = getattr(controller, "selection_area_service", None)
    detach_features = getattr(
        membership_service,
        "detach_features_from_removed_owner",
        None,
    )
    if callable(detach_features):
        detach_features(
            normalized,
            reason="canvas_remove_element",
        )
    from screen_selector.selector.application.element_resource_lifecycle import (
        cleanup_removed_element_resources,
    )

    cleanup_result = cleanup_removed_element_resources(
        getattr(controller, "main_window_logic", None),
        normalized,
        canvas_controller=controller,
    )
    if not cleanup_result.success:
        raise RuntimeError(
            "Canonical element was removed, but its resources were not fully "
            f"released: {list(cleanup_result.errors)!r}"
        )
    controller.update_view()
    controller.elements_changed_signal.emit()
    controller.data_manager.trigger_auto_save()


def update_element(
    controller: CanvasController, element: ScreenElement, *, skip_signal: bool = False
) -> None:
    if not skip_signal:
        operation = lambda: update_element_without_history(
            controller,
            element,
            skip_signal=skip_signal,
        )
        gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
        if gateway is None:
            operation()
        else:
            gateway.run_element_mutation(
                (str(getattr(element, "id", "") or ""),),
                operation,
                label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить элемент"),
            )
        return
    update_element_without_history(
        controller,
        element,
        skip_signal=skip_signal,
    )


def update_element_without_history(
    owner: CanvasController,
    element: ScreenElement,
    *,
    skip_signal: bool = False,
) -> None:
    from screen_selector.selector.application.geometry_edit_session import (
        ElementGeometrySnapshot,
    )

    existing = owner.elements_cache.get(str(getattr(element, "id", "") or ""))
    previous_context = owner.build_selection_context_token(
        str(getattr(element, "id", "") or "")
    )
    previous_geometry = (
        ElementGeometrySnapshot.capture(existing) if existing is not None else None
    )
    geometry_changed = bool(
        previous_geometry is not None and previous_geometry.differs_from(element)
    )
    if geometry_changed and previous_geometry is not None:
        element.geometry_revision = previous_geometry.geometry_revision + 1
    controller = getattr(owner, "element_controller", None)
    update_element = getattr(controller, "update_element_programmatically", None)
    if not callable(update_element):
        raise RuntimeError(
            "CanvasController element_controller.update_element_programmatically "
            "is required."
        )
    if not update_element(element, skip_signal=skip_signal):
        raise RuntimeError(
            f"CanvasController failed to update canonical element {element.id!r}."
        )
    owner.update_view()
    if geometry_changed:
        current = owner.build_selection_context_token(element.id)
        owner.element_geometry_committed.emit(
            SelectionContextChange(
                reason="geometry_changed_programmatically",
                previous=previous_context,
                current=current,
                affected_element_ids=(str(element.id),),
            ).to_dict()
        )


def add_feature(
    controller: CanvasController, feature: ImagePrimitiveFeature, *, select: bool = True
) -> None:
    operation = lambda: add_feature_without_history(
        controller,
        feature,
        select=select,
    )
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        operation()
        return
    gateway.run_feature_presence_mutation(
        str(getattr(feature, "id", "") or ""),
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Создать признак"),
    )


def add_feature_without_history(
    owner: CanvasController,
    feature: ImagePrimitiveFeature,
    *,
    select: bool = True,
) -> None:
    controller = getattr(owner, "feature_controller", None)
    add_feature = getattr(controller, "add_feature_programmatically", None)
    if not callable(add_feature):
        raise RuntimeError(
            "CanvasController feature_controller.add_feature_programmatically "
            "is required."
        )
    if not add_feature(feature, select=select):
        raise RuntimeError(
            f"CanvasController failed to add canonical feature {feature.id!r}."
        )
    owner.update_view()


def update_feature(
    controller: CanvasController,
    feature: ImagePrimitiveFeature,
    *,
    select: bool = True,
    touch: bool = True,
) -> None:
    operation = lambda: update_feature_without_history(
        controller,
        feature,
        select=select,
        touch=touch,
    )
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        operation()
        return
    gateway.run_feature_mutation(
        str(getattr(feature, "id", "") or ""),
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Изменить признак"),
    )


def update_feature_without_history(
    owner: CanvasController,
    feature: ImagePrimitiveFeature,
    *,
    select: bool = True,
    touch: bool = True,
) -> None:
    controller = getattr(owner, "feature_controller", None)
    update_feature = getattr(controller, "update_feature_programmatically", None)
    if not callable(update_feature):
        raise RuntimeError(
            "CanvasController feature_controller.update_feature_programmatically "
            "is required."
        )
    if not update_feature(feature, select=select, touch=touch):
        raise RuntimeError(
            f"CanvasController failed to update canonical feature {feature.id!r}."
        )
    owner.update_view()


def remove_feature(controller: CanvasController, feature_id: str) -> None:
    normalized = str(feature_id or "").strip()
    operation = lambda: remove_feature_without_history(
        controller,
        normalized,
    )
    gateway = getattr(controller, "_project_mutation_gateway", lambda: None)()
    if gateway is None:
        operation()
        return
    gateway.run_feature_presence_mutation(
        normalized,
        operation,
        label=QT_TRANSLATE_NOOP("HistoryEntry", "Удалить признак"),
    )


def remove_feature_without_history(
    controller: CanvasController, feature_id: str
) -> None:
    normalized = str(feature_id or "").strip()
    if not normalized:
        raise ValueError("Canonical feature id is required.")
    remove = getattr(
        getattr(controller, "feature_controller", None),
        "remove_feature_programmatically",
        None,
    )
    if not callable(remove):
        raise RuntimeError(
            "FeatureController.remove_feature_programmatically is required."
        )
    result = remove(normalized)
    if not bool(getattr(result, "ok", result)):
        error = str(getattr(result, "error", "") or "feature_remove_failed")
        raise RuntimeError(
            f"CanvasController failed to remove canonical feature "
            f"{normalized!r}: {error}."
        )
    prune_selection = getattr(controller, "_prune_selection_set", None)
    if callable(prune_selection):
        prune_selection(reason="feature_removed")
