"""Compile one output's ancestry without mutating the authored graph."""
from __future__ import annotations

import copy

from .catalog import build_graph_node
from .compiler import compile_graph_spec
from .models import GraphNodeRole, GraphOutputBinding, graph_spec_semantic_digest, new_graph_edge

INSPECTABLE_KINDS = {"image", "mask", "contours", "detections", "elements", "text", "values", "transform_2d"}


def build_target_graph(spec, node_id, port_key):
    if spec.execution_family != "frame":
        raise ValueError("Choose a frame graph to inspect one output.")
    nodes = {node.id: node for node in spec.nodes}
    selected = nodes.get(node_id)
    if selected is None or not selected.enabled or selected.role not in {GraphNodeRole.METHOD, GraphNodeRole.CONTROL}:
        raise ValueError("Choose an enabled operation with an output.")
    port = next((port for port in selected.outputs if port.key == port_key), None)
    if port is None or port.kind not in INSPECTABLE_KINDS:
        raise ValueError("Choose an image, mask, collection, text or data output.")
    ancestry, pending = set(), [node_id]
    while pending:
        current = pending.pop()
        if current in ancestry:
            continue
        ancestry.add(current)
        pending.extend(edge.source_node_id for edge in spec.edges if edge.enabled and edge.target_node_id == current)
    graph = copy.deepcopy(spec)
    graph.nodes = [node for node in graph.nodes if node.id in ancestry]
    graph.edges = [edge for edge in graph.edges if edge.enabled and edge.target_node_id in ancestry and edge.source_node_id in ancestry]
    sink = build_graph_node("result_output", node_id="inspection-result", cv_mode=spec.cv_mode)
    while sink.id in nodes:
        sink.id += "-output"
    graph.nodes.append(sink)
    sink_port = next(item.key for item in sink.inputs if item.kind == port.kind)
    graph.edges.append(new_graph_edge(node_id, port_key, sink.id, sink_port))
    graph.output_binding = GraphOutputBinding(result_node_id=sink.id)
    graph.metadata["target_inspection"] = {"node_id": node_id, "port_key": port_key,
        "authored_digest": graph_spec_semantic_digest(spec)}
    plan = compile_graph_spec(graph)
    if not plan.compatible:
        raise ValueError("; ".join(plan.issues))
    return graph, plan
