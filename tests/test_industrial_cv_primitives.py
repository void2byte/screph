from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.methods.core.registry import (
    get_method_by_step_type,
    get_pipeline_methods,
)
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry


def _make_lighting_image() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[:] = (42, 42, 42)
    image[:, 32:64] = (84, 84, 84)
    image[:, 64:] = (120, 120, 120)
    cv2.rectangle(image, (12, 14), (32, 48), (65, 65, 65), -1)
    cv2.rectangle(image, (52, 10), (78, 50), (96, 96, 96), -1)
    return image


def _make_noise_mask() -> np.ndarray:
    mask = np.zeros((48, 48), dtype=np.uint8)
    mask[10:24, 10:24] = 255
    mask[3, 3] = 255
    mask[38, 41] = 255
    return mask


def _make_contour_mask() -> np.ndarray:
    mask = np.zeros((64, 64), dtype=np.uint8)
    cv2.rectangle(mask, (8, 8), (30, 30), 255, -1)
    cv2.rectangle(mask, (48, 48), (50, 50), 255, -1)
    return mask


def _make_industrial_spec(step_type: str, params: dict[str, object]) -> PipelineSpec:
    return PipelineSpec(
        cv_mode=AppMode.INDUSTRIAL,
        steps=[StepSpec(id=f"{step_type}_step", type=step_type, params=params)],
    )


@pytest.mark.parametrize(
    "step_type",
    ("normalize_lighting", "morphology", "filter_contours"),
)
def test_industrial_only_cv_primitives_are_registered_only_in_industrial_mode(step_type: str) -> None:
    assert get_method_by_step_type(step_type, cv_mode=AppMode.GENERAL) is None

    industrial_method = get_method_by_step_type(step_type, cv_mode=AppMode.INDUSTRIAL)
    assert industrial_method is not None
    assert industrial_method.step_type == step_type

    general_defs = get_step_definitions_from_registry(cv_mode=AppMode.GENERAL)
    industrial_defs = get_step_definitions_from_registry(cv_mode=AppMode.INDUSTRIAL)

    assert step_type not in general_defs
    assert step_type in industrial_defs
    assert step_type in {method.step_type for method in get_pipeline_methods(cv_mode=AppMode.INDUSTRIAL)}
    assert step_type not in {method.step_type for method in get_pipeline_methods(cv_mode=AppMode.GENERAL)}


def test_normalize_lighting_clahe_preserves_shape_and_reports_method_metric() -> None:
    image = _make_lighting_image()
    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(image),
        _make_industrial_spec(
            "normalize_lighting",
            {
                "method": "clahe",
                "clip_limit": 2.0,
                "tile_grid_size": 8,
            },
        ),
    )

    assert frame.image is not None
    assert frame.image.shape == image.shape
    assert frame.metrics["normalize_lighting.industrial.normalize_lighting.method"] == "clahe"
    assert frame.metrics["pipeline_steps"][0]["status"] == CVResultStatus.OK.value
    assert trace[0]["status"] == CVResultStatus.OK.value


def test_normalize_lighting_rejects_non_uint8_image_with_structured_error() -> None:
    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((32, 32), dtype=np.float32)),
        _make_industrial_spec("normalize_lighting", {"method": "clahe"}),
    )

    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.issue_data()[0]["code"] == "invalid_action_contract"
    assert trace[0]["issues"][0]["code"] == "invalid_action_contract"


def test_morphology_open_requires_mask_and_removes_isolated_noise() -> None:
    mask = _make_noise_mask()
    frame = CVFrame.from_roi_image(cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR))
    spec = _make_industrial_spec(
        "morphology", {"operation": "open", "kernel_size": 3, "iterations": 1}
    )
    spec.steps.insert(0, StepSpec(
        id="threshold", type="threshold_mask",
        params={"method": "fixed", "threshold": 1, "invert": False},
    ))

    result, trace = run_pipeline_on_frame_traced(
        frame,
        spec,
    )

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    expected_mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)

    assert result.mask is not None
    assert result.mask.shape == mask.shape
    assert result.mask[3, 3] == 0
    assert result.mask[38, 41] == 0
    assert np.all(result.mask[11:23, 11:23] == 255)
    np.testing.assert_array_equal(result.mask, expected_mask)
    assert result.metrics["pipeline_steps"][-1]["status"] == CVResultStatus.OK.value
    assert trace[-1]["status"] == CVResultStatus.OK.value


def test_morphology_open_reports_structured_mask_requirement() -> None:
    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((32, 32, 3), dtype=np.uint8)),
        _make_industrial_spec(
            "morphology",
            {
                "operation": "open",
                "kernel_size": 3,
                "iterations": 1,
            },
        ),
    )

    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.issue_data()[0]["code"] == "incompatible_step"
    assert frame.metrics["pipeline_steps"] == []
    assert frame.metrics["pipeline_stop_reason"] == "incompatible_step"
    assert "morphology_step" in frame.issue_data()[0]["details"]["issues"]
    assert trace == []


def test_filter_contours_filters_small_contours_and_preserves_mask() -> None:
    mask = _make_contour_mask()
    frame = CVFrame.from_roi_image(cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR))
    spec = _make_industrial_spec(
        "filter_contours",
        {"area_min": 50.0, "area_max": 10_000.0, "circularity_min": 0.0},
    )
    spec.steps[:0] = [
        StepSpec(id="threshold", type="threshold_mask",
                 params={"method": "fixed", "threshold": 1, "invert": False}),
        StepSpec(id="contours", type="find_contours", params={}),
    ]

    result, trace = run_pipeline_on_frame_traced(
        frame,
        spec,
    )

    assert result.mask is not None
    np.testing.assert_array_equal(result.mask, mask)
    assert result.contours is not None
    assert len(result.contours) == 1
    assert result.metrics["pipeline_steps"][-1]["status"] == CVResultStatus.OK.value
    assert trace[-1]["status"] == CVResultStatus.OK.value


def test_filter_contours_reports_structured_contours_requirement() -> None:
    frame, trace = run_pipeline_on_frame_traced(
        CVFrame.from_roi_image(np.zeros((32, 32, 3), dtype=np.uint8)),
        _make_industrial_spec(
            "filter_contours",
            {
                "area_min": 50.0,
                "area_max": 10_000.0,
                "circularity_min": 0.0,
            },
        ),
    )

    assert frame.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert frame.issue_data()[0]["code"] == "incompatible_step"
    assert frame.metrics["pipeline_steps"] == []
    assert frame.metrics["pipeline_stop_reason"] == "incompatible_step"
    assert "filter_contours_step" in frame.issue_data()[0]["details"]["issues"]
    assert trace == []
