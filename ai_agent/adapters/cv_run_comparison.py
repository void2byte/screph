"""Compare committed CV controls with a submitted run without preparing a new request."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json

from ai_agent.chat.frame_read import AgentCVInputs
from screen_selector.cv.async_ops.run_journal import recipe_snapshot, run_subject
from screen_selector.cv.panel.constants import get_current_algo_mode_key, get_current_algo_ui_mode
from screen_selector.cv.panel.result_observation import input_matches_current


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _settings(mode, ui_mode, cv_mode, params, pipeline, graph):
    # Compare complete parameters even if the bounded display omitted a value.
    # Editor layout, node captions and selection are not processing settings.
    if graph:
        nodes = [(row["id"], row["node_type"], row["enabled"], row["params"])
                 for row in graph["nodes"]]
        edges = [(row["source_node_id"], row["source_port_key"], row["target_node_id"],
                  row["target_port_key"], row.get("enabled", True)) for row in graph["edges"]]
        values = (sorted(nodes), sorted(edges), graph.get("execution_family"), graph["output_binding"])
    elif pipeline:
        values = pipeline["steps"]
    else:
        values = params
    return _digest((mode, ui_mode, cv_mode, values))


def _subject(panel):
    subject = run_subject(panel)
    return subject["element_id"], subject["element_uuid"]


def _source(panel, context_key, full_image):
    descriptor = panel.roi_source_router.descriptor
    if not descriptor.available or descriptor.token is None or not context_key:
        return ""
    return _digest((context_key, descriptor.token.stable_key, full_image))


def submitted_inputs(panel, request) -> AgentCVInputs:
    token = request.roi_input_token()
    source = (_source(panel, request.context_revision, request.is_full_image)
              if token and input_matches_current(panel, token) else "")
    settings = _settings(request.mode, request.ui_mode, request.cv_app_mode,
                         json.loads(request.params_json or "{}"), json.loads(request.pipeline_json or "{}"),
                         json.loads(request.method_flow_json or "{}"))
    return AgentCVInputs(_subject(panel), source, settings)


@dataclass(frozen=True, slots=True)
class EditorSettings:
    inputs: AgentCVInputs
    mode: str
    ui_mode: str
    recipe: dict

    def matches(self, original: AgentCVInputs) -> tuple[bool, bool]:
        return (self.inputs.settings == original.settings,
                bool(original.source) and original.source == self.inputs.source)


def editor_settings(panel) -> EditorSettings | None:
    """Read the ordinary main editor. Never change selection, resolve pixels or create a preview."""
    from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope

    if (panel._cv_shutdown or active_authoring_scope(panel) is not None
            or getattr(panel, "_selection_context_status", "") == "editing"):
        return None
    ui_mode = get_current_algo_ui_mode(panel)
    mode = get_current_algo_mode_key(panel)
    params, pipeline, graph = {}, {}, {}
    if ui_mode == "single_method":
        from screen_selector.cv.settings_access import cv_app_mode_for_panel

        if panel.method_params_editor.get_mode() != mode:
            return None
        catalog = cv_app_mode_for_panel(panel, context="CVRunComparison")
        if catalog is None:
            return None
        cv_mode = catalog.value
        params = panel.method_params_editor.get_params()
    elif ui_mode == "pipeline_linear":
        from screen_selector.cv.pipeline.models import pipeline_spec_semantic_payload

        pipeline = pipeline_spec_semantic_payload(panel.pipeline_editor.linear_editor.committed_spec)
        cv_mode = pipeline["cv_mode"]
    elif ui_mode == "pipeline_graph":
        from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec

        graph = serialize_graph_spec(panel.pipeline_editor.graph_host.committed_spec)
        cv_mode = graph["cv_mode"]
    else:
        return None
    source = _source(panel, panel.current_selection_context_token().stable_key, panel.apply_to_full_image_chk.isChecked())
    inputs = AgentCVInputs(_subject(panel), source, _settings(mode, ui_mode, cv_mode, params, pipeline, graph))
    recipe = recipe_snapshot(cv_mode=cv_mode, pipeline=pipeline, graph=graph, params=params)
    return EditorSettings(inputs, mode, ui_mode, recipe)
