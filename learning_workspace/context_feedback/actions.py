"""Local actions for the original Learning owner, never a persisted locator."""

import json
from weakref import ref

from ui_common.context_picker.actions import ObservationActions
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.owner_capture import global_rect
from .scope import bound_scope


def authoring_actions(provider, observation):
    properties = json.loads(observation.properties_json)
    if observation.target.owner != "learning" or properties.get("schema") != "learning-authoring-feedback.v1":
        return None
    task = properties["task"]
    panel = next((panel for name, panel in provider._panels() if name == task), None)
    if not alive(panel):
        return None
    project, scope = bound_scope(provider._window(), panel)
    if project != observation.target.project_id:
        return None
    panel_ref = ref(panel)
    sample = properties["sample"]
    sample_id = sample["sample_id"] if sample is not None else ""

    def resolve():
        current, window = panel_ref(), provider._window()
        if not alive(current) or not alive(window) or bound_scope(window, current) != (project, scope):
            raise ValueError("The original Learning owner is unavailable")
        displayed = getattr(current, "_feedback_display_revision", None)
        if displayed is None or displayed[1] != properties["draft_id"]:
            raise ValueError("The original Learning dataset has changed")
        index = current.model.index_for_sample(sample_id) if sample_id else None
        if sample_id and not index.isValid():
            raise ValueError("The original Learning sample is no longer displayed")
        return current, index

    def reveal():
        current, index = resolve()
        view = current.sample_view if sample_id else current.dataset_combo
        global_rect(view)
        if index is not None:
            view.setCurrentIndex(index)
            view.scrollTo(index)
        view.setFocus()

    def refresh():
        current, index = resolve()
        return provider._candidate(task, current, observation.surface_id, sample_id, index).snapshot()

    return ObservationActions(reveal, refresh)


def artifact_actions(provider, observation):
    properties = json.loads(observation.properties_json)
    if observation.target.owner != "learning" or properties.get("schema") != "learning-artifact-feedback.v1":
        return None
    panel = provider._panel()
    if not alive(panel):
        return None
    project, scope = bound_scope(provider._window(), panel)
    if project != observation.target.project_id:
        return None
    panel_ref = ref(panel)
    kind, data = properties["entity_kind"], properties["data"]

    def resolve():
        current, window = panel_ref(), provider._window()
        if not alive(current) or not alive(window) or bound_scope(window, current) != (project, scope):
            raise ValueError("The original Learning publication owner is unavailable")
        if kind == "model":
            row = next((row for row in range(current.promoted_combo.count())
                        if getattr(current.promoted_combo.itemData(row), "model_id", None) == data["model_id"]), -1)
            if row < 0:
                raise ValueError("The published model is no longer displayed")
        else:
            candidate = current._candidate
            run_id = data["run_id"] if kind == "training_result" else data["provenance_run_id"]
            if candidate is None or candidate.run_id != run_id:
                raise ValueError("The exact Learning result is no longer displayed")
            row = None
        return current, row

    def reveal():
        current, row = resolve()
        if hasattr(current, "workspace_tabs"):
            current.workspace_tabs.setCurrentWidget(current.model_scroll if kind == "model" else current.results_scroll)
        view = current.promoted_combo if kind == "model" else current.candidate_label
        global_rect(view)
        if row is not None:
            current.promoted_combo.setCurrentIndex(row)
        view.setFocus()

    def refresh():
        current, row = resolve()
        if row is not None and current.promoted_combo.currentIndex() != row:
            raise ValueError("Reveal the original model before refreshing its observation")
        updated = provider._candidate(kind, observation.surface_id, "selection").snapshot()
        if updated.target.key != observation.target.key:
            raise ValueError("The Learning artifact identity changed")
        return updated

    return ObservationActions(reveal, refresh)
