import numpy as np
import pytest
from types import SimpleNamespace

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.auto_tune.method_settings import resolve_auto_tune_mode_for_step_type
from screen_selector.cv.pipeline.auto_tune import _apply_tuned_params_to_step
from screen_selector.cv.pipeline.models import StepSpec
from vision.auto_tune.base import ImageAnalysis
from vision.auto_tune.heuristics.color_kmeans import ColorKMeansHeuristic
from vision.auto_tune.heuristics.components import (
    ConnectedComponentsHeuristic,
    MSERHeuristic,
)
from vision.auto_tune.heuristics.contours import ContoursHeuristic
from vision.auto_tune.heuristics.edges import EdgesHeuristic
from vision.auto_tune.heuristics.hough import HoughCirclesHeuristic
from vision.auto_tune.heuristics.segmentation import (
    GrabCutHeuristic,
    WatershedHeuristic,
)
from llm.core.prompts.cv_expert import get_algorithm_context
from vision.auto_tune.base import AutoTuner
from vision.auto_tune.config import AutoTuneConfig


def test_auto_tuner_does_not_bypass_a_broken_parameter_schema(monkeypatch):
    tuner = AutoTuner(AutoTuneConfig())

    def broken_schema(panel):
        raise RuntimeError("schema unavailable")

    monkeypatch.setattr(
        "screen_selector.cv.methods.core.registry.get_method",
        lambda *args, **kwargs: SimpleNamespace(get_params_schema=broken_schema),
    )
    with pytest.raises(RuntimeError, match="schema unavailable"):
        tuner._normalize_params_for_algorithm("Edges", {"threshold1": -10000})


def test_pipeline_auto_tune_apply_normalizes_contours_params_to_canonical_schema():
    step = StepSpec(id="contours", type="contours_detect", params={})

    _apply_tuned_params_to_step(
        step,
        "Contours",
        {
            "threshold1": 25,
            "threshold2": 90,
            "blur": 5,
            "aperture_size": 5,
            "l2gradient": True,
            "area_min": 12,
            "area_max": 34,
            "circularity_min": 0.4,
        },
    )

    assert step.params["threshold1"] == 25
    assert step.params["threshold2"] == 90
    assert step.params["blur"] == 5
    assert step.params["aperture_size"] == 5
    assert step.params["l2gradient"] is True
    assert step.params["contour_area_min"] == 12.0
    assert step.params["contour_area_max"] == 34.0
    assert step.params["contour_circ_min"] == 0.4
    assert "area_min" not in step.params
    assert "area_max" not in step.params
    assert "circularity_min" not in step.params


def test_pipeline_auto_tune_apply_accepts_current_shape_and_segmentation_keys():
    grabcut = StepSpec(id="grab", type="grabcut", params={})
    _apply_tuned_params_to_step(
        grabcut,
        "Seg-GrabCut",
        {"iterations": 6, "rect_margin_pct": 14.0},
    )
    assert grabcut.params["iterations"] == 6
    assert grabcut.params["rect_margin_pct"] == 14.0

    watershed = StepSpec(id="water", type="watershed", params={})
    _apply_tuned_params_to_step(
        watershed,
        "Seg-Watershed",
        {
            "blur_k": 7,
            "opening_iterations": 2,
            "background_iterations": 3,
            "foreground_ratio": 0.5,
            "invert": True,
        },
    )
    assert watershed.params["blur_k"] == 7
    assert watershed.params["opening_iterations"] == 2
    assert watershed.params["background_iterations"] == 3
    assert watershed.params["foreground_ratio"] == 0.5
    assert watershed.params["invert"] is True

    circles = StepSpec(id="circles", type="hough_circles", params={})
    _apply_tuned_params_to_step(
        circles,
        "Hough-Circles",
        {
            "dp": 1.4,
            "min_dist": 18,
            "param1": 120,
            "param2": 28,
            "min_radius": 6,
            "max_radius": 42,
        },
    )
    assert circles.params["dp"] == 1.4
    assert circles.params["min_dist"] == 18
    assert circles.params["param1"] == 120
    assert circles.params["param2"] == 28
    assert circles.params["min_radius"] == 6
    assert circles.params["max_radius"] == 42

    components = StepSpec(id="cc", type="connected_components", params={})
    _apply_tuned_params_to_step(
        components,
        "Connected-Components",
        {"thresh_method": "ADAPTIVE", "cc_area_min": 11, "cc_area_max": 99},
    )
    assert components.params["thresh_method"] == "adaptive"
    assert components.params["area_min"] == 11
    assert components.params["area_max"] == 99

    mser = StepSpec(id="mser", type="mser", params={})
    _apply_tuned_params_to_step(
        mser,
        "MSER",
        {
            "mser_delta": 4,
            "mser_min_area": 60,
            "mser_max_area": 300,
            "max_variation": 0.35,
        },
    )
    assert mser.params["delta"] == 4
    assert mser.params["min_area"] == 60
    assert mser.params["max_area"] == 300
    assert mser.params["max_variation"] == 0.35


def test_updated_heuristics_emit_current_contract_keys():
    image = np.zeros((120, 160, 3), dtype=np.uint8)

    grabcut = GrabCutHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, is_high_contrast=True),
    )
    assert "iterations" in grabcut.params
    assert "rect_margin_pct" in grabcut.params
    assert "gc_iters" not in grabcut.params

    watershed = WatershedHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, edge_density=0.2),
    )
    assert "blur_k" in watershed.params
    assert "opening_iterations" in watershed.params
    assert "background_iterations" in watershed.params
    assert "foreground_ratio" in watershed.params
    assert "invert" in watershed.params
    assert "open_k" not in watershed.params
    assert "close_k" not in watershed.params

    circles = HoughCirclesHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, is_high_contrast=True),
    )
    for key in ("dp", "min_dist", "param1", "param2", "min_radius", "max_radius"):
        assert key in circles.params

    components = ConnectedComponentsHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, is_low_light=True),
    )
    assert components.params["thresh_method"] == "adaptive"

    mser = MSERHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, is_high_contrast=True),
    )
    assert "max_variation" in mser.params

    edges = EdgesHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, is_noisy=True),
    )
    assert "aperture_size" in edges.params
    assert "l2gradient" in edges.params

    contours = ContoursHeuristic().analyze(
        image,
        ImageAnalysis(width=160, height=120, histogram_median=100.0),
    )
    assert "contour_area_min" in contours.params
    assert "contour_area_max" in contours.params
    assert "contour_circ_min" in contours.params
    assert "area_min" not in contours.params
    assert "circularity_min" not in contours.params

    kmeans = ColorKMeansHeuristic().analyze(
        image,
        ImageAnalysis(
            width=160,
            height=120,
            is_colorful=True,
            color_variance=6000.0,
            saturation_mean=120.0,
        ),
    )
    assert "k" in kmeans.params
    assert "space" in kmeans.params
    assert "pick" in kmeans.params
    assert "kmeans_k" not in kmeans.params


def test_cv_expert_prompt_context_uses_canonical_parameter_names():
    grabcut_ctx = get_algorithm_context("Seg-GrabCut")
    assert "iterations" in grabcut_ctx
    assert "rect_margin_pct" in grabcut_ctx
    assert "gc_iters" not in grabcut_ctx

    watershed_ctx = get_algorithm_context("Seg-Watershed")
    assert "blur_k" in watershed_ctx
    assert "foreground_ratio" in watershed_ctx
    assert "dist_transform" not in watershed_ctx

    hough_lines_ctx = get_algorithm_context("Hough-Lines")
    assert "min_line_length" in hough_lines_ctx
    assert "hough_min_len" not in hough_lines_ctx

    circles_ctx = get_algorithm_context("Hough-Circles")
    assert "param1" in circles_ctx
    assert "param2" in circles_ctx
    assert "hough_dp" not in circles_ctx

    components_ctx = get_algorithm_context("Connected-Components")
    assert "thresh_method" in components_ctx
    assert "cc_area_min" not in components_ctx

    mser_ctx = get_algorithm_context("MSER")
    assert "max_variation" in mser_ctx
    assert "mser_delta" not in mser_ctx


def test_preprocess_auto_tune_modes_are_supported_and_apply_to_pipeline_steps():
    tuner = AutoTuner(AutoTuneConfig())
    for mode in (
        "_PreprocessGrayscale",
        "_PreprocessBrightnessContrast",
        "_PreprocessGamma",
        "_PreprocessGaussianBlur",
        "_PreprocessMedianBlur",
        "_PreprocessClahe",
        "_PreprocessResize",
        "_PreprocessCropPad",
        "_PreprocessRotate",
        "_PreprocessDeskew",
    ):
        assert tuner.is_supported(mode)

    step = StepSpec(id="resize", type="preprocess_resize", params={})
    _apply_tuned_params_to_step(
        step,
        "_PreprocessResize",
        {"mode": "scale", "scale": 2.4, "interpolation": "lanczos"},
    )

    assert step.params["mode"] == "scale"
    assert step.params["scale"] == 2.4
    assert step.params["interpolation"] == "lanczos"


def test_pipeline_auto_tune_apply_uses_requested_cv_mode_for_industrial_step():
    assert resolve_auto_tune_mode_for_step_type("threshold_mask") == "_IndustrialThresholdMask"
    assert resolve_auto_tune_mode_for_step_type("threshold_mask", cv_mode=AppMode.GUI_AUTOMATION) == ""
    assert (
        resolve_auto_tune_mode_for_step_type(
            "threshold_mask",
            cv_mode=AppMode.INDUSTRIAL,
        )
        == "_IndustrialThresholdMask"
    )

    step = StepSpec(id="threshold", type="threshold_mask", params={"method": "otsu"})
    _apply_tuned_params_to_step(
        step,
        "_IndustrialThresholdMask",
        {
            "method": "adaptive_gaussian",
            "threshold": "512",
            "block_size": 13,
            "c_value": "-4",
            "invert": "true",
            "ignored": "not in schema",
        },
        cv_mode=AppMode.INDUSTRIAL,
    )

    assert step.params["method"] == "adaptive_gaussian"
    assert step.params["threshold"] == 255
    assert step.params["block_size"] == 13
    assert step.params["c_value"] == -4
    assert step.params["invert"] is True
    assert "ignored" not in step.params


def test_cv_expert_prompt_context_describes_preprocess_parameters():
    resize_ctx = get_algorithm_context("_PreprocessResize")
    deskew_ctx = get_algorithm_context("_PreprocessDeskew")

    assert "scale" in resize_ctx
    assert "interpolation" in resize_ctx
    assert "max_angle" in deskew_ctx
    assert "foreground_mode" in deskew_ctx
