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
from screen_selector.cv.methods.core.registry import get_method_by_step_type


def _square_image(size: int = 100) -> np.ndarray:
    image = np.zeros((size + 20, size + 20, 3), dtype=np.uint8)
    cv2.rectangle(image, (10, 10), (10 + size - 1, 10 + size - 1), (255, 255, 255), -1)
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
                action_type="gcode_export_test",
                source_ref="current",
                steps=tuple(steps),
            ),
        ),
    )


def _gcode_plan(
    plan_id: str,
    *,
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
                step_type="export_gcode_basic",
                params={
                    "units": "mm",
                    "safe_z": 5.0,
                    "cut_z": -1.0,
                    "feed_rate": 300.0,
                    "spindle": False,
                },
            ),
        ],
        spatial=spatial,
    )


def test_export_gcode_basic_is_registered_only_in_industrial_mode() -> None:
    assert get_method_by_step_type("export_gcode_basic", cv_mode=AppMode.GENERAL) is None
    assert get_method_by_step_type(
        "export_gcode_basic",
        cv_mode=AppMode.INDUSTRIAL,
    ) is not None


def test_export_gcode_basic_requires_side_effect_gate() -> None:
    plan = _gcode_plan(
        "gcode-gate",
        spatial=SpatialContract(mm_per_pixel=0.1),
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert "side_effect_not_allowed" in {item.code for item in exc_info.value.diagnostics}


def test_export_gcode_basic_requires_world_transform_for_mm_units() -> None:
    plan = _gcode_plan("gcode-missing-spatial")

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan, allow_side_effect_steps=True)

    assert "missing_world_transform" in {item.code for item in exc_info.value.diagnostics}


def test_export_gcode_basic_requires_contours() -> None:
    plan = _plan(
        "gcode-empty",
        [
            IndustrialActionStep(
                id="export",
                step_type="export_gcode_basic",
                params={
                    "units": "mm",
                    "safe_z": 5.0,
                    "cut_z": -1.0,
                    "feed_rate": 300.0,
                    "spindle": False,
                },
            ),
        ],
        spatial=SpatialContract(mm_per_pixel=0.1),
    )

    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _square_image()}),
    ).run

    assert run.status == "failed"
    assert run.diagnostics[0].code == "incompatible_step"


def test_export_gcode_basic_emits_basic_rs274_gcode_artifact() -> None:
    plan = _gcode_plan(
        "gcode-mm",
        spatial=SpatialContract(mm_per_pixel=0.1),
    )
    run = IndustrialCvPlanRunner(
        IndustrialCvPlanRunnerConfig(allow_side_effect_steps=True)
    ).run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _square_image()}),
    ).run

    artifacts = run.outputs["gcode-mm-action"]["artifacts"]
    artifact = next(iter(artifacts.values()))
    content = str(artifact.get("content") or "")
    warnings = [str(item) for item in artifact.get("warnings") or []]

    assert run.status == "completed"
    assert artifact["format"] == "gcode"
    assert artifact["dialect"] == "basic_rs274"
    assert artifact["units"] == "mm"
    assert artifact["dry_run"] is True
    assert warnings
    assert "basic_rs274_dry_run_only" in warnings
    assert "G21" in content
    assert "G90" in content
    assert "G0" in content
    assert "G1" in content
