"""Snapshot a personal pane recipe from its owner without reprocessing its output."""

from ..pipeline.models import PipelineSpec, new_step, deserialize_pipeline_spec_strict
from ..pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from ..result_store.execution_recipe import CVExecutionRecipeGraph
from ..methods.core.registry import get_method_by_step_type, get_method
from ..methods.core.presentation_policy import validate_presentation_pipeline
from .contracts import CVFrozenInput, CVVariantCase, _object_json
from .execution import preflight_case


def capture_presentation_case(main_window, *, pane_id, draft=False):
    presentations = main_window.canvas_presentation_controller
    processing = main_window.presentation_processing_controller
    presentation_id = presentations.assignment(pane_id)
    state = processing.processing_state(presentation_id)
    source = processing.input_snapshot(presentation_id)
    # Input is the processing owner's upstream material, never this pane's result.
    if draft:
        raw = dict(state.draft_recipe)
        if raw.get("ui_mode") == "pipeline_graph":
            raise ValueError("Personal presentation processing cannot execute a full processing graph.")
        if raw.get("ui_mode") == "pipeline_linear":
            spec = deserialize_pipeline_spec_strict(raw["pipeline"])
        elif raw.get("ui_mode") == "single_method":
            mode = dict(raw.get("pipeline") or {}).get("cv_mode", "general")
            method = get_method(raw["single_method"], cv_mode=mode)
            if method is None or not method.step_type:
                raise ValueError("Personal operation has no processing-chain contract.")
            params = dict(dict(raw.get("method_params") or {}).get(raw["single_method"]) or {})
            spec = PipelineSpec(cv_mode=mode, steps=[new_step(method.step_type, params)])
        else:
            raise ValueError("The personal pane draft contains no executable operation.")
        source_recipe = {}
    else:
        recipe = CVExecutionRecipeGraph.from_dict(state.to_dict()["last_applied_recipe"])
        node = next((n for n in recipe.nodes if n.node_id == recipe.root_node_id), None)
        if node is None or not node.steps:
            raise ValueError("The applied presentation has no operation steps.")
        steps = []
        for value in node.steps:
            method = get_method_by_step_type(value.method_key, cv_mode=recipe.cv_mode) or get_method(value.method_key, cv_mode=recipe.cv_mode)
            if method is None or not method.step_type:
                raise ValueError(f"Applied operation contract is unavailable: {value.method_key}")
            steps.append(new_step(method.step_type, dict(value.params)))
        spec = PipelineSpec(cv_mode=recipe.cv_mode, steps=steps)
        source_recipe = recipe.to_dict()
    descriptors = [get_method_by_step_type(step.type, cv_mode=spec.cv_mode).get_descriptor() for step in spec.steps]
    decision = validate_presentation_pipeline(descriptors)
    if not decision.allowed:
        raise ValueError("The personal pane recipe is not presentation-eligible.")
    value = CVFrozenInput.freeze(source.image, presentations.spec(state.input_presentation_id).label,
                                 provenance={"source_ref": source.canonical_source_ref, "source_revision": source.source_revision,
                                             "context_revision": source.context_revision, "rect": list(source.rect),
                                             "input_presentation_id": source.presentation_id})
    case = CVVariantCase.capture(presentations.spec(presentation_id).label, spec, pipeline_spec_to_graph_spec(spec),
                                 change_json=_object_json({"imported_presentation": presentation_id,
                                                           "state": "draft_unrun" if draft else "applied_snapshot",
                                                           "source_recipe": source_recipe}))
    preflight_case(case)
    return case, value
