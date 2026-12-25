import numpy as np
import pytest
from PySide6.QtGui import QImage

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced
from screen_selector.cv.pipeline.trace_preview_budget import PreviewEntries, PreviewTrace, TracePreviewBudget


def test_one_budget_bounds_trace_and_edges_and_labels_omissions():
    budget = TracePreviewBudget(512 * 320 * 4)
    trace = PreviewTrace(budget)
    edges = PreviewEntries(budget)
    image = QImage(2048, 1280, QImage.Format.Format_ARGB32)
    image.fill(0xff008800)
    trace.append({"qimg": image})
    edges["shared"] = {"preview_qimg": image}
    other = image.copy()
    other.fill(0xff002288)
    edges["second"] = {"preview_qimg": other}
    assert budget.used_bytes == budget.limit_bytes
    assert trace[0]["qimg"].width() == 512
    assert edges["shared"]["preview_qimg"] is not None
    assert edges["second"]["preview_qimg"] is None
    assert edges["second"]["debug"]["preview_projection"]["kind"] == "omitted_budget"
    assert image.width() == 2048


@pytest.mark.parametrize("graph_mode", [False, True])
def test_history_is_small_but_final_payload_and_preview_remain_full_size(graph_mode):
    spec = PipelineSpec(steps=[StepSpec(id="gray", type="preprocess_grayscale", params={})])
    frame = CVFrame.from_roi_image(np.zeros((720, 1280, 3), np.uint8))
    result, trace = (
        run_method_flow_on_frame_traced(frame, pipeline_spec_to_graph_spec(spec))
        if graph_mode else run_pipeline_on_frame_traced(frame, spec)
    )
    assert result.image.shape[:2] == (720, 1280)
    assert (result.preview_qimg.width(), result.preview_qimg.height()) == (1280, 720)
    assert trace
    for entry in trace:
        image = entry.get("qimg")
        if image is not None:
            assert image.width() <= 512 and image.height() <= 320
            assert entry["debug"]["preview_projection"]["source_size"] == [1280, 720]
