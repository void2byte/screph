from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.pipeline.engine import run_pipeline_on_frame_traced
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry


def _two_rectangles_image() -> np.ndarray:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (8, 10), (19, 19), (255, 255, 255), -1)
    cv2.rectangle(image, (42, 18), (55, 29), (255, 255, 255), -1)
    return image


def _connected_components_spec() -> PipelineSpec:
    return PipelineSpec(
        cv_mode=AppMode.INDUSTRIAL,
        steps=[
            StepSpec(
                id="threshold",
                type="threshold_mask",
                params={
                    "method": "fixed",
                    "threshold": 1,
                    "invert": False,
                },
            ),
            StepSpec(
                id="components",
                type="connected_components",
                params={
                    "connectivity": 8,
                    "area_min": 20,
                    "area_max": 1_000,
                },
            ),
        ],
    )


def _measure_distance_plan(
    *,
    units: str,
    mm_per_pixel: float | None = None,
    with_roi: bool = False,
    world_transform: tuple[tuple[float, float, float], ...] = (),
) -> IndustrialCvPlan:
    roi = {
        "space": "image_px",
        "x": 10,
        "y": 5,
        "w": 30,
        "h": 30,
    } if with_roi else {}
    params: dict[str, object] = {
        "x1": 0,
        "y1": 0,
        "x2": 3,
        "y2": 4,
        "units": units,
    }
    if mm_per_pixel is not None:
        params["mm_per_pixel"] = mm_per_pixel
    action_steps = []
    if with_roi:
        action_steps.append(
            IndustrialActionStep(
                id="roi",
                step_type="roi_extract",
                params={"source": "action.roi"},
            )
        )
    action_steps.append(
        IndustrialActionStep(
            id="measure",
            step_type="measure_distance",
            params=params,
        )
    )
    return IndustrialCvPlan(
        plan_id="plan-measure-distance",
        spatial=SpatialContract(world_transform=world_transform) if world_transform else SpatialContract(),
        actions=(
            IndustrialAction(
                action_id="ia-measure",
                action_type="measure_distance",
                source_ref="frame",
                roi=roi,
                steps=tuple(action_steps),
            ),
        ),
    )


def test_connected_components_is_mode_scoped_and_differs_from_general_registry() -> None:
    general_method = get_method_by_step_type("connected_components", cv_mode=AppMode.GENERAL)
    industrial_method = get_method_by_step_type("connected_components", cv_mode=AppMode.INDUSTRIAL)

    assert general_method is not None
    assert industrial_method is not None
    assert general_method.__class__ is not industrial_method.__class__
    assert general_method.get_descriptor().category == "shapes"
    assert industrial_method.get_descriptor().category == "industrial"
    assert "connected_components" in get_step_definitions_from_registry(cv_mode=AppMode.GENERAL)
    assert "connected_components" in get_step_definitions_from_registry(cv_mode=AppMode.INDUSTRIAL)


def test_connected_components_pipeline_emits_structured_components_and_filtered_mask() -> None:
    frame = CVFrame.from_roi_image(_two_rectangles_image())

    result, trace = run_pipeline_on_frame_traced(frame, _connected_components_spec())

    assert result.normalized_status() == CVResultStatus.OK
    assert [row["status"] for row in result.metrics["pipeline_steps"]] == [CVResultStatus.OK.value, CVResultStatus.OK.value]
    assert [row["status"] for row in trace] == [CVResultStatus.OK.value, CVResultStatus.OK.value]
    assert result.mask is not None
    assert result.elements is not None
    assert len(result.elements) == 2
    components = result.data["industrial"]["components"]
    assert result.elements == result.data["elements"]
    assert [item["bbox"] for item in result.elements] == [item["bbox"] for item in components]
    assert result.metrics["connected_components.industrial.connected_components.component_count"] == 2

    first = components[0]
    assert first["space"] == "current_px"
    assert set(first["bbox"]) == {"x", "y", "width", "height"}
    assert {"component_id", "bbox", "area_px2", "centroid", "space"} <= set(first)
    assert first["bbox"]["width"] > 0
    assert first["bbox"]["height"] > 0
    assert first["area_px2"] > 0
    assert first["centroid"]["x"] > 0
    assert first["centroid"]["y"] > 0

    expected_mask = np.zeros((64, 96), dtype=np.uint8)
    expected_mask[10:20, 8:20] = 255
    expected_mask[18:30, 42:56] = 255
    np.testing.assert_array_equal(result.mask, expected_mask)
    assert trace[1]["issues"] == []
    assert result.metrics["pipeline_steps"][1]["issues"] == []


def test_connected_components_requires_a_mask() -> None:
    frame = CVFrame.from_roi_image(np.zeros((32, 32, 3), dtype=np.uint8))

    result, trace = run_pipeline_on_frame_traced(
        frame,
        PipelineSpec(
            cv_mode=AppMode.INDUSTRIAL,
            steps=[
                StepSpec(
                    id="components",
                    type="connected_components",
                    params={
                        "connectivity": 8,
                        "area_min": 1,
                        "area_max": 1_000,
                    },
                )
            ],
        ),
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    issue = result.issue_data()[0]
    assert issue["code"] == "incompatible_step"
    assert issue["details"]["issues"]["components"] == ["Missing inputs: mask"]
    assert result.metrics["pipeline_steps"] == []
    assert trace == []


def test_connected_components_rejects_non_binary_mask() -> None:
    frame = CVFrame.from_roi_image(np.zeros((32, 32, 3), dtype=np.uint8))
    mask = np.zeros((32, 32), dtype=np.uint8)
    mask[4:20, 6:18] = 128
    # The compiled pipeline starts from its declared image input. Validate
    # malformed mask pixels at the method boundary that actually consumes them.
    method = get_method_by_step_type("connected_components", cv_mode=AppMode.INDUSTRIAL)
    result = method.run_as_step(
        frame.working_image,
        {"connectivity": 8, "area_min": 1, "area_max": 1_000},
        {"mask": mask},
    )

    assert result.normalized_status() == CVResultStatus.USER_CONFIG_ERROR
    assert result.issue_data()[0]["code"] == "invalid_action_contract"


def test_measure_distance_is_industrial_only_and_reports_px_and_mm_values() -> None:
    general_method = get_method_by_step_type("measure_distance", cv_mode=AppMode.GENERAL)
    industrial_method = get_method_by_step_type("measure_distance", cv_mode=AppMode.INDUSTRIAL)

    assert general_method is None
    assert industrial_method is not None

    px_plan = _measure_distance_plan(units="px")
    px_run = IndustrialCvPlanRunner().run_plan(
        px_plan,
        IndustrialInputBundle.from_frames({"frame": np.zeros((48, 48, 3), dtype=np.uint8)}),
    ).run

    assert px_run.status == "completed"
    assert px_run.diagnostics == ()
    px_measurement = px_run.outputs["ia-measure"]["data"]["industrial"]["measurements"][0]
    assert px_run.traces[0]["steps"][0]["status"] == CVResultStatus.OK.value
    assert px_measurement["space"] == "current_px"
    assert px_measurement["unit"] == "px"
    assert px_measurement["measurement_basis"] == "pixel_distance"
    assert px_measurement["distance_px"] == pytest.approx(5.0)
    assert px_measurement["value"] == pytest.approx(5.0)

    mm_plan = _measure_distance_plan(units="mm", mm_per_pixel=0.5)
    mm_run = IndustrialCvPlanRunner().run_plan(
        mm_plan,
        IndustrialInputBundle.from_frames({"frame": np.zeros((48, 48, 3), dtype=np.uint8)}),
    ).run

    mm_measurement = mm_run.outputs["ia-measure"]["data"]["industrial"]["measurements"][0]
    assert mm_run.status == "completed"
    assert mm_measurement["unit"] == "mm"
    assert mm_measurement["measurement_basis"] == "mm_per_pixel"
    assert mm_measurement["distance_px"] == pytest.approx(5.0)
    assert mm_measurement["value"] == pytest.approx(2.5)
    assert mm_measurement["mm_per_pixel"] == pytest.approx(0.5)


def test_measure_distance_uses_world_transform_after_roi_extract() -> None:
    plan = _measure_distance_plan(
        units="mm",
        with_roi=True,
        world_transform=(
            (0.5, 0.0, 0.0),
            (0.0, 0.5, 0.0),
            (0.0, 0.0, 1.0),
        ),
    )

    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": np.zeros((64, 96, 3), dtype=np.uint8)}),
    ).run

    measurement = run.outputs["ia-measure"]["data"]["industrial"]["measurements"][0]
    assert run.status == "completed"
    assert run.traces[0]["bindings"][0]["geometry"] == {"x": 10, "y": 5, "width": 30, "height": 30}
    assert measurement["measurement_basis"] == "world_transform"
    assert measurement["value"] == pytest.approx(2.5)
    assert measurement["points_world_mm"]["start"]["x"] == pytest.approx(5.0)
    assert measurement["points_world_mm"]["start"]["y"] == pytest.approx(2.5)
    assert measurement["points_world_mm"]["end"]["x"] == pytest.approx(6.5)
    assert measurement["points_world_mm"]["end"]["y"] == pytest.approx(4.5)
    assert measurement["space"] == "current_px"


def test_measure_distance_validator_requires_world_contract_for_mm_units() -> None:
    plan = _measure_distance_plan(units="mm")

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    codes = {item.code for item in exc_info.value.diagnostics}
    assert "missing_world_transform" in codes
