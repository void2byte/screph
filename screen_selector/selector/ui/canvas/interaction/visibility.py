"""Transient authoring filters and explanations, over the existing F6 scopes."""

from dataclasses import dataclass, replace

from PySide6.QtCore import QCoreApplication, QRectF

from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import (
    source_affinity,
)


@dataclass(frozen=True)
class ObjectFilter:
    role: str = ""
    dataset_id: str = ""
    class_id: str = ""
    cv_state: str = ""


def object_role(item):
    if is_dataset_area(item):
        return "dataset"
    if is_selection_area(item):
        return "container"
    return "feature" if hasattr(item, "kind") else "element"


def object_tags(controller, item):
    owner = controller.elements_cache.get(getattr(item, "owner_element_id", ""))
    properties = getattr(item, "properties", {}) or {}
    if owner is not None and is_dataset_area(owner):
        properties = owner.properties
    binding = properties.get("learning_dataset", {})
    annotation = properties.get("learning_annotation", {})
    return (
        object_role(item),
        str(binding.get("dataset_id") or ""),
        str(annotation.get("class_id") or ""),
    )


def matches_filter(controller, item):
    state = getattr(controller, "frame_action_state", None)
    if state is not None and state.isolated:
        kind = "feature" if hasattr(item, "kind") else "element"
        if (kind, str(item.id)) not in state.isolated:
            return False
    policy = getattr(controller, "object_filter", ObjectFilter())
    if policy.role or policy.dataset_id or policy.class_id:
        role, dataset, klass = object_tags(controller, item)
        if policy.role and policy.role != role:
            return False
        if policy.dataset_id and policy.dataset_id != dataset:
            return False
        if policy.class_id and policy.class_id != klass:
            return False
    if policy.cv_state:
        adapter = getattr(controller.main_window_logic, "deferred_cv_binding", None)
        state = adapter.state_for(str(item.id)) if adapter is not None else None
        if getattr(state, "state", "") != policy.cv_state:
            return False
    return True


def set_filter(controller, **changes):
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )
    from screen_selector.selector.ui.canvas.actions.object_display import (
        drop_incompatible_selection,
    )

    cancel_selection_translation(controller)
    controller.cancel_object_marquee(reason="filter_changed")
    controller.object_filter = replace(
        getattr(controller, "object_filter", ObjectFilter()), **changes
    )
    drop_incompatible_selection(controller)
    controller.update_view()


def visibility_explanation(controller, item, *, kind="element"):
    hidden = (
        controller.hidden_feature_ids
        if kind == "feature"
        else controller.hidden_element_ids
    )
    layer = "features" if kind == "feature" else "annotations"
    if str(item.id) in hidden:
        return QCoreApplication.translate("CanvasAuthoring", "Скрыто вручную")
    if not controller.view.layer_visible(layer):
        return QCoreApplication.translate("CanvasAuthoring", "Скрыт слой")
    if not matches_filter(controller, item):
        return QCoreApplication.translate("CanvasAuthoring", "Скрыто фильтром")
    if not controller._selector_object_matches_current_source(item):
        return QCoreApplication.translate(
            "CanvasAuthoring", "Другое изображение: скрыто режимом F6"
        )
    if source_affinity(controller, item) == "other":
        return QCoreApplication.translate(
            "CanvasAuthoring", "Другое изображение · доступен просмотр и связи"
        )
    geometry = getattr(item, "geometry_v1", None) or getattr(
        getattr(item, "geometry", None), "geometry_v1", None
    )
    if geometry is not None:
        rect = controller.view.visibleRegion().boundingRect()
        p1 = controller.view.map_widget_to_canvas(rect.topLeft())
        p2 = controller.view.map_widget_to_canvas(rect.bottomRight())
        bounds = geometry.bounds
        if not QRectF(p1, p2).intersects(
            QRectF(bounds.left, bounds.top, bounds.width, bounds.height)
        ):
            return QCoreApplication.translate(
                "CanvasAuthoring", "Вне видимой области канваса"
            )
    return QCoreApplication.translate("CanvasAuthoring", "На текущем изображении")
