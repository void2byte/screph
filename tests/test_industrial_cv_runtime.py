import hashlib
import json

import cv2
import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.diagnostics import IndustrialDiagnostic
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)
from screen_selector.cv.industrial.planning.compiler import (
    industrial_pipeline_spec_hash,
)
from screen_selector.cv.pipeline.spec_identity import CVSpecRevision


def _image_with_rect() -> np.ndarray:
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    cv2.rectangle(image, (20, 15), (60, 45), (255, 255, 255), -1)
    return image


def test_industrial_pipeline_hash_ignores_fresh_transport_identity():
    action = IndustrialAction(
        action_id="hash-action",
        action_type="emit",
        source_ref="frame",
        steps=[
            IndustrialActionStep(
                id="emit",
                step_type="emit_result",
            )
        ],
    )
    plan = IndustrialCvPlan(plan_id="hash-plan", actions=[action])

    first = plan.to_pipeline_spec(action)
    second = plan.to_pipeline_spec(action)
    historical_v1_payload = {
        "json_role": "cv_linear_pipeline_spec",
        "version": 2,
        "schema_version_semver": "0.1.0",
        "producer": "Screph",
        "cv_mode": "industrial",
        "steps": [
            {
                "id": "emit",
                "type": "emit_result",
                "enabled": True,
                "params": {"result_key": "industrial_result"},
            }
        ],
        "metadata": {
            "industrial": {
                "action_id": "hash-action",
                "action_type": "emit",
                "plan_id": "hash-plan",
                "spatial": {"source_space": "image_px"},
            },
            "spatial_contract": {"source_space": "image_px"},
        },
    }
    historical_v1_digest = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                historical_v1_payload,
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
    )

    assert first.spec_id != second.spec_id
    assert industrial_pipeline_spec_hash(first) == industrial_pipeline_spec_hash(
        second
    )
    assert historical_v1_digest == (
        "sha256:06ccbe1ca6066a1996f62c797f780edb96cc8a0bf71d7150f0d5ca90280fba96"
    )
    assert industrial_pipeline_spec_hash(first) == historical_v1_digest


def test_industrial_pipeline_hash_ignores_revision_but_tracks_semantics():
    action = IndustrialAction(
        action_id="hash-action",
        action_type="emit",
        source_ref="frame",
        steps=[
            IndustrialActionStep(
                id="emit",
                step_type="emit_result",
            )
        ],
    )
    plan = IndustrialCvPlan(plan_id="hash-plan", actions=[action])
    baseline = plan.to_pipeline_spec(action)
    revised = plan.to_pipeline_spec(action)
    revised.revision = CVSpecRevision(semantic=17, layout=9)

    assert industrial_pipeline_spec_hash(revised) == (
        industrial_pipeline_spec_hash(baseline)
    )

    revised.steps[0].enabled = False

    assert industrial_pipeline_spec_hash(revised) != (
        industrial_pipeline_spec_hash(baseline)
    )


def test_industrial_diagnostic_round_trip_preserves_user_guidance():
    payload = {
        "code": "missing_world_transform",
        "message": "Calibration is required.",
        "severity": "error",
        "plan_id": "plan-guidance",
        "run_id": "run-guidance",
        "action_id": "action-guidance",
        "step_id": "measure",
        "step_type": "measure_contour",
        "required": {"spatial_contract": "mm_per_pixel or world_transform"},
        "found": {"mm_per_pixel": 0.0, "world_transform": False},
        "safe_action": "Configure and verify calibration before rerunning.",
        "details": {"units": "mm"},
    }

    diagnostic = IndustrialDiagnostic.from_dict(payload)

    assert diagnostic.to_dict() == payload


def test_industrial_validator_rejects_general_mode_plan():
    plan = IndustrialCvPlan(
        plan_id="plan-general",
        cv_mode=AppMode.GENERAL,
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_distance",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                    )
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert exc_info.value.diagnostics[0].code == "invalid_action_contract"


def test_industrial_validator_rejects_unregistered_step(caplog):
    caplog.set_level(
        "ERROR",
        logger="screen_selector.cv.industrial.planning.validator",
    )
    plan = IndustrialCvPlan(
        plan_id="plan-ocr",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="emit_result",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="ocr",
                        step_type="unknown_cv_operation",
                        params={"language": "eng"},
                    )
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    diagnostic = next(
        item
        for item in exc_info.value.diagnostics
        if item.code == "mode_step_not_registered"
    )
    assert diagnostic.step_id == "ocr"
    assert diagnostic.step_type == "unknown_cv_operation"
    assert diagnostic.required == {
        "step_registration": {
            "cv_mode": "industrial",
            "step_type": "unknown_cv_operation",
        }
    }
    assert diagnostic.found == {"registered": False}
    assert "Industrial-registered step" in diagnostic.safe_action
    assert "code=mode_step_not_registered" in caplog.text
    assert "safe_action=Replace the step" in caplog.text


def test_industrial_validator_requires_source_ref():
    plan = IndustrialCvPlan(
        plan_id="plan-source",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="emit_result",
                steps=[IndustrialActionStep(id="emit", step_type="emit_result")],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert exc_info.value.diagnostics[0].code == "invalid_action_contract"
    assert "source_ref" in exc_info.value.diagnostics[0].message


def test_industrial_validator_rejects_mm_measurement_without_spatial_contract():
    plan = IndustrialCvPlan(
        plan_id="plan-mm",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_distance",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    )
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    codes = {item.code for item in exc_info.value.diagnostics}
    assert "missing_world_transform" in codes


def test_tolerance_consumes_world_measurements_without_requiring_calibration_again():
    plan = IndustrialCvPlan(
        plan_id="plan-tolerance-consumer",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_contour",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={
                            "units": "mm",
                            "mm_per_pixel": 0.5,
                        },
                    ),
                    IndustrialActionStep(
                        id="tolerance",
                        step_type="check_tolerance",
                        params={
                            "measurement": "width",
                            "units": "mm",
                            "nominal": 20.0,
                        },
                    ),
                ],
            )
        ],
    )

    assert validate_industrial_plan(plan) == ()


def test_industrial_validator_rejects_infinite_step_scale():
    plan = IndustrialCvPlan(
        plan_id="plan-infinite-scale",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_contour",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={
                            "units": "mm",
                            "mm_per_pixel": float("inf"),
                        },
                    )
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert "missing_world_transform" in {
        item.code for item in exc_info.value.diagnostics
    }


def test_industrial_validator_rejects_non_scalar_contract_condition():
    plan = IndustrialCvPlan(
        plan_id="plan-invalid-units-type",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_contour",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": ["mm"]},
                    )
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert "invalid_action_contract" in {
        item.code for item in exc_info.value.diagnostics
    }


def test_industrial_validator_invalidates_scalar_scale_after_resize():
    plan = IndustrialCvPlan(
        plan_id="plan-resized-scale",
        spatial=SpatialContract(mm_per_pixel=0.5),
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_distance",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="resize",
                        step_type="preprocess_resize",
                        params={"mode": "scale", "scale": 2.0},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_distance",
                        params={
                            "x1": 0,
                            "y1": 0,
                            "x2": 3,
                            "y2": 4,
                            "units": "mm",
                        },
                    ),
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert "missing_world_transform" in {
        item.code for item in exc_info.value.diagnostics
    }


def test_industrial_validator_preserves_scalar_scale_after_rigid_transform():
    plan = IndustrialCvPlan(
        plan_id="plan-rotated-scale",
        spatial=SpatialContract(mm_per_pixel=0.5),
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_distance",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="rotate",
                        step_type="preprocess_rotate",
                        params={"angle": 10.0},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_distance",
                        params={
                            "x1": 0,
                            "y1": 0,
                            "x2": 3,
                            "y2": 4,
                            "units": "mm",
                        },
                    ),
                ],
            )
        ],
    )

    assert validate_industrial_plan(plan) == ()


def test_industrial_runner_executes_deterministic_measurement_plan():
    plan = IndustrialCvPlan(
        plan_id="plan-measure",
        spatial=SpatialContract(mm_per_pixel=0.5),
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="measure_distance",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm", "selection_policy": "largest"},
                    ),
                    IndustrialActionStep(
                        id="tolerance",
                        step_type="check_tolerance",
                        params={
                            "measurement": "width",
                            "units": "mm",
                            "nominal": 20.5,
                            "tolerance_minus": 0.5,
                            "tolerance_plus": 0.5,
                        },
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ],
            )
        ],
    )

    inputs = IndustrialInputBundle.from_frames({"frame": _image_with_rect()})
    result = IndustrialCvPlanRunner().run_plan(plan, inputs)
    run = result.run

    assert run.status == "completed"
    assert run.diagnostics == ()
    action_output = run.outputs["ia-1"]
    industrial = action_output["data"]["industrial"]
    assert industrial["measurements"][0]["width_mm"] == pytest.approx(20.5)
    assert industrial["decisions"][0]["passed"] is True
    assert run.traces[0]["steps"][-1]["type"] == "emit_result"
    assert run.inputs[0]["source_ref"] == "frame"
    assert run.inputs[0]["content_hash"].startswith("sha256:")
    assert run.traces[0]["source"] == run.inputs[0]


def test_industrial_runner_rejects_implicit_array_input():
    plan = IndustrialCvPlan(
        plan_id="plan-input-type",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="emit_result",
                source_ref="frame",
                steps=[IndustrialActionStep(id="emit", step_type="emit_result")],
            )
        ],
    )

    with pytest.raises(TypeError, match="IndustrialInputBundle"):
        IndustrialCvPlanRunner().run_plan(plan, _image_with_rect())


def test_industrial_runner_reports_unresolved_source_ref(caplog):
    caplog.set_level(
        "ERROR",
        logger="screen_selector.cv.industrial.execution.runner",
    )
    plan = IndustrialCvPlan(
        plan_id="plan-missing-source",
        actions=[
            IndustrialAction(
                action_id="ia-1",
                action_type="emit_result",
                source_ref="missing",
                steps=[IndustrialActionStep(id="emit", step_type="emit_result")],
            )
        ],
    )
    inputs = IndustrialInputBundle.from_frames({"other": _image_with_rect()})

    run = IndustrialCvPlanRunner().run_plan(plan, inputs).run

    assert run.status == "failed"
    assert run.traces == ()
    assert run.diagnostics[0].code == "unsupported_source_adapter"
    assert run.diagnostics[0].details["source_ref"] == "missing"
    assert run.diagnostics[0].required == {
        "source_ref": "resolvable input reference"
    }
    assert run.diagnostics[0].found == {
        "source_ref": "missing",
        "available_source_refs": ["other"],
    }
    assert "Select an available Industrial input source" in (
        run.diagnostics[0].safe_action
    )
    assert "code=unsupported_source_adapter" in caplog.text
    assert "available_source_refs" in caplog.text


def test_industrial_input_bundle_snapshots_frame_and_hash():
    image = _image_with_rect()
    inputs = IndustrialInputBundle.from_frames({"frame": image})
    frame_input = inputs.get("frame")
    assert frame_input is not None
    original_hash = frame_input.content_hash

    image[:] = 0

    assert np.count_nonzero(frame_input.image) > 0
    assert frame_input.content_hash == original_hash
    assert frame_input.image.flags.writeable is False
    zero_hash = IndustrialInputBundle.from_frames({"frame": image}).frames[0].content_hash
    assert zero_hash != original_hash


def test_action_roi_binding_composes_crop_with_world_transform():
    plan = IndustrialCvPlan(
        plan_id="plan-world-roi",
        spatial=SpatialContract(
            world_transform=(
                (0.5, 0.0, 0.0),
                (0.0, 0.5, 0.0),
                (0.0, 0.0, 1.0),
            )
        ),
        actions=[
            IndustrialAction(
                action_id="ia-world",
                action_type="measure_distance",
                source_ref="frame",
                roi={
                    "space": "image_px",
                    "x": 10,
                    "y": 5,
                    "w": 70,
                    "h": 55,
                },
                steps=[
                    IndustrialActionStep(
                        id="roi",
                        step_type="roi_extract",
                        params={"source": "action.roi"},
                    ),
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ],
            )
        ],
    )

    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": _image_with_rect()}),
    ).run

    assert run.status == "completed", run.to_dict()
    measurement = run.outputs["ia-world"]["data"]["industrial"]["measurements"][0]
    assert run.traces[0]["bindings"][0]["geometry"] == {
        "x": 10,
        "y": 5,
        "width": 70,
        "height": 55,
    }
    assert measurement["measurement_basis"] == "world_transform"
    assert measurement["world_bbox_mm"]["x"] == pytest.approx(10.0)
    assert measurement["world_bbox_mm"]["y"] == pytest.approx(7.5)
    assert measurement["width_mm"] == pytest.approx(20.5)
    assert measurement["height_mm"] == pytest.approx(15.5)
    assert measurement["measurement_transform"][0][2] == pytest.approx(5.0)
    assert measurement["measurement_transform"][1][2] == pytest.approx(2.5)


def test_action_spatial_override_reaches_measurement_runtime():
    plan = IndustrialCvPlan(
        plan_id="plan-action-spatial",
        actions=[
            IndustrialAction(
                action_id="ia-spatial",
                action_type="measure_distance",
                source_ref="frame",
                params={"spatial": {"mm_per_pixel": 0.25}},
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    ),
                ],
            )
        ],
    )

    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": _image_with_rect()}),
    ).run

    measurement = run.outputs["ia-spatial"]["data"]["industrial"]["measurements"][0]
    assert run.status == "completed"
    assert run.traces[0]["spatial"]["mm_per_pixel"] == pytest.approx(0.25)
    assert measurement["measurement_basis"] == "mm_per_pixel"
    assert measurement["width_mm"] == pytest.approx(10.25)


def test_validator_rejects_conflicting_action_spatial_sources():
    plan = IndustrialCvPlan(
        plan_id="plan-spatial-conflict",
        actions=[
            IndustrialAction(
                action_id="ia-conflict",
                action_type="measure_distance",
                source_ref="frame",
                params={"spatial": {"mm_per_pixel": 0.5}},
                roi={
                    "space": "image_px",
                    "x": 0,
                    "y": 0,
                    "w": 10,
                    "h": 10,
                    "spatial": {"mm_per_pixel": 0.25},
                },
                steps=[
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    )
                ],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert "both params and roi" in str(exc_info.value)


def test_spatial_contract_rejects_singular_world_transform():
    with pytest.raises(ValueError, match="invertible"):
        SpatialContract(
            world_transform=(
                (1.0, 0.0, 0.0),
                (0.0, 0.0, 0.0),
                (0.0, 0.0, 1.0),
            )
        )


def test_validator_rejects_unused_action_roi():
    plan = IndustrialCvPlan(
        plan_id="plan-unused-roi",
        actions=[
            IndustrialAction(
                action_id="ia-unused-roi",
                action_type="emit_result",
                source_ref="frame",
                roi={"space": "image_px", "x": 0, "y": 0, "w": 10, "h": 10},
                steps=[IndustrialActionStep(id="emit", step_type="emit_result")],
            )
        ],
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert "requires roi_extract" in str(exc_info.value)


def test_world_transform_point_at_infinity_is_explicit_runtime_error():
    plan = IndustrialCvPlan(
        plan_id="plan-world-infinity",
        spatial=SpatialContract(
            world_transform=(
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
                (1.0, 0.0, -20.0),
            )
        ),
        actions=[
            IndustrialAction(
                action_id="ia-world-infinity",
                action_type="measure_distance",
                source_ref="frame",
                steps=[
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 100},
                    ),
                    IndustrialActionStep(
                        id="contours",
                        step_type="find_contours",
                        params={"area_min": 10},
                    ),
                    IndustrialActionStep(
                        id="measure",
                        step_type="measure_contour",
                        params={"units": "mm"},
                    ),
                ],
            )
        ],
    )

    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"frame": _image_with_rect()}),
    ).run

    assert run.status == "failed"
    assert run.diagnostics[0].code == "invalid_world_transform"
    assert "infinity" in run.diagnostics[0].message
    assert run.diagnostics[0].step_id == "measure"
    assert run.diagnostics[0].step_type == "measure_contour"
    assert run.diagnostics[0].required == {
        "world_transform": "finite invertible 3x3 transform"
    }
    assert run.diagnostics[0].found["issue_code"] == "invalid_world_transform"
    assert "finite invertible transform" in run.diagnostics[0].safe_action
