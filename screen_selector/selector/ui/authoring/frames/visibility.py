"""Explicit object visibility, independent of containment and relation subtrees."""

from PySide6.QtCore import QCoreApplication
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind


def set_visible(controller, subjects, visible):
    elements = tuple(s.id for s in subjects if s.kind.value == "element")
    features = tuple(s.id for s in subjects if s.kind.value == "feature")
    gateway = controller._project_mutation_gateway()
    if gateway is None:
        return False

    def apply():
        changed = False
        if elements:
            changed |= controller._set_element_visibility_without_history(
                elements, visible
            )
        if features:
            changed |= controller._set_canvas_object_visibility(
                SelectionSubjectKind.FEATURE, features, visible
            )
        return changed

    return gateway.run(
        apply,
        label=QCoreApplication.translate(
            "FrameActions", "Изменить видимость выбранных областей"
        ),
    )
