import numpy as np
import pytest

from screen_selector.cv.methods.core import registry as method_registry
from screen_selector.cv.methods.core.types import CVFrame, CVResult, CVResultStatus
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import (
    run_method_flow_on_frame_traced,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
)


@pytest.mark.parametrize("text", ["", "recognized text"])
def test_text_result_preserves_empty_payload_without_source_preview(monkeypatch, text):
    method = method_registry.get_method_by_step_type("text_ocr")
    monkeypatch.setattr(
        method,
        "run_node_result",
        lambda *_args, **_kwargs: CVResult(
            text=text,
            status=CVResultStatus.OK if text else CVResultStatus.OK_EMPTY,
        ),
    )
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("text_ocr", node_id="ocr"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "ocr", "image"),
            new_graph_edge("ocr", "text", "result", "text"),
        ],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )

    frame, _trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8)), graph
    )

    assert frame.text == text
    assert frame.normalized_status() == (
        CVResultStatus.OK if text else CVResultStatus.OK_EMPTY
    )
    assert frame.metrics["compiled_result_outcome"]["state"] == (
        "present" if text else "empty"
    )
    assert frame.preview_qimg is None
    assert not frame.issue_data()


def test_method_rejects_mask_in_another_spatial_frame_before_execution(monkeypatch):
    consumer = method_registry.get_method_by_step_type("apply_mask_to_image")
    calls = []
    original_run = consumer.run_node_result

    def record_run(*args, **kwargs):
        calls.append(True)
        return original_run(*args, **kwargs)

    monkeypatch.setattr(consumer, "run_node_result", record_run)
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_resize", node_id="resize",
                params={"mode": "scale", "scale": 0.5},
            ),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("apply_mask_to_image", node_id="masked"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "resize", "image"),
            new_graph_edge("source", "image", "edges", "image"),
            new_graph_edge("resize", "image", "masked", "image"),
            new_graph_edge("edges", "mask", "masked", "mask"),
            new_graph_edge("masked", "image", "result", "image"),
        ],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )

    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8)), graph
    )

    assert calls == []
    issue = next(
        issue for issue in frame.issue_data()
        if issue["code"] == "method_flow_incoherent_method_input"
    )
    assert issue["details"]["kind"] == "spatial_state"
    assert issue["details"]["current_shape_by_port"] == {
        "image": [6, 6], "mask": [12, 12],
    }
    entry = next(entry for entry in trace if entry["id"] == "masked")
    assert entry["runtime_state"] == "error"
    assert not any(payload["available"] for payload in entry["output_payloads"])


def test_mask_and_grayscale_image_share_spatial_coordinates():
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("preprocess_grayscale", node_id="gray", params={"keep_channels": False}),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("apply_mask_to_image", node_id="masked"),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge("source", "image", "gray", "image"),
            new_graph_edge("source", "image", "edges", "image"),
            new_graph_edge("gray", "image", "masked", "image"),
            new_graph_edge("edges", "mask", "masked", "mask"),
            new_graph_edge("masked", "image", "result", "image"),
        ],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )
    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8)), graph
    )

    assert not frame.issue_data()
    assert frame.image.shape == (12, 12)
    assert next(entry for entry in trace if entry["id"] == "masked")["runtime_state"] == "executed"


def test_explicit_preview_survives_result_mask_remap():
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_resize", node_id="resize",
                params={"mode": "scale", "scale": 0.5},
            ),
            build_graph_node("canny", node_id="edges"),
            build_graph_node("preprocess_gamma", node_id="preview-method"),
            build_graph_node("result_output", node_id="result"),
            build_graph_node("preview_output", node_id="preview"),
        ],
        edges=[
            new_graph_edge("source", "image", "resize", "image"),
            new_graph_edge("resize", "image", "edges", "image"),
            new_graph_edge("edges", "mask", "result", "mask"),
            new_graph_edge("source", "image", "preview-method", "image"),
            new_graph_edge("preview-method", "image", "preview", "image"),
        ],
        output_binding=GraphOutputBinding(
            result_node_id="result", preview_node_id="preview",
        ),
    )
    frame, trace = run_method_flow_on_frame_traced(
        CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8)), graph
    )

    selected_preview = next(entry["qimg"] for entry in trace if entry["id"] == "preview")
    assert frame.mask.shape == (12, 12)
    assert frame.metrics["spatial_payloads_remapped_to_base"]
    assert frame.preview_qimg == selected_preview
    assert frame.preview_qimg.pixelColor(0, 0).red() > 0
