"""Read-only labels from the Selector, CV and Learning state owners."""

from contextlib import nullcontext

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.creation_tools import CreationIntent
from screen_selector.selector.application.region_draft import finalize_region_draft
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_area import (
    SelectionAreaPolicyError,
    is_selection_area,
    selection_area_contains_element,
    selection_area_membership_policy,
)
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    source_affinity,
)


def cv_state_label(value):
    return {
        "assigned": QCoreApplication.translate("CanvasAuthoring", "Назначен"),
        "pending": QCoreApplication.translate("CanvasAuthoring", "Ожидает запуска"),
        "running": QCoreApplication.translate("CanvasAuthoring", "Вычисляется"),
        "ready": QCoreApplication.translate("CanvasAuthoring", "Результат готов"),
        "stale": QCoreApplication.translate("CanvasAuthoring", "Устарел"),
        "error": QCoreApplication.translate("CanvasAuthoring", "Ошибка"),
    }.get(str(value), "")


def active_geometry_gesture(controller):
    """The transaction of a drag or resize in progress, else ``None``."""
    translation = getattr(controller, "_selection_translation", None)
    if translation is not None:
        return translation
    resize = getattr(controller, "_universal_resize_target", None)
    return getattr(resize, "transaction", None)


def annotations_for(controller, elements):
    # A drag or resize previews geometry only: source affinity and CV state of
    # the shown frames stay as they were when the gesture began, so its moves
    # reuse one result instead of querying the CV owner for every frame on
    # every move. The commit rebuilds the projection outside the gesture.
    gesture = active_geometry_gesture(controller)
    keys = frozenset(elements)
    cached = getattr(controller, "_gesture_annotations", None)
    if gesture is not None and cached is not None and cached[0] is gesture and cached[1] == keys:
        return cached[2]
    adapter = getattr(controller.main_window_logic, "deferred_cv_binding", None)
    context_pass = getattr(adapter, "selection_context_pass", None)
    settings = getattr(controller.main_window_logic, "canvas_cv_settings", None)
    with context_pass() if callable(context_pass) else nullcontext():
        result = {}
        for key, item in elements.items():
            if item.properties.get("canvas_dataset_node"):
                continue
            state = (
                adapter.state_for(key)
                if adapter is not None and item.properties.get("cv_compute_binding")
                else None
            )
            caption = settings.caption(item) if state is not None and settings is not None else ""
            label = cv_state_label(state.state) if state is not None else ""
            result[key] = {
                "foreign": source_affinity(controller, item) == "other",
                "cv_state": str(state.state) if state is not None else "",
                "cv_label": f"{caption} · {label}" if caption else label,
                "cv_named": bool(caption),
                "saved": bool(state.result_saved) if state is not None else False,
                "applied": bool(state.result_applied) if state is not None else False,
            }
    controller._gesture_annotations = (gesture, keys, result) if gesture is not None else None
    return result


def proposed_parent(controller):
    draft = getattr(controller.element_controller, "region_draft", None)
    if draft is None or draft.context.spec.intent in {
        CreationIntent.DATASET_AREA,
        CreationIntent.ROI_DATASET_AREA,
    }:
        return ""
    finalized = finalize_region_draft(draft, current_owner=draft.context.owner)
    if finalized.geometry is None:
        return ""
    bounds = finalized.geometry.bounds
    candidate = ScreenElement(
        int(bounds.left),
        int(bounds.top),
        int(bounds.right),
        int(bounds.bottom),
        id="draft-preview",
    )
    candidate.geometry_v1 = finalized.geometry
    areas = []
    for area in controller.elements_cache.values():
        if not is_selection_area(area):
            continue
        try:
            if selection_area_membership_policy(
                area
            ).collect_elements and selection_area_contains_element(area, candidate):
                areas.append(area)
        except SelectionAreaPolicyError:
            continue
    service = getattr(controller, "selection_area_service", None)
    parent = (
        service._nearest_area_for_element(candidate, areas)
        if service is not None
        else None
    )
    return str(parent.id) if parent is not None else ""
