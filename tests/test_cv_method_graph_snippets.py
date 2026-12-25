from __future__ import annotations

from screen_selector.cv.pipeline.method_graph_ui.adapters import graph_spec_to_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_catalog
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.conversion import (
    ConversionCategory,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphNodeSpec,
    GraphOutputBinding,
    GraphSpec,
)
from screen_selector.cv.pipeline.method_graph_ui.snippets import (
    build_method_flow_snippet_package,
    get_method_flow_snippets,
)


PREPROCESS_SNIPPET_EXPECTATIONS = {
    "preprocess_ocr_cleanup": {
        "steps": [
            "preprocess_grayscale",
            "preprocess_clahe",
            "preprocess_gamma",
            "text_ocr",
        ],
        "output_kind": "text",
        "params": {
            "preprocess_grayscale": {"keep_channels": True},
            "preprocess_clahe": {
                "color_mode": "gray",
                "clip_limit": 2.0,
                "tile_grid": 8,
            },
            "preprocess_gamma": {"gamma": 1.0},
        },
    },
    "preprocess_stable_contours": {
        "steps": [
            "preprocess_grayscale",
            "preprocess_gaussian_blur",
            "canny",
        ],
        "output_kind": "contours",
        "params": {
            "preprocess_grayscale": {"keep_channels": True},
            "preprocess_gaussian_blur": {"kernel": 5, "sigma": 0.0},
            "canny": {"blur": 0},
        },
    },
    "preprocess_speckle_cleanup": {
        "steps": [
            "preprocess_grayscale",
            "preprocess_median_blur",
            "adaptive_threshold",
        ],
        "output_kind": "contours",
        "params": {
            "preprocess_grayscale": {"keep_channels": True},
            "preprocess_median_blur": {"kernel": 3},
        },
    },
}


GEOMETRY_PREPROCESS_SNIPPET_EXPECTATIONS = {
    "preprocess_ocr_upscale_cleanup": {
        "steps": [
            "preprocess_resize",
            "preprocess_grayscale",
            "preprocess_clahe",
            "preprocess_gamma",
            "text_ocr",
        ],
        "geometry_nodes": ["preprocess_resize"],
        "output_kind": "text",
        "params": {
            "preprocess_resize": {
                "mode": "scale",
                "scale": 2.0,
                "interpolation": "area_or_cubic",
            },
            "preprocess_grayscale": {"keep_channels": True},
            "preprocess_clahe": {
                "color_mode": "gray",
                "clip_limit": 2.0,
                "tile_grid": 8,
            },
            "preprocess_gamma": {"gamma": 1.0},
        },
    },
}


GEOMETRY_CHANGING_NODE_TYPES = {
    "preprocess_resize",
    "preprocess_crop_pad",
    "preprocess_rotate",
    "preprocess_deskew",
}


def _spec_from_snippet(snippet_id: str) -> GraphSpec:
    package = build_method_flow_snippet_package(snippet_id)
    assert package is not None
    result_nodes = [
        node
        for node in package.nodes
        if str(node.node_type or "") == "result_output"
    ]
    assert len(result_nodes) == 1
    return GraphSpec(
        nodes=list(package.nodes),
        edges=list(package.edges),
        output_binding=GraphOutputBinding(
            result_node_id=result_nodes[0].id,
        ),
    )


def _node_by_type(nodes: list[GraphNodeSpec], node_type: str) -> GraphNodeSpec:
    matches = [node for node in nodes if node.node_type == node_type]
    assert len(matches) == 1
    return matches[0]


def _port_kind(node: GraphNodeSpec, port_key: str, *, outputs: bool) -> str:
    ports = node.outputs if outputs else node.inputs
    for port in ports or ():
        if str(port.key or "") == str(port_key or ""):
            return str(port.kind or "")
    raise AssertionError(f"Missing port {port_key!r} on {node.node_type!r}")


def test_preprocess_snippets_are_registered_with_metadata() -> None:
    snippets = get_method_flow_snippets()

    for snippet_id, expected in PREPROCESS_SNIPPET_EXPECTATIONS.items():
        snippet = snippets.get(snippet_id)
        assert snippet is not None
        assert snippet.category == "preprocess"
        assert snippet.export_policy == "linear_chain"
        assert snippet.output_kind == expected["output_kind"]
        assert "preprocess" in snippet.keywords

    for snippet_id, expected in GEOMETRY_PREPROCESS_SNIPPET_EXPECTATIONS.items():
        snippet = snippets.get(snippet_id)
        assert snippet is not None
        assert snippet.category == "preprocess_geometry"
        assert snippet.export_policy == "linear_chain"
        assert snippet.output_kind == expected["output_kind"]
        assert "geometry" in snippet.keywords


def test_preprocess_snippet_packages_are_valid_linear_chains() -> None:
    catalog = get_graph_node_catalog()

    for snippet_id, expected in PREPROCESS_SNIPPET_EXPECTATIONS.items():
        package = build_method_flow_snippet_package(snippet_id)
        assert package is not None
        assert package.frames
        assert package.anchor[0] <= 0.0
        assert package.anchor[1] <= 28.0

        unknown = [
            node.node_type
            for node in package.nodes
            if node.node_type not in catalog
        ]
        assert unknown == []
        assert set(node.node_type for node in package.nodes).isdisjoint(
            GEOMETRY_CHANGING_NODE_TYPES
        )

        node_by_id = {node.id: node for node in package.nodes}
        for edge in package.edges:
            source = node_by_id[edge.source_node_id]
            target = node_by_id[edge.target_node_id]
            source_kind = _port_kind(source, edge.source_port_key, outputs=True)
            target_kind = _port_kind(target, edge.target_port_key, outputs=False)
            assert source_kind == target_kind

        x_positions = [float(node.position[0]) for node in package.nodes]
        assert x_positions == sorted(x_positions)
        frame = package.frames[0]
        assert float(frame.position[0]) <= min(x_positions)
        assert float(frame.position[0]) + float(frame.size[0]) >= max(x_positions)

        spec = _spec_from_snippet(snippet_id)
        plan = compile_graph_spec(spec)
        assert plan.compatible, plan.issues
        assert plan.linear_pipeline_exportable

        conversion = graph_spec_to_pipeline_spec(spec)
        assert conversion.compatible, conversion.issues
        assert conversion.spec is not None
        assert conversion.category is ConversionCategory.LOWERED
        assert conversion.requires_confirmation is True
        assert any(
            item.code == "graph_to_linear_result_filter_lowered"
            for item in conversion.diagnostics
        )
        assert [step.type for step in conversion.spec.steps] == expected["steps"]


def test_preprocess_snippet_default_overrides_are_explicit() -> None:
    for snippet_id, expected in PREPROCESS_SNIPPET_EXPECTATIONS.items():
        spec = _spec_from_snippet(snippet_id)
        for node_type, expected_params in expected["params"].items():
            node = _node_by_type(spec.nodes, node_type)
            for key, value in expected_params.items():
                assert node.params[key] == value


def test_geometry_preprocess_snippet_is_explicit_and_linear_exportable() -> None:
    catalog = get_graph_node_catalog()

    for snippet_id, expected in GEOMETRY_PREPROCESS_SNIPPET_EXPECTATIONS.items():
        package = build_method_flow_snippet_package(snippet_id)
        assert package is not None
        assert package.frames
        assert [
            node.node_type
            for node in package.nodes
            if node.node_type in GEOMETRY_CHANGING_NODE_TYPES
        ] == expected["geometry_nodes"]
        assert all(node.node_type in catalog for node in package.nodes)

        spec = _spec_from_snippet(snippet_id)
        plan = compile_graph_spec(spec)
        assert plan.compatible, plan.issues
        assert plan.linear_pipeline_exportable

        conversion = graph_spec_to_pipeline_spec(spec)
        assert conversion.compatible, conversion.issues
        assert conversion.spec is not None
        assert conversion.category is ConversionCategory.LOWERED
        assert conversion.requires_confirmation is True
        assert any(
            item.code == "graph_to_linear_result_filter_lowered"
            for item in conversion.diagnostics
        )
        assert [step.type for step in conversion.spec.steps] == expected["steps"]

        for node_type, expected_params in expected["params"].items():
            node = _node_by_type(spec.nodes, node_type)
            for key, value in expected_params.items():
                assert node.params[key] == value
