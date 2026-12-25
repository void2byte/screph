from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.methods.core.types import CVResultStatus


def _plan(
    plan_id: str,
    *,
    action_type: str,
    steps: tuple[IndustrialActionStep, ...],
    roi: dict[str, object] | None = None,
    spatial: SpatialContract | None = None,
) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id=plan_id,
        spatial=spatial or SpatialContract(),
        actions=(
            IndustrialAction(
                action_id=f"{plan_id}-action",
                action_type=action_type,
                source_ref="frame",
                roi=dict(roi or {}),
                steps=steps,
            ),
        ),
    )


def _rect_scene(
    *,
    image_size: tuple[int, int] = (120, 120),
    rect_center: tuple[int, int] = (60, 60),
    rect_size: tuple[int, int] = (54, 26),
    angle_deg: float = 30.0,
) -> np.ndarray:
    image = np.zeros((image_size[0], image_size[1], 3), dtype=np.uint8)
    rect = (rect_center, rect_size, angle_deg)
    box = cv2.boxPoints(rect)
    cv2.drawContours(image, [np.int32(np.round(box))], 0, (255, 255, 255), -1)
    return image


def _circle_scene(
    *,
    image_size: tuple[int, int] = (128, 128),
    center: tuple[int, int] = (64, 64),
    radius: int = 20,
) -> np.ndarray:
    image = np.zeros((image_size[0], image_size[1], 3), dtype=np.uint8)
    cv2.circle(image, center, radius, (255, 255, 255), -1)
    return image


def _two_contour_scene() -> np.ndarray:
    image = np.zeros((96, 96, 3), dtype=np.uint8)
    cv2.rectangle(image, (8, 12), (28, 32), (255, 255, 255), -1)
    cv2.rectangle(image, (56, 42), (84, 76), (255, 255, 255), -1)
    return image


def _run(plan: IndustrialCvPlan, image: np.ndarray):
    return IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": image}),
    ).run


@pytest.mark.parametrize(
    "step_type",
    (
        "measure_rotated_rect",
        "measure_circle",
        "measure_angle",
        "measure_contour",
        "check_tolerance",
    ),
)
def test_advanced_metrology_steps_are_shared_with_general_image_processing(
    step_type: str,
) -> None:
    assert get_method_by_step_type(step_type, cv_mode=AppMode.GENERAL) is not None
    assert get_method_by_step_type(step_type, cv_mode=AppMode.INDUSTRIAL) is not None


@pytest.mark.parametrize(
    ("selection_policy", "expected_count", "expected_status"),
    [
        ("single", 0, CVResultStatus.USER_CONFIG_ERROR.value),
        ("largest", 1, CVResultStatus.OK.value),
        ("all", 2, CVResultStatus.OK.value),
    ],
)
def test_measure_contour_selection_policy_handles_ambiguity_and_largest_selection(
    selection_policy: str,
    expected_count: int,
    expected_status: str,
) -> None:
    plan = _plan(
        "plan-contour-selection",
        action_type="measure_contour",
        steps=(
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 1},
            ),
            IndustrialActionStep(
                id="contours",
                step_type="find_contours",
                params={"area_min": 1.0},
            ),
            IndustrialActionStep(
                id="measure",
                step_type="measure_contour",
                params={"selection_policy": selection_policy},
            ),
        ),
    )

    run = _run(plan, _two_contour_scene())

    assert run.traces[0]["steps"][-1]["type"] == "measure_contour"
    assert run.traces[0]["steps"][-1]["status"] == expected_status
    if selection_policy == "single":
        assert run.status == "failed"
        assert run.diagnostics[0].code == "ambiguous_contour_selection"
        assert run.diagnostics[0].details["contour_count"] == 2
        return

    industrial = run.outputs["plan-contour-selection-action"]["data"]["industrial"]
    measurements = industrial["measurements"]
    assert len(measurements) == expected_count
    assert all(measurement["kind"] == "contour" for measurement in measurements)
    assert run.traces[0]["spatial"] == plan.spatial.to_dict()


def test_measure_rotated_rect_reports_geometry_and_mm_scaling() -> None:
    image = _rect_scene(angle_deg=30.0)
    px_plan = _plan(
        "plan-rotated-rect-px",
        action_type="measure_rotated_rect",
        steps=(
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 1},
            ),
            IndustrialActionStep(
                id="contours",
                step_type="find_contours",
                params={"area_min": 1.0},
            ),
            IndustrialActionStep(id="measure", step_type="measure_rotated_rect"),
        ),
    )

    px_run = _run(px_plan, image)
    px_measurement = px_run.outputs["plan-rotated-rect-px-action"]["data"]["industrial"]["measurements"][0]

    assert px_run.status == "completed"
    assert px_run.traces[0]["steps"][-1]["status"] == CVResultStatus.OK.value
    assert px_measurement["kind"] == "rotated_rect"
    assert set(px_measurement) >= {"width_px", "height_px", "angle_deg", "center_px"}
    assert px_measurement["center_px"]["x"] == pytest.approx(60, abs=2)
    assert px_measurement["center_px"]["y"] == pytest.approx(60, abs=2)
    assert sorted([px_measurement["width_px"], px_measurement["height_px"]]) == pytest.approx(
        sorted([54.0, 26.0]),
        abs=2.5,
    )
    assert abs(abs(px_measurement["angle_deg"]) - 30.0) <= 5.0

    mm_plan = _plan(
        "plan-rotated-rect-mm",
        action_type="measure_rotated_rect",
        spatial=SpatialContract(mm_per_pixel=0.25),
        steps=(
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 1},
            ),
            IndustrialActionStep(
                id="contours",
                step_type="find_contours",
                params={"area_min": 1.0},
            ),
            IndustrialActionStep(
                id="measure",
                step_type="measure_rotated_rect",
                params={"units": "mm"},
            ),
        ),
    )

    mm_run = _run(mm_plan, image)
    mm_measurement = mm_run.outputs["plan-rotated-rect-mm-action"]["data"]["industrial"]["measurements"][0]

    assert mm_measurement["width_mm"] == pytest.approx(mm_measurement["width_px"] * 0.25, rel=1e-3)
    assert mm_measurement["height_mm"] == pytest.approx(mm_measurement["height_px"] * 0.25, rel=1e-3)
    assert mm_measurement["kind"] == "rotated_rect"
    assert mm_run.traces[0]["spatial"]["mm_per_pixel"] == pytest.approx(0.25)


def test_measure_circle_reports_radius_and_diameter_in_px_and_mm() -> None:
    image = _circle_scene(radius=18)
    px_plan = _plan(
        "plan-circle-px",
        action_type="measure_circle",
        steps=(
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 1},
            ),
            IndustrialActionStep(
                id="contours",
                step_type="find_contours",
                params={"area_min": 1.0},
            ),
            IndustrialActionStep(id="measure", step_type="measure_circle"),
        ),
    )

    px_run = _run(px_plan, image)
    px_measurement = px_run.outputs["plan-circle-px-action"]["data"]["industrial"]["measurements"][0]

    assert px_measurement["kind"] == "circle"
    assert px_measurement["radius_px"] == pytest.approx(18.0, abs=1.5)
    assert px_measurement["diameter_px"] == pytest.approx(36.0, abs=3.0)

    mm_plan = _plan(
        "plan-circle-mm",
        action_type="measure_circle",
        spatial=SpatialContract(mm_per_pixel=0.4),
        steps=(
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 1},
            ),
            IndustrialActionStep(
                id="contours",
                step_type="find_contours",
                params={"area_min": 1.0},
            ),
            IndustrialActionStep(
                id="measure",
                step_type="measure_circle",
                params={"units": "mm"},
            ),
        ),
    )

    mm_run = _run(mm_plan, image)
    mm_measurement = mm_run.outputs["plan-circle-mm-action"]["data"]["industrial"]["measurements"][0]

    assert mm_measurement["radius_mm"] == pytest.approx(mm_measurement["radius_px"] * 0.4, rel=1e-3)
    assert mm_measurement["diameter_mm"] == pytest.approx(mm_measurement["diameter_px"] * 0.4, rel=1e-3)
    assert mm_run.traces[0]["spatial"]["mm_per_pixel"] == pytest.approx(0.4)


def test_measure_angle_reports_right_angle_in_current_px() -> None:
    plan = _plan(
        "plan-angle-px",
        action_type="measure_angle",
        steps=(
            IndustrialActionStep(
                id="measure",
                step_type="measure_angle",
                params={
                    "x1": 20,
                    "y1": 20,
                    "x2": 60,
                    "y2": 20,
                    "x3": 20,
                    "y3": 20,
                    "x4": 20,
                    "y4": 60,
                    "space": "current_px",
                },
            ),
        ),
    )

    run = _run(plan, np.zeros((96, 96, 3), dtype=np.uint8))
    measurement = run.outputs["plan-angle-px-action"]["data"]["industrial"]["measurements"][0]

    assert run.status == "completed"
    assert measurement["space"] == "current_px"
    assert measurement["angle_deg"] == pytest.approx(90.0, abs=1e-3)
    assert run.traces[0]["steps"][-1]["status"] == CVResultStatus.OK.value


def test_measure_angle_world_mm_requires_transform_and_respects_roi_binding() -> None:
    missing_transform_plan = _plan(
        "plan-angle-world-missing",
        action_type="measure_angle",
        steps=(
            IndustrialActionStep(
                id="measure",
                step_type="measure_angle",
                params={
                    "x1": 10,
                    "y1": 10,
                    "x2": 30,
                    "y2": 10,
                    "x3": 10,
                    "y3": 10,
                    "x4": 10,
                    "y4": 30,
                    "space": "world_mm",
                },
            ),
        ),
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(missing_transform_plan)

    assert "missing_world_transform" in {item.code for item in exc_info.value.diagnostics}

    plan = _plan(
        "plan-angle-world",
        action_type="measure_angle",
        roi={"space": "image_px", "x": 12, "y": 8, "w": 40, "h": 36},
        spatial=SpatialContract(
            world_transform=(
                (0.5, 0.0, 4.0),
                (0.0, 0.5, 2.0),
                (0.0, 0.0, 1.0),
            )
        ),
        steps=(
            IndustrialActionStep(
                id="roi",
                step_type="roi_extract",
                params={"source": "action.roi"},
            ),
            IndustrialActionStep(
                id="measure",
                step_type="measure_angle",
                params={
                    "x1": 10,
                    "y1": 10,
                    "x2": 30,
                    "y2": 10,
                    "x3": 10,
                    "y3": 10,
                    "x4": 10,
                    "y4": 30,
                    "space": "world_mm",
                },
            ),
        ),
    )

    run = _run(plan, np.zeros((96, 96, 3), dtype=np.uint8))
    measurement = run.outputs["plan-angle-world-action"]["data"]["industrial"]["measurements"][0]

    assert run.status == "completed"
    assert run.traces[0]["bindings"][0]["geometry"] == {"x": 12, "y": 8, "width": 40, "height": 36}
    assert run.traces[0]["spatial"]["world_transform"][0][2] == pytest.approx(4.0)
    assert measurement["space"] == "world_mm"
    assert measurement["angle_deg"] == pytest.approx(90.0, abs=1e-3)


@pytest.mark.parametrize(
    ("nominal", "tolerance_minus", "tolerance_plus", "expected_status"),
    [
        (20.0, 0.25, 1.25, "PASS"),
        (20.5, 0.25, 1.25, "FAIL"),
    ],
)
def test_check_tolerance_uses_asymmetric_bounds_and_records_decisions(
    nominal: float,
    tolerance_minus: float,
    tolerance_plus: float,
    expected_status: str,
) -> None:
    plan = _plan(
        "plan-tolerance",
        action_type="measure_circle",
        spatial=SpatialContract(mm_per_pixel=1.0),
        steps=(
            IndustrialActionStep(
                id="threshold",
                step_type="threshold_mask",
                params={"method": "fixed", "threshold": 1},
            ),
            IndustrialActionStep(
                id="contours",
                step_type="find_contours",
                params={"area_min": 1.0},
            ),
            IndustrialActionStep(id="measure", step_type="measure_circle", params={"units": "mm"}),
            IndustrialActionStep(
                id="tolerance",
                step_type="check_tolerance",
                params={
                    "measurement": "diameter",
                    "units": "mm",
                    "nominal": nominal,
                    "tolerance_minus": tolerance_minus,
                    "tolerance_plus": tolerance_plus,
                },
            ),
        ),
    )

    run = _run(plan, _circle_scene(radius=10))
    industrial = run.outputs["plan-tolerance-action"]["data"]["industrial"]
    decision = industrial["decisions"][0]

    assert run.status in {"completed", "decision_failed"}
    assert decision["lower_bound"] == pytest.approx(nominal - tolerance_minus)
    assert decision["upper_bound"] == pytest.approx(nominal + tolerance_plus)
    assert decision["status"] == expected_status
    assert decision["passed"] is (expected_status == "PASS")
    assert run.traces[0]["steps"][-1]["status"] == CVResultStatus.OK.value
