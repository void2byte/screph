"""Shared deterministic Plan 49 method-graph UI workload fixtures."""

from screen_selector.cv.pipeline.method_graph_ui.comment_frames import (
    add_comment_frame,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpec,
    new_graph_edge,
    new_graph_node,
)


METHOD_GRAPH_UI_WORKLOADS = {
    "small": (16, 24, 2, 4),
    "medium": (64, 96, 8, 8),
    "large": (256, 384, 32, 16),
}


def build_method_graph_ui_workload(profile_name: str) -> GraphSpec:
    node_count, edge_count, frame_count, columns = (
        METHOD_GRAPH_UI_WORKLOADS[profile_name]
    )
    nodes = [
        new_graph_node(
            f"method_{index}",
            f"Node {index}",
            position=(
                float((index % columns) * 280),
                float((index // columns) * 180),
            ),
            node_id=f"node-{index}",
        )
        for index in range(node_count)
    ]
    graph = GraphSpec(
        nodes=nodes,
        spec_id=f"test-method-graph-ui-{profile_name}",
        edges=[
            new_graph_edge(
                f"node-{index % node_count}",
                "output",
                f"node-{(index + 1) % node_count}",
                "input",
                edge_id=f"edge-{index}",
            )
            for index in range(edge_count)
        ],
    )
    for index in range(frame_count):
        add_comment_frame(
            graph,
            title=f"Frame {index}",
            position=(float(index * 80), float(index * 40)),
        )
        graph.metadata["comment_frames"][-1]["id"] = f"frame-{index}"
    return graph
