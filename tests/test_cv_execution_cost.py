from dataclasses import replace
from types import SimpleNamespace
import json

import pytest

from screen_selector.cv.execution_cost import (
    CostObservations,
    CostStep,
    estimate_cost,
    request_cost_inputs,
)


def test_roi_size_steps_and_parameters_change_automatic_admission():
    step = CostStep("canny", {})
    assert estimate_cost((step,), 160, 100).automatic
    assert not estimate_cost((step,), 3000, 2000).automatic
    assert not estimate_cost((step,) * 20, 700, 400).automatic
    small_kernel = CostStep("preprocess_gaussian_blur", {"kernel": 3})
    large_kernel = CostStep("preprocess_gaussian_blur", {"kernel": 51})
    assert estimate_cost((small_kernel,), 600, 400).automatic
    assert not estimate_cost((large_kernel,), 600, 400).automatic


@pytest.mark.parametrize(
    "method",
    [
        "text_ocr",
        "mobile_sam",
        "yolo_seg",
        "omniparser",
        "unknown",
        "sample_video_frames",
        "export_vector",
    ],
)
def test_external_unknown_temporal_and_side_effects_require_explicit_run(method):
    assert not estimate_cost((CostStep(method, {}),), 20, 20).automatic


@pytest.mark.parametrize(
    "step",
    [
        CostStep("preprocess_resize", {"scale": 40}),
        CostStep("preprocess_crop_pad", {"left": -10000, "top": -10000}),
    ],
)
def test_intermediate_expansion_is_included_in_memory_budget(step):
    assert estimate_cost((step, CostStep("canny", {})), 200, 200).reason == "memory"


def test_resize_before_expensive_step_can_make_a_linear_pipeline_cheap():
    steps = (CostStep("preprocess_resize", {"scale": 0.1}), CostStep("canny", {}))
    assert estimate_cost(steps, 1600, 1000).automatic


def test_observations_are_conservative_bounded_and_configuration_specific():
    observations = CostObservations(capacity=2)
    estimate = estimate_cost((CostStep("canny", {}),), 100, 100)
    observations.record("a", 10000, 700)
    assert not observations.adjust("a", 100, estimate).automatic
    assert observations.adjust("b", 100, estimate).automatic
    observations.record("a", 10000, 10)
    assert not observations.adjust("a", 10000, estimate).automatic
    observations.record("b", 100, 1)
    observations.record("c", 100, 1)
    assert observations.adjust("a", 100, estimate).automatic


def test_graph_counts_all_branches_and_skips_disabled_methods():
    payload = {
        "nodes": [
            {"node_type": "source_image"},
            {"node_type": "canny", "params": {}},
            {"node_type": "text_ocr", "enabled": False},
            {"node_type": "merge_image"},
            {"node_type": "result_output"},
        ]
    }
    request = SimpleNamespace(
        mode="Pipeline",
        cv_app_mode="general",
        method_flow_json=json.dumps(payload),
        settings_json="{}",
    )
    steps, graph, key = request_cost_inputs(request)
    assert graph and estimate_cost(steps, 100, 100, graph=graph).automatic
    payload["nodes"][2]["enabled"] = True
    request.method_flow_json = json.dumps(payload)
    steps, graph, other_key = request_cost_inputs(request)
    assert other_key != key
    assert estimate_cost(steps, 100, 100, graph=graph).reason == "external"


def test_nonfinite_cost_parameters_never_allow_automatic_work():
    assert not estimate_cost(
        (CostStep("preprocess_resize", {"scale": float("inf")}),), 100, 100
    ).automatic
