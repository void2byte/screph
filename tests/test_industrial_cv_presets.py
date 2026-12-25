from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.planning.presets import (
    IndustrialPresetBuildError,
    IndustrialPresetRequest,
    build_industrial_preset,
    get_industrial_preset,
    list_industrial_presets,
)
from screen_selector.cv.industrial.planning.validator import validate_industrial_plan
from screen_selector.cv.industrial.domain.coordinates import SpatialContract


def _industrial_scene() -> np.ndarray:
    image = np.zeros((96, 128, 3), dtype=np.uint8)
    image[12:68, 16:52] = (255, 255, 255)
    image[22:58, 72:110] = (180, 180, 180)
    cv2.circle(image, (98, 20), 7, (32, 32, 32), -1)
    return image


def _request(
    preset_id: str,
    *,
    units: str = "px",
    spatial: SpatialContract | None = None,
    reference_ref: str = "",
    tolerance: dict[str, object] | None = None,
    params: dict[str, dict[str, object]] | None = None,
    plan_id: str = "plan-001",
    action_id: str = "action-001",
    source_ref: str = "source-001",
    roi: dict[str, object] | None = None,
) -> IndustrialPresetRequest:
    return IndustrialPresetRequest(
        preset_id=preset_id,
        plan_id=plan_id,
        action_id=action_id,
        source_ref=source_ref,
        roi=roi or {"space": "image_px", "x": 16, "y": 12, "w": 48, "h": 56},
        units=units,
        spatial=spatial or SpatialContract(),
        reference_ref=reference_ref,
        tolerance=tolerance or {},
        params=params or {},
    )


def _step_types(plan) -> tuple[str, ...]:
    return tuple(step.step_type for step in plan.actions[0].steps)


def test_list_industrial_presets_exposes_expected_definitions() -> None:
    presets = list_industrial_presets()

    assert tuple(item.preset_id for item in presets) == (
        "measure_single_part",
        "count_parts",
        "reference_check",
        "registered_reference_check",
        "vector_from_contour",
    )

    measure, count, reference, registered, vector = presets
    assert measure.required_inputs == (
        "source_image",
        "roi",
        "units",
        "tolerance_spec",
    )
    assert count.required_inputs == ("source_image", "roi")
    assert reference.required_inputs == (
        "source_image",
        "roi",
        "reference_image",
    )
    assert vector.required_inputs == (
        "source_image",
        "roi",
        "units",
        "scale_if_mm",
    )
    assert vector.has_side_effects is True
    assert measure.target_type_ids == (
        "MEASUREMENT_ZONE",
        "TOLERANCE_REGION",
        "PART",
    )
    assert registered.required_inputs == reference.required_inputs
    assert "align_reference_ecc" in registered.step_types
    assert count.target_type_ids == ("PART",)
    assert reference.target_type_ids == ("DEFECT",)
    assert vector.target_type_ids == ("TOOLPATH_ZONE", "PART")
    assert vector.step_types == (
        "roi_extract",
        "threshold_mask",
        "find_contours",
        "export_vector",
    )

    definition = get_industrial_preset("measure_single_part")
    assert definition is measure
    assert definition.to_dict()["required_inputs"] == [
        "source_image",
        "roi",
        "units",
        "tolerance_spec",
    ]
    assert definition.to_dict()["agent_draft_available"] is True
    assert get_industrial_preset("vector_from_contour").to_dict()[
        "agent_draft_available"
    ] is False


def test_get_industrial_preset_rejects_unknown_id() -> None:
    with pytest.raises(IndustrialPresetBuildError) as exc_info:
        get_industrial_preset("missing_preset")

    assert exc_info.value.code == "unknown_preset"
    assert exc_info.value.details == {"preset_id": "missing_preset"}


@pytest.mark.parametrize(
    ("field_name", "request_kwargs", "expected_code"),
    [
        ("preset_id", {"preset_id": ""}, "unknown_preset"),
        ("plan_id", {"plan_id": ""}, "preset_plan_id_required"),
        ("source_ref", {"source_ref": ""}, "preset_source_required"),
        ("roi", {"roi": {}}, "preset_roi_required"),
    ],
)
def test_build_industrial_preset_reports_explicit_missing_field_codes(
    field_name: str,
    request_kwargs: dict[str, object],
    expected_code: str,
) -> None:
    base_kwargs = dict(
        preset_id="measure_single_part",
        plan_id="plan-001",
        action_id="action-001",
        source_ref="source-001",
        roi={"space": "image_px", "x": 16, "y": 12, "w": 48, "h": 56},
        units="px",
        spatial=SpatialContract(),
        tolerance={"nominal": 10.0, "tolerance": 1.0},
        params={},
    )
    base_kwargs.update(request_kwargs)
    request = IndustrialPresetRequest(**base_kwargs)

    with pytest.raises(IndustrialPresetBuildError) as exc_info:
        build_industrial_preset(request)

    assert exc_info.value.code == expected_code, field_name


def test_measure_single_part_builds_expected_action_chain_and_validates() -> None:
    plan = build_industrial_preset(
        _request(
            "measure_single_part",
            spatial=SpatialContract(mm_per_pixel=0.5),
            tolerance={"nominal": 20.5, "tolerance": 1.0},
        )
    )

    action = plan.actions[0]
    assert plan.plan_id == "plan-001"
    assert plan.metadata["preset_id"] == "measure_single_part"
    assert plan.metadata["preset_required_inputs"] == [
        "source_image",
        "roi",
        "units",
        "tolerance_spec",
    ]
    assert action.action_id == "action-001"
    assert action.action_type == "measure_single_part"
    assert action.source_ref == "source-001"
    assert action.side_effects == ()
    assert _step_types(plan) == (
        "roi_extract",
        "threshold_mask",
        "find_contours",
        "measure_contour",
        "check_tolerance",
        "stop_on_fail",
        "emit_result",
    )
    assert action.steps[3].params["units"] == "px"
    assert action.steps[4].params == {
        "measurement": "width",
        "units": "px",
        "nominal": 20.5,
        "tolerance_minus": 1.0,
        "tolerance_plus": 1.0,
    }
    assert validate_industrial_plan(plan) == ()


@pytest.mark.parametrize(
    ("tolerance", "expected_code"),
    [
        ({}, "preset_tolerance_required"),
        ({"nominal": 10.0}, "preset_tolerance_required"),
        ({"tolerance_minus": 1.0, "tolerance_plus": 1.0}, "preset_tolerance_required"),
        ({"nominal": 10.0, "tolerance": -1.0}, "invalid_tolerance_spec"),
        ({"nominal": 10.0, "tolerance_minus": -1.0, "tolerance_plus": 1.0}, "invalid_tolerance_spec"),
    ],
)
def test_measure_single_part_requires_tolerance_spec(
    tolerance: dict[str, object],
    expected_code: str,
) -> None:
    with pytest.raises(IndustrialPresetBuildError) as exc_info:
        build_industrial_preset(
            _request(
                "measure_single_part",
                tolerance=tolerance,
            )
        )

    assert exc_info.value.code == expected_code


def test_count_parts_builds_expected_action_chain() -> None:
    plan = build_industrial_preset(_request("count_parts"))

    assert plan.metadata["preset_id"] == "count_parts"
    assert plan.metadata["preset_required_inputs"] == ["source_image", "roi"]
    assert _step_types(plan) == (
        "roi_extract",
        "threshold_mask",
        "morphology",
        "find_contours",
        "measure_contour",
        "emit_result",
    )
    assert validate_industrial_plan(plan) == ()


def test_reference_check_requires_reference_ref_and_builds_expected_chain() -> None:
    with pytest.raises(IndustrialPresetBuildError) as exc_info:
        build_industrial_preset(_request("reference_check"))

    assert exc_info.value.code == "preset_reference_required"

    plan = build_industrial_preset(
        _request("reference_check", reference_ref="golden")
    )

    action = plan.actions[0]
    assert plan.metadata["preset_id"] == "reference_check"
    assert action.steps[1].params["reference_ref"] == "golden"
    assert _step_types(plan) == (
        "roi_extract",
        "reference_diff",
        "stop_on_fail",
        "emit_result",
    )
    assert validate_industrial_plan(plan) == ()


def test_vector_from_contour_sets_vector_artifact_and_supports_mm_scale() -> None:
    with pytest.raises(IndustrialPresetBuildError) as exc_info:
        build_industrial_preset(_request("vector_from_contour", units="mm"))

    assert exc_info.value.code == "missing_world_transform"

    plan = build_industrial_preset(
        _request(
            "vector_from_contour",
            units="mm",
            spatial=SpatialContract(mm_per_pixel=0.25),
        )
    )

    action = plan.actions[0]
    assert plan.metadata["preset_id"] == "vector_from_contour"
    assert plan.metadata["preset_required_inputs"] == [
        "source_image",
        "roi",
        "units",
        "scale_if_mm",
    ]
    assert action.side_effects == ("vector_artifact",)
    assert _step_types(plan) == (
        "roi_extract",
        "threshold_mask",
        "find_contours",
        "export_vector",
    )
    assert action.steps[-1].params["units"] == "mm"
    assert validate_industrial_plan(plan, allow_side_effect_steps=True) == ()


def test_measure_single_part_smoke_runs_on_synthetic_scene() -> None:
    plan = build_industrial_preset(
        _request(
            "measure_single_part",
            spatial=SpatialContract(mm_per_pixel=0.5),
            tolerance={"nominal": 36.0, "tolerance": 1.0},
            roi={"space": "image_px", "x": 16, "y": 12, "w": 48, "h": 56},
            source_ref="frame",
            plan_id="smoke-plan",
            action_id="smoke-action",
        )
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": _industrial_scene()}),
    ).run

    assert run.status == "completed"
    assert run.diagnostics == ()
    assert run.outputs["smoke-action"]["data"]["industrial"]["decisions"][0][
        "passed"
    ] is True
    assert run.outputs["smoke-action"]["artifacts"]["industrial_result"][
        "decisions"
    ][0]["passed"] is True
