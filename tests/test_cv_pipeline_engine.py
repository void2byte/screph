import cv2
import numpy as np
from PySide6.QtGui import QImage

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.base import BaseCVMethod
from screen_selector.cv.methods.core.types import (
    CVDataKind,
    CVFrame,
    CVInputPort,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from screen_selector.cv.methods.core.output_modes import OUTPUT_SELECTION_METADATA_KEY
from screen_selector.cv.methods.core import registry as method_registry
from screen_selector.cv.pipeline.engine import (
    _finalize_pipeline_frame,
    run_pipeline_on_frame,
)
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec


def _build_test_image() -> np.ndarray:
    image = np.zeros((96, 96, 3), dtype=np.uint8)
    image[20:76, 24:72] = 255
    return image


def _build_template_patch() -> np.ndarray:
    patch = np.zeros((18, 22, 3), dtype=np.uint8)
    cv2.rectangle(patch, (2, 3), (19, 15), (230, 230, 230), -1)
    cv2.rectangle(patch, (2, 3), (19, 15), (255, 255, 255), 1)
    cv2.line(patch, (5, 6), (16, 12), (0, 0, 0), 2)
    cv2.circle(patch, (15, 6), 2, (40, 40, 40), -1)
    return patch


def test_finalize_pipeline_frame_does_not_synthesize_contours_from_mask():
    frame = CVFrame.from_roi_image(np.zeros((10, 10, 3), dtype=np.uint8))
    frame.mask = np.full((10, 10), 255, dtype=np.uint8)
    frame.contours = None

    finalized = _finalize_pipeline_frame(frame, {}, [])

    assert finalized.mask is not None
    assert finalized.contours is None
    assert "contours_count" not in finalized.metrics


def test_pipeline_contours_step_returns_explicit_contours_without_engine_fallback():
    image = _build_test_image()
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="contours",
                type="contours_detect",
                params={
                    "threshold1": 20,
                    "threshold2": 60,
                    "blur": 3,
                    "contour_area_min": 20.0,
                },
            )
        ]
    )

    frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), spec)

    assert frame.mask is None
    assert frame.contours is not None
    assert len(frame.contours) > 0
    assert frame.metrics["contours_count"] == len(frame.contours)


def test_contour_extraction_preserves_upstream_visual_output_selection():
    image = _build_test_image()
    spec = PipelineSpec(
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
            ),
            StepSpec(
                id="contours",
                type="extract_contours",
                params={
                    "area_min": 1,
                    "area_max": 999999,
                    "circularity_min": 0.0,
                    "output_mode": ["binary"],
                },
            ),
        ]
    )

    frame, trace = run_pipeline_on_frame_traced(CVFrame.from_roi_image(image), spec)

    assert frame.mask is not None
    assert set(np.unique(frame.mask)) <= {0, 255}
    assert frame.data[OUTPUT_SELECTION_METADATA_KEY] == {
        "selected_output_modes": ["binary"],
        "source": "linear_pipeline_step",
        "step_id": "edges",
        "step_type": "canny",
    }
    assert trace[-1]["output_modes"] == []


def test_pipeline_template_match_reads_explicit_template_path(tmp_path):
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    patch = _build_template_patch()
    image[18:36, 20:42] = patch
    image[42:60, 70:92] = patch
    frame = CVFrame.from_roi_image(image)
    template_path = tmp_path / "template.png"
    assert cv2.imwrite(str(template_path), patch)
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="template",
                type="template_match",
                params={"template_path": str(template_path), "threshold": 0.98, "top_k": 5},
            )
        ]
    )

    result = run_pipeline_on_frame(frame, spec)

    assert result.detections is not None
    assert len(result.detections) >= 2
    assert result.mask is not None
    assert result.metrics["template_match.detections_count"] >= 2


def test_pipeline_point_region_grow_uses_frame_point_prompt():
    image = np.zeros((60, 80, 3), dtype=np.uint8)
    cv2.rectangle(image, (20, 15), (55, 40), (40, 170, 220), -1)
    frame = CVFrame.from_roi_image(image)
    frame.set_point_prompt(30, 25)
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="point",
                type="point_region_grow",
                params={"tolerance": 8.0, "min_area": 20},
            )
        ]
    )

    result = run_pipeline_on_frame(frame, spec)

    assert result.mask is not None
    assert np.count_nonzero(result.mask) > 100
    assert result.elements is not None
    assert result.elements[0]["role"] == "point_region"
    assert result.metrics["point_region_grow.elements_count"] == 1


def test_pipeline_before_after_diff_reads_explicit_reference_path(tmp_path):
    before = np.zeros((70, 100, 3), dtype=np.uint8)
    after = before.copy()
    cv2.rectangle(before, (15, 20), (35, 42), (255, 255, 255), -1)
    cv2.rectangle(after, (15, 20), (35, 42), (255, 255, 255), -1)
    cv2.rectangle(after, (60, 22), (82, 46), (0, 220, 255), -1)
    frame = CVFrame.from_roi_image(after)
    reference_path = tmp_path / "before.png"
    assert cv2.imwrite(str(reference_path), before)
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="diff",
                type="before_after_diff",
                params={"reference_path": str(reference_path), "color_space": "gray", "threshold": 10.0, "min_area": 10},
            )
        ]
    )

    result = run_pipeline_on_frame(frame, spec)

    assert result.detections is not None
    assert len(result.detections) == 1
    assert result.detections[0]["role"] == "changed_region"
    assert result.metrics["before_after_diff.detections_count"] == 1


def test_pipeline_unknown_step_marks_user_config_error():
    image = _build_test_image()
    spec = PipelineSpec(
        steps=[
            StepSpec(id="missing", type="missing_step_type", params={}),
        ]
    )

    frame, trace = run_pipeline_on_frame_traced(CVFrame.from_roi_image(image), spec)

    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.metrics["cv_status"] == CVResultStatus.USER_CONFIG_ERROR.value
    assert frame.issue_data()[0]["code"] == "unknown_step"
    assert frame.metrics["pipeline_steps"] == []
    assert frame.metrics["pipeline_stop_reason"] == "unknown_step"
    assert trace == []

    disabled, disabled_trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(image),
        PipelineSpec(
            steps=[StepSpec(id="disabled", type="missing_step_type", params={}, enabled=False)]
        ),
    )
    assert disabled.normalized_status() == CVResultStatus.OK
    assert disabled_trace == []


def test_pipeline_unknown_step_preflight_blocks_valid_prefix(monkeypatch):
    downstream_calls = []

    class _DownstreamStep(BaseCVMethod):
        name = "_DownstreamUnknownSuffixStep"
        display_name = "Downstream Unknown Suffix Step"
        step_type = "_test_downstream_unknown_suffix_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            downstream_calls.append(True)
            return CVResult(image=roi_img)
    downstream = _DownstreamStep()
    active_registry = method_registry.active_method_registry()
    for mapping, key in (
        (active_registry._by_name[AppMode.GENERAL], downstream.name),
        (active_registry._by_step_type[AppMode.GENERAL], downstream.step_type),
    ):
        monkeypatch.setitem(mapping, key, downstream)

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(
                    id="downstream",
                    type=downstream.step_type,
                    params={},
                ),
                StepSpec(id="missing", type="missing_step_type", params={}),
            ]
        ),
    )

    assert downstream_calls == []
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert trace == []
    assert frame.metrics["pipeline_stop_reason"] == "unknown_step"
    assert frame.issue_data()[0]["code"] == "unknown_step"


def test_pipeline_no_input_image_stops_dependent_suffix(monkeypatch):
    downstream_calls = []

    class _DownstreamStep(BaseCVMethod):
        name = "_DownstreamNoInputSuffixStep"
        display_name = "Downstream No Input Suffix Step"
        step_type = "_test_downstream_no_input_suffix_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            downstream_calls.append(True)
            return CVResult(image=roi_img)

    downstream = _DownstreamStep()
    active_registry = method_registry.active_method_registry()
    for mapping, key in (
        (active_registry._by_name[AppMode.GENERAL], downstream.name),
        (active_registry._by_step_type[AppMode.GENERAL], downstream.step_type),
    ):
        monkeypatch.setitem(mapping, key, downstream)

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame(),
        PipelineSpec(
            steps=[
                StepSpec(id="source", type="canny", params={}),
                StepSpec(
                    id="downstream",
                    type=downstream.step_type,
                    params={},
                ),
            ]
        ),
    )

    assert downstream_calls == []
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert trace == []
    assert frame.metrics["pipeline_stop_reason"] == "no_input_image"


def test_pipeline_incompatible_required_input_preflight_blocks_valid_prefix(monkeypatch):
    prefix_calls = []
    incompatible_calls = []

    class _PrefixStep(BaseCVMethod):
        name = "_IncompatiblePrefixStep"
        display_name = "Incompatible Prefix Step"
        step_type = "_test_incompatible_prefix_step"
        input_ports = (CVInputPort("image", CVDataKind.IMAGE, "Image"),)
        output_ports = (CVOutputPort("image", CVDataKind.IMAGE, "Image"),)

        def run(self, panel, roi_img, params, *, force_save=False):
            prefix_calls.append(True)
            return CVResult(image=roi_img)

    class _MaskInputStep(BaseCVMethod):
        name = "_RequiredMaskInputStep"
        display_name = "Required Mask Input Step"
        step_type = "_test_required_mask_input_step"
        input_ports = (CVInputPort("mask", CVDataKind.MASK, "Mask"),)
        output_ports = (CVOutputPort("text", CVDataKind.TEXT, "Text"),)

        def run(self, panel, roi_img, params, *, force_save=False):
            incompatible_calls.append(True)
            return CVResult(text="unexpected")

    active_registry = method_registry.active_method_registry()
    for method in (_PrefixStep(), _MaskInputStep()):
        for mapping, key in (
            (active_registry._by_name[AppMode.GENERAL], method.name),
            (active_registry._by_step_type[AppMode.GENERAL], method.step_type),
        ):
            monkeypatch.setitem(mapping, key, method)

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(id="prefix", type="_test_incompatible_prefix_step", params={}),
                StepSpec(id="missing-mask", type="_test_required_mask_input_step", params={}),
            ]
        ),
    )

    assert prefix_calls == []
    assert incompatible_calls == []
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert trace == []
    assert frame.metrics["pipeline_stop_reason"] == "incompatible_step"
    assert frame.issue_data()[0]["code"] == "incompatible_step"
    assert frame.issue_data()[0]["details"]["step_ids"] == ["missing-mask"]
    assert "Missing inputs: mask" in frame.issue_data()[0]["details"]["issues"]["missing-mask"]

    disabled, disabled_trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(
                    id="disabled-missing-mask",
                    type="_test_required_mask_input_step",
                    params={},
                    enabled=False,
                )
            ]
        ),
    )
    assert disabled.normalized_status() == CVResultStatus.OK
    assert disabled_trace == []


def test_pipeline_step_exception_marks_runtime_error(monkeypatch):
    class _BoomStep(BaseCVMethod):
        name = "_BoomStep"
        display_name = "Boom Step"
        step_type = "_test_boom_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            raise RuntimeError("boom")

    boom_step = _BoomStep()
    active_registry = method_registry.active_method_registry()
    monkeypatch.setitem(
        active_registry._by_name[AppMode.GENERAL], boom_step.name, boom_step
    )
    monkeypatch.setitem(
        active_registry._by_step_type[AppMode.GENERAL],
        "_test_boom_step",
        boom_step,
    )
    image = _build_test_image()
    spec = PipelineSpec(
        steps=[
            StepSpec(id="boom", type="_test_boom_step", params={}),
        ]
    )

    frame, trace = run_pipeline_on_frame_traced(CVFrame.from_roi_image(image), spec)

    assert frame.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert frame.metrics["cv_status"] == CVResultStatus.RUNTIME_ERROR.value
    assert frame.issue_data()[0]["code"] == "step_runtime_error"
    assert (
        frame.metrics["pipeline_steps"][0]["status"]
        == CVResultStatus.RUNTIME_ERROR.value
    )
    assert trace[0]["status"] == CVResultStatus.RUNTIME_ERROR.value


def test_pipeline_step_exception_stops_dependent_suffix(monkeypatch):
    downstream_calls = []

    class _BoomStep(BaseCVMethod):
        name = "_BoomSuffixStep"
        display_name = "Boom Suffix Step"
        step_type = "_test_boom_suffix_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            raise RuntimeError("boom suffix")

    class _DownstreamStep(BaseCVMethod):
        name = "_DownstreamSuffixStep"
        display_name = "Downstream Suffix Step"
        step_type = "_test_downstream_suffix_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            downstream_calls.append(True)
            return CVResult(image=roi_img)

    active_registry = method_registry.active_method_registry()
    for method in (_BoomStep(), _DownstreamStep()):
        monkeypatch.setitem(
            active_registry._by_name[AppMode.GENERAL], method.name, method
        )
        monkeypatch.setitem(
            active_registry._by_step_type[AppMode.GENERAL],
            method.step_type,
            method,
        )

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(id="boom", type="_test_boom_suffix_step", params={}),
                StepSpec(
                    id="downstream",
                    type="_test_downstream_suffix_step",
                    params={},
                ),
            ]
        ),
    )

    assert downstream_calls == []
    assert frame.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert len(trace) == 1
    assert trace[0]["stop_pipeline"] is True
    assert trace[0]["stop_reason"] == "step_runtime_error"
    assert frame.metrics["pipeline_steps"][0]["stop_reason"] == "step_runtime_error"


def test_pipeline_problem_result_stops_dependent_suffix(monkeypatch):
    downstream_calls = []

    class _FailedResultStep(BaseCVMethod):
        name = "_FailedResultSuffixStep"
        display_name = "Failed Result Suffix Step"
        step_type = "_test_failed_result_suffix_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult.failure("failed producer", code="producer_failed")

    class _DownstreamStep(BaseCVMethod):
        name = "_DownstreamProblemSuffixStep"
        display_name = "Downstream Problem Suffix Step"
        step_type = "_test_downstream_problem_suffix_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            downstream_calls.append(True)
            return CVResult(image=roi_img)

    active_registry = method_registry.active_method_registry()
    for method in (_FailedResultStep(), _DownstreamStep()):
        monkeypatch.setitem(
            active_registry._by_name[AppMode.GENERAL], method.name, method
        )
        monkeypatch.setitem(
            active_registry._by_step_type[AppMode.GENERAL],
            method.step_type,
            method,
        )

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(
                    id="failed",
                    type="_test_failed_result_suffix_step",
                    params={},
                ),
                StepSpec(
                    id="downstream",
                    type="_test_downstream_problem_suffix_step",
                    params={},
                ),
            ]
        ),
    )

    assert downstream_calls == []
    assert frame.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert len(trace) == 1
    assert trace[0]["stop_reason"] == "step_failed"


def test_pipeline_empty_step_preserves_ok_empty_status(monkeypatch):
    class _EmptyStep(BaseCVMethod):
        name = "_EmptyStep"
        display_name = "Empty Step"
        step_type = "_test_empty_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult.empty(metrics={"empty_reason": "no_match"})

    empty_step = _EmptyStep()
    active_registry = method_registry.active_method_registry()
    monkeypatch.setitem(
        active_registry._by_name[AppMode.GENERAL], empty_step.name, empty_step
    )
    monkeypatch.setitem(
        active_registry._by_step_type[AppMode.GENERAL],
        empty_step.step_type,
        empty_step,
    )

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[StepSpec(id="empty", type=empty_step.step_type, params={})]
        ),
    )

    assert frame.normalized_status() == CVResultStatus.OK_EMPTY
    assert frame.metrics["cv_status"] == CVResultStatus.OK_EMPTY.value
    assert frame.metrics["_test_empty_step.empty_reason"] == "no_match"
    assert trace[0]["status"] == CVResultStatus.OK_EMPTY.value


def test_pipeline_final_empty_does_not_reuse_prior_preview(monkeypatch):
    class _EmptyStep(BaseCVMethod):
        name = "_EmptyNoPreviewStep"
        display_name = "Empty No Preview Step"
        step_type = "_test_empty_no_preview_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult.empty()

    empty_step = _EmptyStep()
    active_registry = method_registry.active_method_registry()
    for mapping, key in (
        (active_registry._by_name[AppMode.GENERAL], empty_step.name),
        (active_registry._by_step_type[AppMode.GENERAL], empty_step.step_type),
    ):
        monkeypatch.setitem(mapping, key, empty_step)
    frame, _trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(id="prior", type="canny", params={}),
                StepSpec(id="empty", type=empty_step.step_type, params={}),
            ]
        ),
    )
    assert frame.normalized_status() == CVResultStatus.OK_EMPTY
    assert frame.preview_qimg is None


def test_pipeline_final_empty_preserves_explicit_preview(monkeypatch):
    explicit_preview = QImage(4, 4, QImage.Format.Format_RGB888)

    class _EmptyStep(BaseCVMethod):
        name = "_EmptyExplicitPreviewStep"
        display_name = "Empty Explicit Preview Step"
        step_type = "_test_empty_explicit_preview_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult.empty(preview_qimg=explicit_preview)

    empty_step = _EmptyStep()
    active_registry = method_registry.active_method_registry()
    for mapping, key in (
        (active_registry._by_name[AppMode.GENERAL], empty_step.name),
        (active_registry._by_step_type[AppMode.GENERAL], empty_step.step_type),
    ):
        monkeypatch.setitem(mapping, key, empty_step)
    frame, _trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[StepSpec(id="empty", type=empty_step.step_type, params={})]
        ),
    )
    assert frame.normalized_status() == CVResultStatus.OK_EMPTY
    assert frame.preview_qimg is explicit_preview


def test_pipeline_implicitly_applies_mask_before_next_image_step():
    image = _build_test_image()
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="edges",
                type="canny",
                params={"threshold1": 20, "threshold2": 60, "blur": 3},
            ),
            StepSpec(
                id="gray",
                type="preprocess_grayscale",
                params={"keep_channels": True},
            ),
        ]
    )

    frame, trace = run_pipeline_on_frame_traced(CVFrame.from_roi_image(image), spec)

    assert frame.image is not None
    assert [entry["img_in_kind"] for entry in trace] == ["active", "masked"]
    assert frame.metrics["pipeline_steps"][1]["img_in_kind"] == "masked"


def test_empty_mask_is_applied_consistently_in_linear_and_graph_runtime():
    from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
    from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import run_method_flow_on_frame_traced

    source = CVFrame.from_roi_image(np.full((12, 12, 3), 100, dtype=np.uint8))
    spec = PipelineSpec(steps=[
        StepSpec(id="edges", type="canny", params={}),
        StepSpec(id="gray", type="preprocess_grayscale", params={"keep_channels": True}),
    ])

    linear, trace = run_pipeline_on_frame_traced(source, spec)
    graph, _ = run_method_flow_on_frame_traced(source, pipeline_spec_to_graph_spec(spec))

    assert trace[1]["img_in_kind"] == "masked"
    assert np.count_nonzero(linear.image) == 0
    np.testing.assert_array_equal(linear.image, graph.image)


def test_pipeline_incompatible_mask_stops_linear_consumer(monkeypatch):
    downstream_calls = []

    class _MaskProducer(BaseCVMethod):
        name = "_MaskProducer"
        display_name = "Mask Producer"
        step_type = "_test_mask_producer"

        def run(self, panel, roi_img, params, *, force_save=False):
            return CVResult(mask=np.ones((8, 8), dtype=np.uint8) * 255)

    class _DownstreamStep(BaseCVMethod):
        name = "_MaskDownstream"
        display_name = "Mask Downstream"
        step_type = "_test_mask_downstream"

        def run(self, panel, roi_img, params, *, force_save=False):
            downstream_calls.append(True)
            return CVResult(image=roi_img)

    active_registry = method_registry.active_method_registry()
    for method in (_MaskProducer(), _DownstreamStep()):
        for mapping, key in (
            (active_registry._by_name[AppMode.GENERAL], method.name),
            (active_registry._by_step_type[AppMode.GENERAL], method.step_type),
        ):
            monkeypatch.setitem(mapping, key, method)

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(id="producer", type="_test_mask_producer", params={}),
                StepSpec(id="downstream", type="_test_mask_downstream", params={}),
            ]
        ),
    )

    assert downstream_calls == []
    assert len(trace) == 1
    assert frame.normalized_status() == CVResultStatus.RUNTIME_ERROR
    assert frame.metrics["pipeline_stop_reason"] == "mask_apply_failed"
    assert frame.issue_data()[-1]["code"] == "mask_apply_failed"


def test_pipeline_terminal_step_stops_following_enabled_step(monkeypatch):
    method_calls = []

    class _TerminalStep(BaseCVMethod):
        name = "_TerminalStep"
        display_name = "Terminal Step"
        step_type = "_test_terminal_step"
        terminal_in_pipeline = True

        def run(self, panel, roi_img, params, *, force_save=False):
            method_calls.append("terminal")
            return CVResult(text="terminal")

    class _DownstreamStep(BaseCVMethod):
        name = "_DownstreamStep"
        display_name = "Downstream Step"
        step_type = "_test_downstream_step"

        def run(self, panel, roi_img, params, *, force_save=False):
            method_calls.append("downstream")
            return CVResult(image=roi_img)

    terminal_step = _TerminalStep()
    downstream_step = _DownstreamStep()
    active_registry = method_registry.active_method_registry()
    for method in (terminal_step, downstream_step):
        monkeypatch.setitem(
            active_registry._by_name[AppMode.GENERAL], method.name, method
        )
        monkeypatch.setitem(
            active_registry._by_step_type[AppMode.GENERAL],
            method.step_type,
            method,
        )

    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(
                    id="terminal",
                    type=terminal_step.step_type,
                    params={},
                ),
                StepSpec(
                    id="downstream",
                    type=downstream_step.step_type,
                    params={},
                ),
            ]
        ),
    )

    assert method_calls == []
    assert frame.text is None
    assert trace == []
    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.metrics["pipeline_steps"] == []
    assert frame.metrics["pipeline_stop_reason"] == "terminal_sequence_invalid"
    assert frame.issue_data()[0]["code"] == "terminal_sequence_invalid"

    method_calls.clear()
    valid_frame, valid_trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(_build_test_image()),
        PipelineSpec(
            steps=[
                StepSpec(id="terminal", type=terminal_step.step_type, params={}),
                StepSpec(id="disabled", type=downstream_step.step_type, params={}, enabled=False),
            ]
        ),
    )
    assert method_calls == ["terminal"]
    assert valid_frame.text == "terminal"
    assert len(valid_trace) == 1


def test_mask_only_utility_steps_clear_stale_contours_until_extract_contours_is_requested():
    image = _build_test_image()
    no_extract_spec = PipelineSpec(
        steps=[
            StepSpec(
                id="edges",
                type="canny",
                params={"threshold1": 20, "threshold2": 60, "blur": 3},
            ),
            StepSpec(id="morph", type="morph", params={"open_k": 1}),
        ]
    )

    frame_without_extract = run_pipeline_on_frame(
        CVFrame.from_roi_image(image), no_extract_spec
    )
    assert frame_without_extract.mask is not None
    assert frame_without_extract.contours is None
    assert frame_without_extract.metrics.get("contours_count", 0) == 0

    with_extract_spec = PipelineSpec(
        steps=[
            StepSpec(
                id="edges",
                type="canny",
                params={"threshold1": 20, "threshold2": 60, "blur": 3},
            ),
            StepSpec(id="morph", type="morph", params={"open_k": 1}),
            StepSpec(
                id="extract",
                type="extract_contours",
                params={"area_min": 1, "area_max": 999999, "circularity_min": 0.0},
            ),
        ]
    )

    frame_with_extract = run_pipeline_on_frame(
        CVFrame.from_roi_image(image), with_extract_spec
    )
    assert frame_with_extract.mask is not None
    assert frame_with_extract.contours is not None
    assert len(frame_with_extract.contours) > 0
    assert frame_with_extract.metrics["contours_count"] == len(
        frame_with_extract.contours
    )


def test_grayscale_canny_metrics_can_be_persisted_with_compiled_result_binding(tmp_path):
    from project_core.storage import ArtifactStore

    image = _build_test_image()
    spec = PipelineSpec(steps=[
        StepSpec(id="gray", type="preprocess_grayscale", params={"keep_channels": True}),
        StepSpec(id="edges", type="canny", params={"threshold1": 20, "threshold2": 60, "blur": 3}),
    ])
    frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), spec)
    store = ArtifactStore(tmp_path / "artifacts")

    store.write_json("metrics.json", frame.metrics, producer="test")
    restored = store.load_json("metrics.json")

    assert restored["compiled_result_binding"] == frame.metrics["compiled_result_binding"]
    assert restored["compiled_result_outcome"] == frame.metrics["compiled_result_outcome"]
    assert np.count_nonzero(frame.mask) > 0


def test_preprocess_image_steps_chain_active_working_image():
    image = np.full((16, 16, 3), 100, dtype=np.uint8)
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="darken",
                type="preprocess_brightness_contrast",
                params={"alpha": 1.0, "beta": -80},
            ),
            StepSpec(
                id="brighten",
                type="preprocess_brightness_contrast",
                params={"alpha": 1.0, "beta": 10},
            ),
        ]
    )

    frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), spec)

    assert frame.image is not None
    assert int(frame.image[0, 0, 0]) == 30
    assert frame.base_image is image
    assert frame.metrics["pipeline_steps"][0]["img_in_kind"] == "active"


def test_image_replacement_clears_stale_derived_payloads():
    image = _build_test_image()
    spec = PipelineSpec(
        steps=[
            StepSpec(
                id="edges",
                type="canny",
                params={"threshold1": 20, "threshold2": 60, "blur": 3},
            ),
            StepSpec(
                id="gray",
                type="preprocess_grayscale",
                params={"keep_channels": True},
            ),
        ]
    )

    frame = run_pipeline_on_frame(CVFrame.from_roi_image(image), spec)

    assert frame.image is not None
    assert frame.mask is None
    assert frame.contours is None
    assert frame.data[OUTPUT_SELECTION_METADATA_KEY] == {
        "selected_output_modes": ["cutout"],
        "source": "linear_pipeline_step",
        "step_id": "gray",
        "step_type": "preprocess_grayscale",
    }
