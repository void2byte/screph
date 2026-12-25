"""Semantic projection of embedded definitions; presentation stays authored."""
from __future__ import annotations

from collections.abc import Mapping
import copy


def semantic_node_params(node_type, params):
    values = dict(params or {})
    if node_type not in {"graph_subgraph", "roi_map", "graph_repeat"}:
        return values
    definition = values.get("definition")
    if not isinstance(definition, Mapping):
        return values
    from .composition_contracts import _bounded_tree
    from .models import deserialize_graph_spec, graph_spec_semantic_payload
    try:
        _bounded_tree(definition)
        graph = deserialize_graph_spec(definition["graph"])
    except (KeyError, ValueError, TypeError):
        return values  # Invalid drafts still have a distinct digest and fail validation.
    semantic = {key: copy.deepcopy(value) for key, value in definition.items() if key != "title"}
    semantic["graph"] = graph_spec_semantic_payload(graph)
    values["definition"] = semantic
    return values


def definition_layout(params):
    definition = dict(params or {}).get("definition")
    if not isinstance(definition, Mapping):
        return None
    from .composition_contracts import _bounded_tree
    from .models import deserialize_graph_spec, graph_spec_layout_payload
    try:
        _bounded_tree(definition)
        graph = deserialize_graph_spec(definition["graph"])
        return {"title": definition.get("title"), "graph": graph_spec_layout_payload(graph)}
    except (KeyError, ValueError, TypeError):
        return None
