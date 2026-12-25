"""Bounded geometry and non-secret state for the live LLM settings journey."""

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QComboBox

from ui_common.combobox import combo_item_enabled


def control_state(widget, window, viewport):
    rectangle = widget.rect().translated(widget.mapTo(window, QPoint()))
    in_view = widget.rect().translated(widget.mapTo(viewport, QPoint()))
    state = {
        "object_name": widget.objectName(),
        "class": type(widget).__name__,
        "rect": list(rectangle.getRect()),
        "visible": widget.isVisible(),
        "enabled": widget.isEnabled(),
        "intersects_viewport": viewport.rect().intersects(in_view),
        "accessible_name": widget.accessibleName(),
    }
    if isinstance(widget, QComboBox):
        # Callers only pass model/source selectors, never credential fields.
        state.update(current_data=widget.currentData(), count=widget.count())
    return state


def model_index(combo, profile_id, model_id):
    for index in range(combo.count()):
        data = combo.itemData(index)
        if isinstance(data, dict) and (data.get("profile_id"), data.get("model_id")) == (profile_id, model_id):
            if not combo_item_enabled(combo, index):
                raise AssertionError("The fixture model is displayed but disabled")
            return index
    raise AssertionError("The model saved through the profile editor is absent from the selector")
