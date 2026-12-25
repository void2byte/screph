"""Displayed run outputs and explicit comparisons; never execute or load CV."""

import json
from collections import OrderedDict
from dataclasses import replace
from weakref import ref

from PySide6.QtCore import QCoreApplication, Qt

from feedback.cv_result_policy import SCHEMA, result_identity
from screen_selector.cv.pipeline.result_identity import ResultPublication, project_binding
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate
from .displays import CVDisplayProvider


def _output(stage, material):
    return {"scope": "stage", "stage_id": stage.stage_id, "direction": material.direction,
            "port_key": material.port_key if material.direction != "preview" else "",
            "kind": material.kind if material.direction != "preview" else "preview",
            "available": material.available}


def _identity(output):
    return output["stage_id"], output["direction"], output["port_key"]


def _materials(preview):
    if not 1 <= len(preview.stages) <= 256:
        raise ValueError("The CV result trace is unavailable or exceeds its bound")
    result = []
    for stage in preview.stages:
        if len(stage.materials) > 64:
            raise ValueError("The CV output list exceeds its bound")
        result.extend((_output(stage, material), stage, material) for material in stage.materials)
    keys = [_identity(item[0]) for item in result]
    if len(set(keys)) != len(keys):
        raise ValueError("The CV trace contains ambiguous output identities")
    return result


def _selected(preview, mode):
    stage_index = preview.stage_box.currentIndex()
    material_index = preview.material_box.currentIndex()
    if not (0 <= stage_index < len(preview.stages)):
        raise ValueError("No exact CV result step is selected")
    stage = preview.stages[stage_index]
    if not (0 <= material_index < len(stage.materials)):
        raise ValueError("No exact CV output is selected")
    primary = _output(stage, stage.materials[material_index])
    _materials(preview)
    if mode == "result":
        return [primary]
    if not preview.compare_check.isChecked() or not preview.compare_check.isEnabled():
        raise ValueError("The CV comparison is not displayed")
    selected = preview.comparison_box.currentData()
    matches = [output for output, candidate, material in _materials(preview)
               if (candidate.trace_key, material.identity) == selected]
    if len(matches) != 1:
        raise ValueError("The CV reference output is ambiguous or unavailable")
    return matches if mode == "reference" else [primary, matches[0]]


class CVResultProvider:
    def __init__(self, window):
        self._window = ref(window)
        self._focused = None
        self._displays = CVDisplayProvider(window)
        self._routes = OrderedDict()

    def _previews(self):
        panel = getattr(self._window(), "cv_panel_widget", None)
        workspace = getattr(panel, "pipeline_editor", None)
        return tuple(preview for editor_name, preview_name in (("linear_editor", "step_previews"),
                                                                ("graph_host", "result_previews"))
                     if alive(editor := getattr(workspace, editor_name, None))
                     and alive(preview := getattr(editor, preview_name, None)))

    def _for_widget(self, widget):
        return next((preview for preview in self._previews()
                     if widget is preview or preview.isAncestorOf(widget)), None)

    def owns_widget(self, widget):
        return self._for_widget(widget) is not None or self._displays.owns_widget(widget)

    def remember_focus(self, widget):
        preview = self._for_widget(widget)
        if preview is not None:
            self._focused = ref(preview)
        else:
            self._focused = None
        self._displays.remember_focus(widget)

    def _candidate(self, preview, surface_id, mode="result", source="result"):
        def read():
            window = self._window()
            if not alive(window) or not alive(preview) or preview not in self._previews():
                raise ValueError("The CV result owner is unavailable")
            publication = preview.result_publication
            if not isinstance(publication, ResultPublication):
                raise ValueError("The displayed CV result has no exact run identity")
            if project_binding(window) != (publication.project_id, publication.project_generation):
                raise ValueError("The CV result belongs to another project generation")
            outputs = _selected(preview, mode)
            properties = {"schema": SCHEMA, "source": source, "run_id": publication.run_id,
                          "run_kind": publication.run_kind, "runtime": publication.runtime,
                          "recipe_digest": publication.recipe_digest, "context_digest": publication.context_digest,
                          "entity_kind": "comparison" if len(outputs) == 2 else "result",
                          "revision_status": "unknown", "outputs": outputs}
            key, revision = result_identity(properties)
            target = TargetRef("domain", "cv", key, revision, publication.project_id)
            view = preview.reference_view if mode == "reference" else preview.image_view
            try:
                rect = global_rect(view.viewport())
            except ValueError:
                # The owner's empty-state label can cover the entire viewport.
                # Non-raster results still have an exact metadata presentation.
                rect = global_rect(preview.metadata_label)
            if mode == "comparison":
                rect = rect.united(global_rect(preview.reference_view.viewport()))
            encoded = canonical_bytes(properties).decode("utf-8")
            label = (QCoreApplication.translate("CVFeedback", "Сравнение результатов обработки") if len(outputs) == 2
                     else QCoreApplication.translate("CVFeedback", "Результат обработки"))
            return OwnerRead(target, label, encoded, rect,
                             (publication, id(preview.stages), preview._stale, mode, encoded))

        candidate = owner_candidate(surface_id, "cv-result:" + mode, read)

        def capture():
            observation = candidate.snapshot()
            self._routes[observation.id] = (ref(preview), mode, preview.result_publication, id(preview.stages),
                                           _selected(preview, "result")[0])
            while len(self._routes) > 32:
                self._routes.popitem(last=False)
            return observation

        return replace(candidate, capture=capture)

    def targets_at(self, point, surface_id, widget):
        preview = self._for_widget(widget)
        if preview is None:
            return self._displays.targets_at(point, surface_id, widget)
        for combo in (preview.stage_box, preview.material_box, preview.comparison_box):
            view = combo.view()
            if widget is view or view.isAncestorOf(widget):
                raise ValueError("A menu choice is not a displayed CV output")
        reference = widget is preview.reference_pane or preview.reference_pane.isAncestorOf(widget)
        mode = "reference" if reference else "result"
        candidates = [self._candidate(preview, surface_id, mode)]
        if preview.compare_check.isChecked() and preview.compare_check.isEnabled():
            candidates.append(self._candidate(preview, surface_id, "comparison"))
        return tuple(candidates)

    def named_target(self, reference, surface_id):
        return self._displays.named_target(reference, surface_id)

    def current_targets(self, surface_id):
        preview = self._focused() if self._focused else None
        if not alive(preview):
            return self._displays.current_targets(surface_id)
        mode = "comparison" if preview.compare_check.isChecked() and preview.compare_check.isEnabled() else "result"
        return (self._candidate(preview, surface_id, mode, "selection"),)

    def observation_actions(self, observation):
        from ui_common.context_picker.actions import ObservationActions

        properties = json.loads(observation.properties_json)
        if properties.get("schema") != SCHEMA or observation.target.owner != "cv":
            return None
        display_actions = self._displays.observation_actions(observation)
        if display_actions is not None:
            return display_actions
        route = self._routes.get(observation.id)
        if route is None:
            return None
        desired = properties["outputs"]
        weak_preview, mode, publication, stages_token, primary = route

        def resolve():
            current = weak_preview()
            window = self._window()
            if (not alive(window) or not alive(current) or current not in self._previews()
                    or current.result_publication != publication or id(current.stages) != stages_token
                    or project_binding(window) != (publication.project_id, publication.project_generation)):
                raise ValueError("The original CV run is no longer displayed")
            materials = _materials(current)
            resolved = []
            for output in desired:
                matches = [(data, stage, material) for data, stage, material in materials if data == output]
                if len(matches) != 1:
                    raise ValueError("The original CV output is no longer available")
                resolved.append(matches[0])
            return current, resolved

        def reveal():
            current, resolved = resolve()
            initial = (next((item for item in _materials(current) if item[0] == primary), None)
                       if mode == "reference" else resolved[0])
            if initial is None:
                raise ValueError("The original CV comparison presentation is unavailable")
            _, stage, material = initial
            current.select_stage(stage.stage_id, emit=False)
            current.material_box.setCurrentIndex(current._find_data(current.material_box, material.identity))
            current.compare_check.setChecked(mode in {"comparison", "reference"})
            if mode in {"comparison", "reference"}:
                _, reference_stage, reference_material = resolved[-1]
                key = (reference_stage.trace_key, reference_material.identity)
                current.comparison_box.setCurrentIndex(current._find_data(current.comparison_box, key))
            current.setFocus(Qt.FocusReason.OtherFocusReason)

        def refresh():
            current, _ = resolve()
            fresh = self._candidate(current, observation.surface_id, mode, properties["source"]).snapshot()
            if fresh.target != observation.target:
                raise ValueError("Reveal the original CV output before refreshing it")
            return fresh

        return ObservationActions(reveal=reveal, refresh=refresh)
