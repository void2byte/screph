"""Explicit navigation/refresh of the still-bound Selector owner."""

import json

from PySide6.QtCore import Qt

from screen_selector.selector.domain.selection_subject import SelectionSubject
from ui_common.application_surfaces import bring_forward
from ui_common.context_picker.actions import ObservationActions
from ui_common.context_picker.candidates import alive

from . import groups
from .projection import canvas_rect
from .snapshot import owner_ref, owner_value


def observation_actions(provider, observation):
    if observation.target.owner != "selector" or observation.level != "domain":
        return None
    window, controller, view = provider._owners()
    key = json.loads(observation.target.key)
    project = controller.data_manager.current_project_id
    scope = (id(controller), id(view), getattr(controller, "_project_generation", None),
             getattr(controller, "_source_revision", None), getattr(controller, "_context_revision", None))
    frame = getattr(view, "presentation_frame", None)
    presentation = (getattr(view, "pane_id", ""), getattr(view, "presentation_id", ""))
    kind, native_id = key[1:3]
    source = json.loads(observation.properties_json)["source"]
    if kind == "group":
        original = controller.markup_groups_map.get(native_id)
        if original is None:
            return None
        subject = None
    else:
        stores = {"element": controller.elements_map, "feature": controller.features_map, "edge": controller.edges_map}
        values = stores.get(kind, {})
        if len(values) > 100000:
            return None
        found = [(identifier, value) for identifier, value in values.items()
                 if (value.uuid_val if kind == "element" else value.id) == native_id]
        if len(found) != 1:
            return None
        identifier, original = found[0]
        subject = getattr(SelectionSubject, kind)(identifier)

    def check():
        current_window, current, current_view = provider._owners()
        token = (id(current), id(current_view), getattr(current, "_project_generation", None),
                 getattr(current, "_source_revision", None), getattr(current, "_context_revision", None))
        if (token != scope or not alive(view) or current.data_manager.current_project_id != project
                or project != observation.target.project_id):
            raise ValueError("The Selector source or project has changed")
        if (getattr(current_view, "presentation_frame", None) is not frame
                or (getattr(current_view, "pane_id", ""), getattr(current_view, "presentation_id", "")) != presentation):
            raise ValueError("The original Selector presentation has changed")
        item = current.markup_groups_map.get(native_id) if kind == "group" else owner_value(current, subject)
        if item is not original:
            raise ValueError("The original Selector object was removed or replaced")
        if kind != "group" and owner_ref(current, subject, item) != observation.target:
            raise ValueError("The Selector native identity has changed")
        return current_window, current, current_view

    def reveal():
        current_window, current, current_view = check()
        bring_forward(current_window)
        if kind == "group":
            rows = groups.members(current, original)
            current.set_selection_set(subjects=tuple(row[0] for row in rows), reason="feedback_reveal")
            current.set_selection_subject(rows[0][0])
        else:
            current.set_selection_subject(subject)
        current.update_view()
        current_view.setFocus(Qt.FocusReason.OtherFocusReason)

    def refresh():
        _, current, current_view = check()
        if kind == "group":
            return groups.candidate(provider, native_id, observation.surface_id, source).capture()
        return provider._candidate(subject, observation.surface_id, source,
            lambda: canvas_rect(current_view, owner_value(current, subject), kind)).capture()

    return ObservationActions(reveal, refresh)
