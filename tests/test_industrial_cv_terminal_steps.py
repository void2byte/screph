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
from screen_selector.cv.industrial.execution.runner import (
    IndustrialCvPlanRunner,
    IndustrialCvPlanRunnerConfig,
)
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.methods.core.registry import get_method_by_step_type


def _reference_scene() -> np.ndarray:
    image = np.zeros((64, 80, 3), dtype=np.uint8)
    cv2.rectangle(image, (10, 12), (48, 46), (180, 180, 180), -1)
    cv2.circle(image, (62, 20), 6, (255, 255, 255), -1)
    return image


def _square_image() -> np.ndarray:
    image = np.zeros((128, 128, 3), dtype=np.uint8)
    cv2.rectangle(image, (14, 14), (113, 113), (255, 255, 255), -1)
    return image


def _plan(
    plan_id: str,
    steps: list[IndustrialActionStep],
    *,
    spatial: SpatialContract | None = None,
) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id=plan_id,
        spatial=spatial or SpatialContract(),
        actions=(
            IndustrialAction(
                action_id=f"{plan_id}-action",
                action_type="terminal_test",
                source_ref="current",
                steps=tuple(steps),
            ),
        ),
    )


def _stop_plan(plan_id: str, *, changed: bool) -> IndustrialCvPlan:
    return _plan(
        plan_id,
        [
            IndustrialActionStep(
                id="diff",
                step_type="reference_diff",
                params={
                    "reference_ref": "golden",
                    "alignment": "none",
                    "diff_threshold": 10,
                    "max_changed_area_px2": 0,
                },
            ),
            IndustrialActionStep(id="stop", step_type="stop_on_fail"),
            IndustrialActionStep(
                id="emit",
                step_type="emit_result",
                params={"result_key": "industrial_result"},
            ),
        ],
    )


def _vector_plan(
    plan_id: str,
    *,
    units: str,
    spatial: SpatialContract | None = None,
) -> IndustrialCvPlan:
    return _plan(
        plan_id,
        [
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
                id="export",
                step_type="export_vector",
                params={"format": "svg", "units": units},
            ),
        ],
        spatial=spatial,
    )


def test_terminal_steps_are_shared_with_general_image_processing() -> None:
    for step_type in ("stop_on_fail", "export_vector"):
        assert get_method_by_step_type(
            step_type,
            cv_mode=AppMode.GENERAL,
        ) is not None
        assert get_method_by_step_type(
            step_type,
            cv_mode=AppMode.INDUSTRIAL,
        ) is not None


def test_stop_on_fail_pass_continues_to_emit_result() -> None:
    scene = _reference_scene()
    plan = _stop_plan("stop-pass", changed=False)
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames(
            {"current": scene, "golden": scene.copy()}
        ),
    ).run

    steps = run.traces[0]["steps"]
    assert run.status == "completed"
    assert [step["type"] for step in steps] == [
        "reference_diff",
        "stop_on_fail",
        "emit_result",
    ]
    assert steps[1]["stop_pipeline"] is False
    assert steps[1]["stop_reason"] == ""
    artifact = run.outputs["stop-pass-action"]["artifacts"][
        "industrial_result"
    ]
    assert artifact["decisions"][-1]["passed"] is True


def test_stop_on_fail_fail_stops_before_emit_result() -> None:
    golden = _reference_scene()
    current = golden.copy()
    current[20:28, 24:36] = (0, 0, 255)
    plan = _stop_plan("stop-fail", changed=True)
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames(
            {"current": current, "golden": golden}
        ),
    ).run

    steps = run.traces[0]["steps"]
    assert run.status == "decision_failed"
    assert [step["type"] for step in steps] == [
        "reference_diff",
        "stop_on_fail",
    ]
    assert steps[1]["stop_pipeline"] is True
    assert steps[1]["stop_reason"] == "decision_failed"
    assert run.outputs["stop-fail-action"]["artifacts"] == {}


def test_stop_on_fail_requires_decisions_and_stops_pipeline() -> None:
    plan = _plan(
        "stop-missing",
        [
            # Metrics alone do not prove that an Industrial decision exists.
            IndustrialActionStep(id="measure", step_type="measure_distance"),
            IndustrialActionStep(id="stop", step_type="stop_on_fail"),
            IndustrialActionStep(id="emit", step_type="emit_result"),
        ],
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _reference_scene()}),
    ).run

    assert run.status == "failed"
    assert run.diagnostics[0].code == "industrial_decision_required"
    assert [step["type"] for step in run.traces[0]["steps"]] == [
        "measure_distance", "stop_on_fail",
    ]
    assert run.traces[0]["steps"][-1]["stop_pipeline"] is True
    assert run.traces[0]["steps"][-1]["stop_reason"] == "decision_missing"


def test_export_vector_side_effect_guard_and_svg_artifact() -> None:
    plan = _vector_plan("vector-px", units="px")
    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)
    assert exc_info.value.diagnostics[0].code == "side_effect_not_allowed"

    assert validate_industrial_plan(
        plan,
        allow_side_effect_steps=True,
    ) == ()
    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _square_image()}),
    ).run

    artifact = run.outputs["vector-px-action"]["artifacts"]["vector_export"]
    metadata = run.outputs["vector-px-action"]["data"]["industrial"][
        "artifacts"
    ][0]
    assert run.status == "completed"
    assert artifact["artifact_role"] == "industrial_vector_export"
    assert artifact["format"] == "svg"
    assert artifact["media_type"] == "image/svg+xml"
    assert artifact["units"] == "px"
    assert artifact["contour_count"] == 1
    assert "<path" in artifact["content"]
    assert metadata["run_id"] == run.run_id
    assert metadata["contour_count"] == 1


def test_export_vector_mm_uses_spatial_contract() -> None:
    plan = _vector_plan(
        "vector-mm",
        units="mm",
        spatial=SpatialContract(mm_per_pixel=0.1),
    )
    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _square_image()}),
    ).run

    artifact = run.outputs["vector-mm-action"]["artifacts"]["vector_export"]
    assert run.status == "completed"
    assert artifact["units"] == "mm"
    assert artifact["transform_ref"] == "mm_per_pixel"
    assert artifact["width"] == pytest.approx(9.9)
    assert artifact["height"] == pytest.approx(9.9)


def test_export_vector_mm_requires_spatial_contract() -> None:
    plan = _vector_plan("vector-mm-missing", units="mm")

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan, allow_side_effect_steps=True)

    codes = {item.code for item in exc_info.value.diagnostics}
    assert "missing_world_transform" in codes


def test_export_vector_requires_contours() -> None:
    plan = _plan(
        "vector-empty",
        [
            IndustrialActionStep(
                id="export",
                step_type="export_vector",
                params={"units": "px"},
            )
        ],
    )
    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _square_image()}),
    ).run

    assert run.status == "failed"
    assert run.diagnostics[0].code == "incompatible_step"
    assert run.diagnostics[0].details["issues"]["export"] == ["Missing inputs: contours"]
    assert run.traces[0]["steps"] == []


def test_export_vector_artifact_is_persisted_by_run_store(tmp_path) -> None:
    plan = _vector_plan("vector-store", units="px")
    result = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _square_image()}),
        run_id="run-vector-store",
    )
    store = IndustrialCvRunStore.at(tmp_path, session_id="session-vector")

    stored = store.persist(result)
    run_payload = store.list_runs()[0]
    artifact = run_payload["outputs"]["vector-store-action"]["artifacts"][
        "vector_export"
    ]

    assert stored.run_ref.endswith("run.json")
    assert artifact["artifact_role"] == "industrial_vector_export"
    assert artifact["run_id"] == "run-vector-store"
    assert artifact["content"].startswith("<?xml")
