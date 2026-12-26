from __future__ import annotations

import numpy as np
import pytest

from screen_selector.cv.methods.core.output_modes import OUTPUT_SELECTION_METADATA_KEY
from screen_selector.cv.methods.core.types import CVFrame, CVResult, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.adapters import (
    graph_spec_to_pipeline_spec,
    pipeline_spec_to_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.catalog import (
    build_graph_node,
    get_graph_node_descriptor,
    reconcile_graph_node_contracts,
)
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.conversion import (
    ConversionCategory,
    ConversionTarget,
)
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import (
    FRAME_SOURCE_IDENTITY_DATA_KEY,
    _analyze_method_flow_runtime_with_plan,
    analyze_method_flow_runtime,
    run_method_flow_on_frame_traced,
)
from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
from screen_selector.cv.pipeline.method_graph_ui.extract_contours_contract import (
    EXTRACT_CONTOURS_IMAGE_MODE,
    extract_contours_input_mode,
)
from screen_selector.cv.utils.contour_preview import build_contours_preview_qimage
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphPortSpec,
    GraphSpec,
    new_graph_edge,
)
from screen_selector.cv.pipeline.method_graph_ui.validation import analyze_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.reference_inputs import REFERENCE_IMAGE_PORTS
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.registry import get_step_definitions


def _frame() -> CVFrame:
    return CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8))


def _bound_graph(**kwargs) -> GraphSpec:
    return GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="result"),
        **kwargs,
    )


def test_linear_import_builds_executable_image_only_graph() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="gamma",
                    type="preprocess_gamma",
                    params={"gamma": 0.5},
                )
            ]
        )
    )

    sink = next(node for node in graph.nodes if node.node_type == "result_output")
    assert any(
        edge.source_node_id == "gamma"
        and edge.source_port_key == "image"
        and edge.target_node_id == sink.id
        and edge.target_port_key == "image"
        for edge in graph.edges
    )

    source_identity = {
        "canonical_source_ref": "test://graph-transition",
        "source_revision": 3,
        "context_revision": 1,
    }
    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(
            np.full((12, 12, 3), 100, dtype=np.uint8),
            source_identity=source_identity,
        ),
        graph,
    )

    assert frame.metrics.get("error") in (None, "")
    assert frame.image is not None
    assert [entry["type"] for entry in trace] == [
        "source_image",
        "preprocess_gamma",
        "result_output",
    ]
    assert frame.data[OUTPUT_SELECTION_METADATA_KEY] == {
        "selected_output_modes": ["cutout"],
        "source": "advanced_method_flow_node",
        "step_id": "gamma",
        "step_type": "preprocess_gamma",
    }
    assert frame.metrics["pipeline_source_identity"] == source_identity
    step_evidence = frame.metrics["pipeline_steps"][0]
    assert (
        step_evidence["spatial_generation_before"],
        step_evidence["spatial_generation_after"],
        step_evidence["content_generation_before"],
        step_evidence["content_generation_after"],
        step_evidence["source_identity_stable"],
    ) == (0, 0, 0, 1, True)
    method_trace = next(
        entry for entry in trace if entry["type"] == "preprocess_gamma"
    )
    assert method_trace["debug"]["transition"] == {
        "spatial_generation_before": 0,
        "spatial_generation_after": 0,
        "content_generation_before": 0,
        "content_generation_after": 1,
        "source_identity_stable": True,
    }


def test_method_flow_publishes_mask_output_selection() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="edges",
                    type="canny",
                    params={
                        "threshold1": 20,
                        "threshold2": 60,
                        "blur": 3,
                        "output_mode": ["binary"],
                    },
                )
            ]
        )
    )

    frame, _trace = run_method_flow_on_frame_traced(_frame(), graph)

    assert frame.mask is not None
    assert frame.data[OUTPUT_SELECTION_METADATA_KEY] == {
        "selected_output_modes": ["binary"],
        "source": "advanced_method_flow_node",
        "step_id": "edges",
        "step_type": "canny",
    }


def test_contours_render_as_geometry_in_node_port_edge_and_result_previews() -> None:
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    image[20:60, 30:90] = 255
    contour_node = build_graph_node("extract_contours", node_id="contours")
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("canny", node_id="edges"),
            contour_node,
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "edges", "image"),
            new_graph_edge("edges", "mask", "contours", "mask"),
            new_graph_edge(
                "contours",
                "contours",
                "result",
                "contours",
                edge_id="contours-result",
            ),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(image),
        graph,
    )

    assert [(port.key, port.kind) for port in contour_node.outputs] == [
        ("contours", "contours")
    ]
    assert frame.mask is None
    assert len(frame.contours or []) > 0
    assert frame.preview_qimg is not None
    contour_trace = next(item for item in trace if item["id"] == "contours")
    assert contour_trace["qimg"] is not None
    assert len(contour_trace["output_payloads"]) == 1
    assert contour_trace["output_payloads"][0]["kind"] == "contours"
    assert contour_trace["output_payloads"][0]["preview_qimg"] is not None
    edge_payload = next(
        item
        for item in frame.artifacts["method_flow_edge_payloads"]
        if item["id"] == "contours-result"
    )
    assert edge_payload["preview_qimg"] is not None


def test_extract_contours_contract_exposes_standard_and_advanced_inputs() -> None:
    node = build_graph_node("extract_contours", node_id="contours")

    assert [(port.key, port.kind, port.optional) for port in node.inputs] == [
        ("mask", "mask", True),
        ("image", "image", True),
    ]
    param_names = {
        param.name
        for param in get_step_definitions()["extract_contours"].params
    }
    assert {
        "threshold1",
        "threshold2",
        "blur",
        "aperture_size",
        "l2gradient",
        "area_min",
        "area_max",
        "circularity_min",
    }.issubset(param_names)


def test_extract_contours_advanced_image_input_runs_internal_canny() -> None:
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    image[20:60, 30:90] = 255
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "extract_contours",
                node_id="contours",
                params={
                    "threshold1": 20,
                    "threshold2": 80,
                    "blur": 3,
                    "area_min": 1,
                },
            ),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "contours", "image"),
            new_graph_edge("contours", "contours", "result", "contours"),
        ],
    )

    report = analyze_graph_spec(graph)
    frame, _trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(image),
        graph,
    )

    assert report.compatible is True
    assert extract_contours_input_mode(graph, "contours") == EXTRACT_CONTOURS_IMAGE_MODE
    assert len(frame.contours or []) > 0


def test_connecting_extract_contours_image_replaces_mask_input_atomically() -> None:
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("extract_contours", node_id="contours"),
        ],
        edges=[new_graph_edge("edges", "mask", "contours", "mask")],
    )

    result = connect_graph_nodes(
        graph,
        source_node_id="source",
        source_port_key="image",
        target_node_id="contours",
        target_port_key="image",
    )

    assert result.ok is True
    contour_inputs = [
        (edge.source_node_id, edge.target_port_key)
        for edge in graph.edges
        if edge.target_node_id == "contours"
    ]
    assert contour_inputs == [("source", "image")]


def test_linear_extract_contours_uses_image_only_when_no_mask_is_available() -> None:
    image_graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[StepSpec(id="contours", type="extract_contours", params={})]
        )
    )
    mask_graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="edges", type="canny", params={}),
                StepSpec(id="contours", type="extract_contours", params={}),
            ]
        )
    )

    assert extract_contours_input_mode(image_graph, "contours") == "image"
    assert extract_contours_input_mode(mask_graph, "contours") == "mask"


def test_opencv_contour_preview_uses_overlay_and_dark_fallback() -> None:
    contour = np.asarray(
        [[[10, 10]], [[50, 10]], [[50, 40]], [[10, 40]]],
        dtype=np.int32,
    )
    reference = np.full((60, 80, 3), 240, dtype=np.uint8)

    overlay = build_contours_preview_qimage(
        [contour],
        reference_image=reference,
    )
    fallback = build_contours_preview_qimage([contour])

    assert overlay is not None
    assert (overlay.width(), overlay.height()) == (80, 60)
    outline = overlay.pixelColor(10, 10)
    assert outline.red() > 180
    assert outline.green() > 100
    assert outline.blue() < 80
    assert fallback is not None
    assert fallback.width() > 0
    assert fallback.height() > 0


def test_source_only_selected_result_is_not_visible_cv_success() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="unused-method"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "unused-method", "image"),
            new_graph_edge("source", "image", "result", "image"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)

    assert frame.image is None
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.metrics["method_flow_no_visible_result"] is True
    assert frame.issue_data()[0]["code"] == "method_flow_no_visible_result"
    assert frame.metrics["compiled_result_outcome"]["state"] == "error"
    assert {
        item["state"]
        for item in frame.metrics["compiled_result_outcome"]["payloads"]
    } == {"error"}
    assert [entry["type"] for entry in trace] == [
        "source_image",
        "result_output",
    ]
    assert all(entry["id"] != "unused-method" for entry in trace)


def test_linear_import_does_not_activate_optional_point_prompt() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(steps=[StepSpec(id="sam", type="mobile_sam", params={})])
    )

    assert not any(
        edge.target_node_id == "sam" and edge.target_port_key == "point"
        for edge in graph.edges
    )
    support = analyze_method_flow_runtime(graph, frame=_frame())
    assert support.requires_point_prompt is False
    assert support.executable, support.issues


def test_linear_import_bypasses_disabled_steps_without_breaking_links() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(
                    id="disabled-gamma",
                    type="preprocess_gamma",
                    params={"gamma": 0.5},
                    enabled=False,
                ),
                StepSpec(id="edges", type="canny", params={}),
            ]
        )
    )

    disabled = next(node for node in graph.nodes if node.id == "disabled-gamma")
    assert disabled.metadata["linear_import_bypassed"] is True
    assert not any(
        edge.source_node_id == disabled.id or edge.target_node_id == disabled.id
        for edge in graph.edges
    )
    assert any(
        edge.source_node_id == "graph-source-image"
        and edge.target_node_id == "edges"
        and edge.target_port_key == "image"
        for edge in graph.edges
    )
    support = analyze_method_flow_runtime(graph, frame=_frame())
    assert support.executable, support.issues


def test_multi_payload_links_between_same_methods_remain_linear_exportable() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="masker", type="adaptive_threshold", params={}),
                StepSpec(id="edges", type="canny", params={}),
            ]
        )
    )

    conversion = graph_spec_to_pipeline_spec(graph)

    assert conversion.compatible, conversion.issues
    assert conversion.spec is not None
    assert conversion.category is ConversionCategory.LOSSLESS
    assert conversion.requires_confirmation is False
    assert conversion.parity_proven is True
    report_payload = conversion.to_data()
    assert report_payload["schema_version"] == "0.2.0"
    assert report_payload["category"] == "lossless"
    assert report_payload["compatible"] is True
    assert report_payload["parity_proven"] is True
    assert report_payload["source_semantic_digest"]
    assert report_payload["compiled_plan_digest"]
    assert report_payload["target_semantic_digest"]
    assert report_payload["source_projection_digest"]
    assert report_payload["roundtrip_projection_digest"]
    assert [step.type for step in conversion.spec.steps] == [
        "adaptive_threshold",
        "apply_mask_to_image",
        "canny",
    ]


def test_linear_mask_adapter_invalidates_stale_derived_payload_providers() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="detector", type="yolo_seg", params={}),
                StepSpec(id="reid", type="visual_reid", params={}),
            ]
        )
    )

    sink = next(node for node in graph.nodes if node.node_type == "result_output")
    assert not any(
        edge.source_node_id == "detector"
        and edge.source_port_key == "detections"
        and edge.target_node_id == sink.id
        for edge in graph.edges
    )

    conversion = graph_spec_to_pipeline_spec(graph)
    assert conversion.category is ConversionCategory.LOSSLESS
    assert conversion.compatible is True
    assert conversion.parity_proven is True


def test_graph_to_linear_report_tracks_authoring_lowering() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[
                StepSpec(id="gamma", type="preprocess_gamma", params={}),
                StepSpec(
                    id="disabled-edges",
                    type="canny",
                    enabled=False,
                    params={},
                ),
            ]
        )
    )
    graph.metadata["comment_frames"] = [{"id": "group-1"}]

    conversion = graph_spec_to_pipeline_spec(graph)

    assert conversion.compatible is True
    assert conversion.category is ConversionCategory.LOWERED
    assert conversion.requires_confirmation is True
    assert [step.id for step in conversion.spec.steps] == ["gamma"]
    diagnostics = {item.code: item for item in conversion.diagnostics}
    assert diagnostics["graph_to_linear_disabled_methods_omitted"].node_ids == (
        "disabled-edges",
    )
    assert (
        diagnostics["graph_to_linear_comment_frames_omitted"].field_path
        == "metadata.comment_frames"
    )
    assert all(item.recommended_action for item in diagnostics.values())


def test_graph_to_linear_rejects_explicit_preview_binding_semantic_loss() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[StepSpec(id="gamma", type="preprocess_gamma", params={})]
        )
    )
    preview = build_graph_node("preview_output", node_id="preview")
    graph.nodes.append(preview)
    graph.edges.append(
        new_graph_edge(
            "gamma",
            "image",
            "preview",
            "image",
            edge_id="edge-gamma-preview",
        )
    )
    graph.output_binding = GraphOutputBinding(
        result_node_id="graph-result-output",
        preview_node_id="preview",
    )

    conversion = graph_spec_to_pipeline_spec(graph)

    assert conversion.compatible is False
    assert conversion.spec is None
    assert conversion.category is ConversionCategory.LOSSY
    assert "explicit preview output binding" in conversion.issues[-1]
    diagnostic = next(
        item
        for item in conversion.diagnostics
        if item.code == "graph_to_linear_preview_binding_loss"
    )
    assert diagnostic.target is ConversionTarget.FIELD
    assert diagnostic.field_path == "output_binding.preview_node_id"
    assert diagnostic.node_ids == ("preview",)
    assert diagnostic.recommended_action


def test_graph_to_linear_rejects_method_outside_selected_result_path() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "edges", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )

    plan = compile_graph_spec(graph)
    conversion = graph_spec_to_pipeline_spec(graph)

    assert plan.compatible is True
    assert plan.linear_pipeline_exportable is False
    assert any(
        "selected result output does not include method nodes: edges"
        in warning
        for warning in plan.warnings
    )
    assert conversion.compatible is False
    assert conversion.spec is None
    assert conversion.category is ConversionCategory.LOSSY
    diagnostic = next(
        item
        for item in conversion.diagnostics
        if item.code == "graph_to_linear_unselected_method_nodes"
    )
    assert diagnostic.target is ConversionTarget.NODE
    assert diagnostic.node_ids == ("edges",)


def test_graph_to_linear_rejects_stale_result_payload_provider() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "edges", "image"),
            new_graph_edge(
                "source",
                "image",
                "result",
                "image",
                edge_id="edge-source-result",
            ),
            new_graph_edge("edges", "mask", "result", "mask"),
        ],
    )

    plan = compile_graph_spec(graph)
    conversion = graph_spec_to_pipeline_spec(graph)

    assert plan.compatible is True
    assert plan.linear_pipeline_exportable is False
    assert any(
        "image: source (expected edges)" in warning
        for warning in plan.warnings
    )
    assert conversion.compatible is False
    assert conversion.spec is None
    assert conversion.category is ConversionCategory.LOSSY
    diagnostic = next(
        item
        for item in conversion.diagnostics
        if item.code == "graph_to_linear_result_provider_mismatch"
    )
    assert diagnostic.target is ConversionTarget.EDGE
    assert diagnostic.edge_ids == ("edge-source-result",)
    assert {"source", "edges", "result"}.issubset(diagnostic.node_ids)
    assert diagnostic.details["mismatches"][0]["payload_kind"] == "image"
    assert diagnostic.recommended_action


def test_every_image_sourced_pipeline_step_imports_as_executable_graph() -> None:
    from screen_selector.cv.methods.core.registry import get_method_descriptor_by_step_type

    checked: list[str] = []
    result_kinds = {port.kind for port in get_graph_node_descriptor("result_output").inputs}
    for step_type in get_step_definitions():
        descriptor = get_graph_node_descriptor(step_type)
        method_descriptor = get_method_descriptor_by_step_type(step_type)
        assert method_descriptor is not None
        if not method_descriptor.supports_pipeline:
            assert descriptor is None, step_type
            continue
        assert descriptor is not None
        required_kinds = {
            str(port.kind or "")
            for port in descriptor.inputs
            if not port.optional
        }
        if required_kinds != {"image"}:
            continue
        graph = pipeline_spec_to_graph_spec(
            PipelineSpec(steps=[StepSpec(id=f"node-{step_type}", type=step_type, params={})])
        )
        support = analyze_method_flow_runtime(graph, frame=_frame())
        if not result_kinds.intersection(port.kind for port in descriptor.outputs):
            # Metrics/artifact-only operations cannot yet publish a typed graph
            # result. The adapter must not invent an image fallback for them.
            assert not support.executable, step_type
            assert not any(edge.target_node_id == graph.output_binding.result_node_id for edge in graph.edges)
            continue
        if step_type in REFERENCE_IMAGE_PORTS:
            reference_port = REFERENCE_IMAGE_PORTS[step_type][0]
            assert not support.executable
            assert any(reference_port in issue for issue in support.issues)
            continue
        assert support.executable, (step_type, support.issues)
        checked.append(step_type)

    assert len(checked) >= 30


def test_validation_checks_required_ports_not_only_payload_kinds() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("image_blend", node_id="merge"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "merge", "image_a"),
            new_graph_edge("merge", "image", "result", "image"),
        ],
    )

    report = analyze_graph_spec(graph)

    assert report.compatible is False
    assert "image_b" in "\n".join(report.node_reports["merge"].issues)


def test_validation_rejects_output_binding_to_non_sink_node() -> None:
    graph = pipeline_spec_to_graph_spec(
        PipelineSpec(
            steps=[StepSpec(id="gamma", type="preprocess_gamma", params={})]
        )
    )
    graph.output_binding = GraphOutputBinding(result_node_id="gamma")

    report = analyze_graph_spec(graph)

    assert report.compatible is False
    assert "must reference a result_output" in "\n".join(report.issues)


def test_graph_compile_permits_explicit_edges_after_linear_terminal_method() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("text_ocr", node_id="ocr"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "ocr", "image"),
            new_graph_edge("ocr", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )

    plan = compile_graph_spec(graph)

    assert plan.compatible
    assert not plan.linear_pipeline_exportable
    assert any(item.code == "graph_to_linear_method_contract_unsupported"
               for item in plan.linear_export_diagnostics)


def test_runtime_preflight_uses_compiled_graph_snapshot() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )
    plan = compile_graph_spec(graph)
    graph.nodes.clear()
    graph.edges.clear()

    support = _analyze_method_flow_runtime_with_plan(
        graph,
        plan,
        frame=_frame(),
    )

    assert support.executable is True
    assert support.issues == []
    assert support.ordered_method_node_ids == ["gamma"]


def test_graph_runtime_uses_typed_compiled_result_binding() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )
    plan = compile_graph_spec(graph)

    assert plan.plan_schema_version == "0.3.0"
    assert plan.result_binding.result_sink_id == "result"
    assert len(plan.result_binding.payloads) == 1
    payload_binding = plan.result_binding.payloads[0]
    assert payload_binding.key == "result:image"
    assert payload_binding.producer_id == "gamma"
    assert payload_binding.producer_port == "image"
    assert payload_binding.coordinate_space == "current"

    frame, _trace = run_method_flow_on_frame_traced(
        _frame(),
        graph,
        compiled_plan=plan,
    )

    assert frame.metrics["compiled_result_binding"] == (
        plan.result_binding.to_dict()
    )
    outcome = frame.metrics["compiled_result_outcome"]
    assert outcome["state"] == "present"
    assert outcome["payloads"][0]["state"] == "present"


def test_lazy_executor_uses_compiled_topology_and_params(monkeypatch) -> None:
    from screen_selector.cv.methods.core import registry as method_registry
    from screen_selector.cv.pipeline.method_graph_ui import (
        lazy_runtime as lazy_runtime_module,
    )

    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.5},
            ),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )
    plan = compile_graph_spec(graph)
    gamma_method = method_registry.get_method_by_step_type("preprocess_gamma")
    assert gamma_method is not None
    original_run = gamma_method.run_node_result
    seen_params = []

    def record_params(frame, params, *, context):
        seen_params.append(dict(params))
        return original_run(frame, params, context=context)

    monkeypatch.setattr(gamma_method, "run_node_result", record_params)
    monkeypatch.setattr(
        lazy_runtime_module,
        "compile_graph_spec",
        lambda _spec: plan,
    )
    monkeypatch.setattr(
        method_registry,
        "get_method_by_step_type",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("executor must use compiled implementation binding")
        ),
    )
    graph.nodes.clear()
    graph.edges.clear()

    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)

    assert frame.metrics.get("error") in (None, "")
    assert seen_params[0]["gamma"] == 0.5
    assert [entry["id"] for entry in trace] == [
        "source",
        "gamma",
        "result",
    ]


def test_lazy_executor_rejects_stale_supplied_compiled_plan() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.5},
            ),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )
    plan = compile_graph_spec(graph)
    graph.nodes[1].params["gamma"] = 1.5

    with pytest.raises(ValueError, match="does not match"):
        run_method_flow_on_frame_traced(
            _frame(),
            graph,
            compiled_plan=plan,
        )


def test_graph_compile_fails_closed_without_method_implementation(
    monkeypatch,
) -> None:
    from screen_selector.cv.pipeline.method_graph_ui import (
        compiler as compiler_module,
    )

    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )
    monkeypatch.setattr(
        compiler_module.method_registry,
        "get_method_by_step_type",
        lambda *_args, **_kwargs: None,
    )

    plan = compile_graph_spec(graph)

    assert plan.compatible is False
    assert (
        'Gamma: No CV method implementation is registered for step '
        '"preprocess_gamma".'
    ) in plan.issues
    gamma = next(node for node in plan.nodes if node.node_id == "gamma")
    assert gamma.implementation is None
    assert gamma.runtime_supported is False


def test_validation_rejects_multiple_links_to_single_input() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source-a"),
            build_graph_node("source_image", node_id="source-b"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source-a", "image", "gamma", "image"),
            new_graph_edge("source-b", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )

    report = analyze_graph_spec(graph)

    assert report.compatible is False
    assert "accepts only one" in "\n".join(report.node_reports["gamma"].issues)


def test_validation_warns_about_unused_duplicate_runtime_boundary_nodes() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source-a"),
            build_graph_node("source_image", node_id="source-b"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source-a", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )

    report = analyze_graph_spec(graph)

    assert report.compatible is True
    assert '2 enabled "source_image" nodes' in "\n".join(report.warnings)
    graph.edges.append(new_graph_edge("source-b", "image", "gamma", "image"))
    assert not analyze_graph_spec(graph).compatible


def test_validation_and_runtime_reconcile_stale_ports_without_mutating_spec() -> None:
    gamma = build_graph_node("preprocess_gamma", node_id="gamma")
    gamma.inputs = (GraphPortSpec("legacy_image", "image"),)
    gamma.outputs = (GraphPortSpec("legacy_result", "image"),)
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            gamma,
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "result", "image"),
        ],
    )

    report = analyze_graph_spec(graph)
    reconciliation = reconcile_graph_node_contracts(graph)
    frame, _trace = run_method_flow_on_frame_traced(_frame(), graph)

    assert report.compatible, report.issues
    assert report.contract_changes["gamma"] == ["inputs", "outputs"]
    assert gamma.inputs[0].key == "legacy_image"
    assert gamma.outputs[0].key == "legacy_result"
    resolved_gamma = next(
        node for node in reconciliation.spec.nodes if node.id == "gamma"
    )
    assert resolved_gamma.inputs[0].key == "image"
    assert resolved_gamma.outputs[0].key == "image"
    assert frame.metrics.get("error") in (None, "")


def test_merge_rejects_branches_with_different_spatial_generation() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_resize",
                node_id="resize",
                params={"mode": "scale", "scale": 0.5},
            ),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.8},
            ),
            build_graph_node("merge_image", node_id="merge"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "resize", "image"),
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("resize", "image", "merge", "images", edge_id="input-a"),
            new_graph_edge("gamma", "image", "merge", "images", edge_id="input-b"),
            new_graph_edge("merge", "image", "result", "image"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)

    issues = {issue["code"]: issue for issue in frame.issue_data()}
    assert "method_flow_incoherent_merge_input" in issues
    assert (
        issues["method_flow_incoherent_merge_input"]["details"]["kind"]
        == "spatial_state"
    )
    trace_by_id = {entry["id"]: entry for entry in trace}
    assert trace_by_id["merge"]["runtime_state"] == "error"
    assert trace_by_id["merge"]["debug"]["coherence_mismatch"][
        "spatial_generation_by_port"
    ] == {"input-a": 1, "input-b": 0}


def test_merge_rejects_upstream_error_instead_of_using_other_branch(
    monkeypatch,
) -> None:
    from screen_selector.cv.methods.core import registry as method_registry

    gamma_method = method_registry.get_method_by_step_type("preprocess_gamma")
    assert gamma_method is not None

    def fail_branch(frame, _params, *, context):
        return CVResult.failure(
            "synthetic branch failure",
            status=CVResultStatus.RUNTIME_ERROR,
            code="synthetic_branch_failure",
            source=context.step_type,
            image=frame.working_image,
        )

    monkeypatch.setattr(gamma_method, "run_node_result", fail_branch)
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="failed"),
            build_graph_node("merge_image", node_id="merge"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "failed", "image"),
            new_graph_edge("failed", "image", "merge", "images", edge_id="input-a"),
            new_graph_edge("source", "image", "merge", "images", edge_id="input-b"),
            new_graph_edge("merge", "image", "result", "image"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)

    issues = {issue["code"]: issue for issue in frame.issue_data()}
    assert {
        "synthetic_branch_failure",
        "method_flow_merge_input_error",
    }.issubset(issues)
    assert issues["method_flow_merge_input_error"]["details"][
        "error_input_ports"
    ] == ["images"]
    trace_by_id = {entry["id"]: entry for entry in trace}
    assert trace_by_id["merge"]["runtime_state"] == "error"
    assert trace_by_id["merge"]["debug"]["error_input_ports"] == ["images"]
    assert trace_by_id["merge"]["debug"]["error_edge_ids"] == ["input-a"]
    assert not any(
        payload["available"]
        for payload in trace_by_id["merge"]["output_payloads"]
    )


def test_merge_payload_failure_is_coded_without_partial_result(
    monkeypatch,
) -> None:
    from screen_selector.cv.pipeline.method_graph_ui import (
        lazy_runtime as lazy_runtime_module,
    )

    def reject_rasters(_values, *, kind):
        raise ValueError("shape_mismatch")

    monkeypatch.setattr(lazy_runtime_module, "merge_rasters", reject_rasters)
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("merge_image", node_id="merge"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gamma", "image"),
            new_graph_edge("gamma", "image", "merge", "images", edge_id="input-a"),
            new_graph_edge("source", "image", "merge", "images", edge_id="input-b"),
            new_graph_edge("merge", "image", "result", "image"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)

    issue = next(
        item
        for item in frame.issue_data()
        if item["code"] == "method_flow_merge_payload_incompatible"
    )
    assert issue["details"] == {
        "node_id": "merge",
        "payload_kind": "image",
        "reason": "shape_mismatch",
    }
    merge_trace = next(entry for entry in trace if entry["id"] == "merge")
    assert merge_trace["runtime_state"] == "error"
    assert merge_trace["debug"]["merge_failure"] == "shape_mismatch"
    assert not any(
        payload["available"] for payload in merge_trace["output_payloads"]
    )


def test_result_sink_rejects_payloads_from_different_spatial_generation() -> None:
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_resize",
                node_id="resize",
                params={"mode": "scale", "scale": 0.5},
            ),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "resize", "image"),
            new_graph_edge("source", "image", "edges", "image"),
            new_graph_edge("resize", "image", "result", "image"),
            new_graph_edge("edges", "mask", "result", "mask"),
        ],
    )

    frame, trace = run_method_flow_on_frame_traced(_frame(), graph)

    issues = {issue["code"]: issue for issue in frame.issue_data()}
    assert "method_flow_incoherent_sink_input" in issues
    assert (
        issues["method_flow_incoherent_sink_input"]["details"]["kind"]
        == "spatial_state"
    )
    trace_by_id = {entry["id"]: entry for entry in trace}
    assert trace_by_id["result"]["runtime_state"] == "error"
    assert trace_by_id["result"]["debug"]["coherence_mismatch"][
        "spatial_generation_by_port"
    ] == {"image": 1, "mask": 0}


def test_merge_rejects_branches_with_different_source_identity(monkeypatch) -> None:
    from screen_selector.cv.methods.core import registry as method_registry

    gamma_method = method_registry.get_method_by_step_type("preprocess_gamma")
    assert gamma_method is not None
    original_run = gamma_method.run_node_result

    def run_with_changed_source(frame, params, *, context):
        result = original_run(frame, params, context=context)
        if context.step_id == "changed-source":
            result.data[FRAME_SOURCE_IDENTITY_DATA_KEY] = {
                "canonical_source_ref": "source-b",
                "source_revision": 1,
            }
        return result

    monkeypatch.setattr(gamma_method, "run_node_result", run_with_changed_source)
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="original-source"),
            build_graph_node("preprocess_gamma", node_id="changed-source"),
            build_graph_node("merge_image", node_id="merge"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "original-source", "image"),
            new_graph_edge("source", "image", "changed-source", "image"),
            new_graph_edge("original-source", "image", "merge", "images", edge_id="original"),
            new_graph_edge("changed-source", "image", "merge", "images", edge_id="changed"),
            new_graph_edge("merge", "image", "result", "image"),
        ],
    )
    input_frame = _frame()
    input_frame.data[FRAME_SOURCE_IDENTITY_DATA_KEY] = {
        "canonical_source_ref": "source-a",
        "source_revision": 1,
    }

    frame, _trace = run_method_flow_on_frame_traced(input_frame, graph)

    issues = {issue["code"]: issue for issue in frame.issue_data()}
    assert "method_flow_incoherent_merge_input" in issues
    details = issues["method_flow_incoherent_merge_input"]["details"]
    assert details["kind"] == "source_identity"
    assert details["source_identity_by_port"]["original"][
        "canonical_source_ref"
    ] == "source-a"
    assert details["source_identity_by_port"]["changed"][
        "canonical_source_ref"
    ] == "source-b"


def test_result_sink_rejects_payloads_with_different_source_identity(
    monkeypatch,
) -> None:
    from screen_selector.cv.methods.core import registry as method_registry

    gamma_method = method_registry.get_method_by_step_type("preprocess_gamma")
    assert gamma_method is not None
    original_run = gamma_method.run_node_result

    def run_with_changed_source(frame, params, *, context):
        result = original_run(frame, params, context=context)
        result.data[FRAME_SOURCE_IDENTITY_DATA_KEY] = {
            "canonical_source_ref": "source-b",
            "source_revision": 1,
        }
        return result

    monkeypatch.setattr(gamma_method, "run_node_result", run_with_changed_source)
    graph = _bound_graph(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_gamma", node_id="changed-source"),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "changed-source", "image"),
            new_graph_edge("source", "image", "edges", "image"),
            new_graph_edge("changed-source", "image", "result", "image"),
            new_graph_edge("edges", "mask", "result", "mask"),
        ],
    )
    input_frame = _frame()
    input_frame.data[FRAME_SOURCE_IDENTITY_DATA_KEY] = {
        "canonical_source_ref": "source-a",
        "source_revision": 1,
    }

    frame, _trace = run_method_flow_on_frame_traced(input_frame, graph)

    issues = {issue["code"]: issue for issue in frame.issue_data()}
    assert "method_flow_incoherent_sink_input" in issues
    details = issues["method_flow_incoherent_sink_input"]["details"]
    assert details["kind"] == "source_identity"
    assert details["source_identity_by_port"]["image"][
        "canonical_source_ref"
    ] == "source-b"
    assert details["source_identity_by_port"]["mask"][
        "canonical_source_ref"
    ] == "source-a"
