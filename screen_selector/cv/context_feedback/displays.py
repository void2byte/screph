"""Metadata of the main result preview and its owner-published output tiles."""

import json
from collections import OrderedDict
from dataclasses import replace
from weakref import ref

from PySide6.QtCore import QCoreApplication, Qt

from feedback.cv_result_policy import SCHEMA, result_identity
from screen_selector.cv.pipeline.result_identity import ResultDisplay, project_binding
from ui_common.context_picker.actions import ObservationActions
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate


def display_reference(display):
    """How a menu names the output which its widget shows."""
    return {"run_id": display.publication.run_id, "stage_id": display.stage_id,
            "direction": display.direction, "port_key": display.port_key}


class CVDisplayProvider:
    def __init__(self, window):
        self._window = ref(window)
        self._focused = None
        self._routes = OrderedDict()

    def _widgets(self):
        panel = getattr(self._window(), "cv_panel_widget", None)
        if not alive(panel):
            return ()
        preview = getattr(panel, "preview", None)
        bar = getattr(panel, "preview_outputs_bar", None)
        tiles = bar.result_tiles() if alive(bar) else ()
        return tuple(widget for widget in (preview, *tiles) if alive(widget))

    def _for_widget(self, widget):
        return next((owner for owner in self._widgets() if widget is owner or owner.isAncestorOf(widget)), None)

    def owns_widget(self, widget):
        return self._for_widget(widget) is not None

    def remember_focus(self, widget):
        owner = self._for_widget(widget)
        self._focused = ref(owner) if owner is not None else None

    def _candidate(self, widget, surface_id, source="result"):
        def read():
            if not alive(widget) or widget not in self._widgets():
                raise ValueError("The CV output display was replaced")
            display = getattr(widget, "result_display", None)
            if not isinstance(display, ResultDisplay):
                raise ValueError("The displayed CV output has no exact execution identity")
            publication = display.publication
            if project_binding(self._window()) != (publication.project_id, publication.project_generation):
                raise ValueError("The CV output belongs to another project generation")
            output = {name: getattr(display, name) for name in ("stage_id", "direction", "port_key", "kind", "available")}
            output["scope"] = "result"
            properties = {"schema": SCHEMA, "source": source, "run_id": publication.run_id,
                          "run_kind": publication.run_kind, "runtime": publication.runtime,
                          "recipe_digest": publication.recipe_digest, "context_digest": publication.context_digest,
                          "entity_kind": "result", "revision_status": "unknown", "outputs": [output]}
            key, revision = result_identity(properties)
            encoded = canonical_bytes(properties).decode("utf-8")
            return OwnerRead(TargetRef("domain", "cv", key, revision, publication.project_id),
                             QCoreApplication.translate("CVFeedback", "Результат обработки"),
                             encoded, global_rect(widget), (display, id(widget)))

        candidate = owner_candidate(surface_id, "cv-display", read)

        def capture():
            observation = candidate.snapshot()
            self._routes[observation.id] = (ref(widget), widget.result_display)
            while len(self._routes) > 32:
                self._routes.popitem(last=False)
            return observation

        return replace(candidate, capture=capture)

    def targets_at(self, point, surface_id, widget):
        owner = self._for_widget(widget)
        return (self._candidate(owner, surface_id),) if owner is not None else ()

    def named_target(self, reference, surface_id):
        if "stage_id" not in reference:
            return None
        for widget in self._widgets():
            display = getattr(widget, "result_display", None)
            if isinstance(display, ResultDisplay) and display_reference(display) == reference:
                return self._candidate(widget, surface_id, "selection")
        raise ValueError("The CV output is no longer displayed")

    def current_targets(self, surface_id):
        widget = self._focused() if self._focused else None
        return (self._candidate(widget, surface_id, "selection"),) if alive(widget) else ()

    def observation_actions(self, observation):
        properties = json.loads(observation.properties_json)
        if properties.get("schema") != SCHEMA or observation.target.owner != "cv":
            return None
        route = self._routes.get(observation.id)
        if route is not None:
            weak_widget, display = route

            def resolve():
                current = weak_widget()
                if not alive(current) or current not in self._widgets() or current.result_display != display:
                    raise ValueError("The original CV output display is no longer available")
                self._candidate(current, observation.surface_id, properties["source"]).snapshot()
                return current

            def reveal():
                resolve().setFocus(Qt.FocusReason.OtherFocusReason)

            def refresh():
                return self._candidate(resolve(), observation.surface_id, properties["source"]).snapshot()

            return ObservationActions(reveal=reveal, refresh=refresh)
        return None
