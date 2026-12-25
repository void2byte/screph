"""Lossless graph projection for switching authoring views."""

from copy import deepcopy

from ..models import PipelineSpec
from ..mutation_service import clone_pipeline_spec
from .adapters import graph_spec_to_pipeline_spec, pipeline_spec_to_graph_spec
from .compiler import compile_graph_spec, compiled_graph_linear_projection_digest
from .models import GraphSpec, graph_spec_semantic_payload


def _view_semantics(graph: GraphSpec) -> dict:
    payload = graph_spec_semantic_payload(graph)
    # Connection IDs are newly allocated by the chain adapter. Endpoints,
    # enablement and metadata determine whether those connections are equal.
    for edge in payload["edges"]:
        edge.pop("id", None)
    payload["edges"].sort(key=lambda edge: (
        edge["source_node_id"], edge["source_port_key"],
        edge["target_node_id"], edge["target_port_key"],
    ))
    return payload


def linear_view_projection(linear: PipelineSpec, graph: GraphSpec) -> PipelineSpec | None:
    # The graph makes implicit chain adapters explicit. Parameter-only edits
    # must not insert those generated adapters as additional authored steps.
    candidate = clone_pipeline_spec(linear)
    nodes = {node.id: node for node in graph.nodes}
    if candidate.cv_mode == graph.cv_mode and all(
        step.id in nodes and nodes[step.id].node_type == step.type
        for step in candidate.steps
    ):
        for step in candidate.steps:
            step.params = deepcopy(nodes[step.id].params)
            step.enabled = nodes[step.id].enabled
        candidate_graph = pipeline_spec_to_graph_spec(candidate)
        if _view_semantics(candidate_graph) == _view_semantics(graph):
            return candidate
    else:
        candidate_graph = None

    conversion = graph_spec_to_pipeline_spec(graph)
    if not conversion.can_apply_automatically or conversion.spec is None:
        return None
    if candidate_graph is not None:
        candidate_plan = compile_graph_spec(candidate_graph)
        if candidate_plan.compatible and (
            compiled_graph_linear_projection_digest(candidate_plan)
            == conversion.source_projection_digest
        ):
            return candidate

    candidate.steps = deepcopy(conversion.spec.steps)
    candidate.cv_mode = conversion.spec.cv_mode
    return candidate
