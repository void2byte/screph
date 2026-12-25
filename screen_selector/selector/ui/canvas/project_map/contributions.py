"""Read only the metadata that Learning and CV owners published on an element."""

from learning_workspace.canvas_dataset_receipts import (
    RECEIPT_KEY, CanvasDatasetReceiptError, validate_receipt,
)
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeRole, deserialize_graph_spec_strict
from screen_selector.cv.pipeline.models import deserialize_pipeline_spec_strict
from screen_selector.selector.application.authoring.cv_state import PROPERTY_KEY, state_from_lifecycle
from screen_selector.selector.application.canvas.project_map.build import Assignment, ImportedSample


def imported_sample(item) -> ImportedSample | None:
    if RECEIPT_KEY not in item.properties:
        return None
    try:
        row = validate_receipt(item.properties[RECEIPT_KEY])
    except CanvasDatasetReceiptError as exc:
        raise ValueError("Invalid Learning receipt") from exc
    return ImportedSample(row["dataset_id"], row["sample_id"], row["annotation_id"],
                          row["materialized_revision"])


def _method_name(step_type: str, cv_mode: str) -> str:
    """A pipeline step and a single assignment of the same method are one method on the map."""
    method = get_method_by_step_type(step_type, cv_mode=cv_mode)
    return method.name if method else step_type


def assignment(item) -> Assignment | None:
    binding = element_binding(item)
    if binding is None:
        return None
    ui_mode = binding["ui_mode"]
    if ui_mode == "single_method":
        methods = (binding["mode"],)
    else:
        if ui_mode == "pipeline_linear":
            spec = deserialize_pipeline_spec_strict(binding["pipeline"])
            steps = (step.type for step in spec.steps if step.enabled)
        else:
            spec = deserialize_graph_spec_strict(binding["graph"])
            steps = (node.node_type for node in spec.nodes
                     if node.enabled and node.role == GraphNodeRole.METHOD)
        methods = tuple(_method_name(step, binding["cv_mode"]) for step in steps)
    run = ""
    if PROPERTY_KEY in item.properties:
        # The state itself is asked from its owner when it is shown. Here only a saved result counts.
        lifecycle = state_from_lifecycle(item.id, item.properties[PROPERTY_KEY], binding)
        if lifecycle.result_saved and lifecycle.result:
            run = lifecycle.result["run_id"]
    return Assignment(ui_mode, methods, run)
