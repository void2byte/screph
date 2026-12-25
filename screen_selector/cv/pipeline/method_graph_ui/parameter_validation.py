"""Dispatch authored-parameter checks to the node's existing owner."""

import json

from ...methods.core.registry import get_method_by_step_type
from .control_contracts import validate_control_params
from .composition_contracts import validate_composition_params


def validate_graph_node_params(node_type, params, *, cv_mode=None):
    try:
        json.dumps(params, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError("Operation parameters must contain finite JSON data.") from exc
    validate_control_params(node_type, params)
    composition = validate_composition_params(node_type, params)
    if composition is not None and node_type != "graph_input" and cv_mode is not None:
        expected = str(getattr(cv_mode, "value", cv_mode))
        if composition["definition"]["graph"].get("cv_mode", "general") != expected:
            raise ValueError("Nested definition and outer graph must use the same CV mode.")
    method = get_method_by_step_type(node_type, cv_mode=cv_mode)
    if method is not None:
        method.validate_params(params)
