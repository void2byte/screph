from __future__ import annotations

import cv2
import numpy as np
import pytest

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.planning.validator import (
    IndustrialPlanValidationError,
    validate_industrial_plan,
)
from screen_selector.cv.methods.core.registry import get_method_by_step_type
from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry


def _reference_scene() -> np.ndarray:
    image = np.zeros((96, 128, 3), dtype=np.uint8)
    image[10:34, 8:40] = (255, 255, 255)
    image[48:70, 70:112] = (160, 160, 160)
    cv2.circle(image, (98, 22), 8, (30, 30, 30), -1)
    cv2.line(image, (14, 82), (118, 16), (70, 70, 70), 2)
    return image


def _changed_scene() -> np.ndarray:
    image = _reference_scene().copy()
    image[54:66, 78:98] = (0, 0, 255)
    return image


def _shifted_scene(dx: int, dy: int) -> np.ndarray:
    image = _reference_scene()
    matrix = np.float32([[1.0, 0.0, float(dx)], [0.0, 1.0, float(dy)]])
    return cv2.warpAffine(
        image,
        matrix,
        (image.shape[1], image.shape[0]),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )


def _template_patch() -> np.ndarray:
    patch = np.zeros((18, 24, 3), dtype=np.uint8)
    patch[:] = (20, 20, 20)
    cv2.rectangle(patch, (1, 2), (22, 15), (240, 240, 240), -1)
    cv2.rectangle(patch, (3, 4), (20, 13), (80, 80, 80), 1)
    cv2.line(patch, (4, 12), (18, 5), (0, 0, 0), 2)
    cv2.circle(patch, (17, 8), 2, (255, 255, 255), -1)
    return patch


def _template_scene() -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    source = np.zeros((96, 144, 3), dtype=np.uint8)
    source[:] = (14, 14, 14)
    source[12:30, 16:40] = (30, 30, 30)
    source[52:80, 92:124] = (50, 50, 50)
    template = _template_patch()
    x, y = 58, 34
    source[y : y + template.shape[0], x : x + template.shape[1]] = template
    return source, template, (x, y)


def _make_plan(
    *,
    step_type: str,
    params: dict[str, object],
    action_id: str,
    plan_id: str,
) -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id=plan_id,
        actions=[
            IndustrialAction(
                action_id=action_id,
                action_type=step_type,
                source_ref="current",
                steps=[
                    IndustrialActionStep(
                        id=f"{step_type}-step",
                        step_type=step_type,
                        params=dict(params),
                    )
                ],
            )
        ],
    )


def _run_reference_step(
    *,
    step_type: str,
    params: dict[str, object],
    current: np.ndarray,
    golden: np.ndarray,
    action_id: str,
) -> tuple[IndustrialCvPlanRunner, IndustrialCvPlan, object]:
    plan = _make_plan(
        step_type=step_type,
        params=params,
        action_id=action_id,
        plan_id=f"plan-{step_type}",
    )
    inputs = IndustrialInputBundle.from_frames(
        {
            "current": current,
            "golden": golden,
        }
    )
    result = IndustrialCvPlanRunner().run_plan(plan, inputs).run
    return IndustrialCvPlanRunner(), plan, result


def _output_industrial_payload(run, action_id: str) -> dict[str, object]:
    return dict(run.outputs[action_id]["data"]["industrial"])


def test_reference_diff_is_projected_into_general_from_industrial_mode() -> None:
    general_method = get_method_by_step_type("reference_diff", cv_mode=AppMode.GENERAL)
    industrial_method = get_method_by_step_type(
        "reference_diff",
        cv_mode=AppMode.INDUSTRIAL,
    )
    assert industrial_method is not None

    general_defs = get_step_definitions_from_registry(cv_mode=AppMode.GENERAL)
    industrial_defs = get_step_definitions_from_registry(cv_mode=AppMode.INDUSTRIAL)

    assert general_method is industrial_method
    assert get_method_by_step_type("reference_diff", cv_mode=AppMode.GUI_AUTOMATION) is None
    assert "reference_diff" in general_defs
    assert "reference_diff" in industrial_defs


def test_template_match_uses_distinct_mode_scoped_implementations() -> None:
    general_method = get_method_by_step_type(
        "template_match",
        cv_mode=AppMode.GENERAL,
    )
    industrial_method = get_method_by_step_type(
        "template_match",
        cv_mode=AppMode.INDUSTRIAL,
    )

    assert general_method is not None
    assert industrial_method is not None
    assert type(general_method) is not type(industrial_method)
    assert general_method.category == "gui"
    assert industrial_method.category == "industrial"


def test_reference_diff_reports_zero_change_for_identical_uint8_images() -> None:
    current = _reference_scene()
    golden = current.copy()
    plan = _make_plan(
        step_type="reference_diff",
        params={
            "reference_ref": "golden",
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 1,
        },
        action_id="ia-reference-diff",
        plan_id="plan-reference-diff-identical",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": current, "golden": golden}),
    ).run

    industrial = _output_industrial_payload(run, "ia-reference-diff")

    assert run.status == "completed"
    assert run.diagnostics == ()
    assert run.traces[0]["source"]["source_ref"] == "current"
    assert run.traces[0]["references"][0]["source_ref"] == "golden"
    assert {item["source_ref"] for item in run.inputs} == {"current", "golden"}
    assert run.traces[0]["steps"][0]["type"] == "reference_diff"
    assert run.traces[0]["steps"][0]["status"] == "ok"
    assert run.outputs["ia-reference-diff"]["status"] == "ok"
    reference_diff = industrial["reference_diff"]
    assert reference_diff["reference_ref"] == "golden"
    assert reference_diff["changed_area_px2"] == 0
    assert reference_diff["passed"] is True
    assert industrial["decisions"][-1]["passed"] is True
    assert "_industrial_runtime_resources" not in run.outputs[
        "ia-reference-diff"
    ]["data"]


def test_reference_step_requires_reference_ref_during_plan_validation() -> None:
    plan = _make_plan(
        step_type="reference_diff",
        params={"alignment": "none"},
        action_id="ia-reference-validation",
        plan_id="plan-reference-validation",
    )

    with pytest.raises(IndustrialPlanValidationError) as exc_info:
        validate_industrial_plan(plan)

    assert exc_info.value.diagnostics[0].code == "reference_missing"


def test_reference_diff_reports_changed_bbox_and_failed_decision_when_threshold_is_tight() -> None:
    golden = _reference_scene()
    current = _changed_scene()
    changed_area_px2 = int(np.count_nonzero(cv2.absdiff(current, golden).any(axis=2)))
    plan = _make_plan(
        step_type="reference_diff",
        params={
            "reference_ref": "golden",
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": changed_area_px2 - 1,
        },
        action_id="ia-reference-diff-fail",
        plan_id="plan-reference-diff-changed",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": current, "golden": golden}),
    ).run

    industrial = _output_industrial_payload(run, "ia-reference-diff-fail")

    assert run.status == "decision_failed"
    assert run.diagnostics == ()
    assert run.traces[0]["steps"][0]["status"] == "ok"
    reference_diff = industrial["reference_diff"]
    assert reference_diff["reference_ref"] == "golden"
    assert reference_diff["changed_area_px2"] == changed_area_px2
    assert reference_diff["changed_bbox"] == {
        "x": 78,
        "y": 54,
        "width": 20,
        "height": 12,
    }
    assert industrial["decisions"][-1]["passed"] is False


def test_reference_diff_missing_reference_reports_reference_missing() -> None:
    plan = _make_plan(
        step_type="reference_diff",
        params={
            "reference_ref": "golden",
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 1,
        },
        action_id="ia-reference-diff-missing",
        plan_id="plan-reference-diff-missing",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": _reference_scene()}),
    ).run

    assert run.status == "failed"
    assert run.traces[0]["steps"][0]["status"] == "user_config_error"
    assert run.traces[0]["steps"][0]["issues"][0]["code"] == "reference_missing"
    assert run.diagnostics[0].code == "reference_missing"
    assert run.outputs["ia-reference-diff-missing"]["status"] == "user_config_error"


def test_reference_diff_alignment_none_rejects_reference_space_mismatch() -> None:
    plan = _make_plan(
        step_type="reference_diff",
        params={
            "reference_ref": "golden",
            "alignment": "none",
            "diff_threshold": 24,
            "max_changed_area_px2": 1,
        },
        action_id="ia-reference-diff-mismatch",
        plan_id="plan-reference-diff-mismatch",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames(
            {
                "current": _reference_scene(),
                "golden": np.zeros((72, 100, 3), dtype=np.uint8),
            }
        ),
    ).run

    assert run.status == "failed"
    assert run.traces[0]["steps"][0]["issues"][0]["code"] == "reference_space_mismatch"
    assert run.diagnostics[0].code == "reference_space_mismatch"


def test_reference_diff_translation_only_aligns_shifted_scene() -> None:
    golden = _reference_scene()
    current = _shifted_scene(dx=7, dy=5)
    plan = _make_plan(
        step_type="reference_diff",
        params={
            "reference_ref": "golden",
            "alignment": "translation_only",
            "diff_threshold": 24,
            "max_changed_area_px2": 8,
        },
        action_id="ia-reference-diff-shifted",
        plan_id="plan-reference-diff-shifted",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": current, "golden": golden}),
    ).run

    industrial = _output_industrial_payload(run, "ia-reference-diff-shifted")

    assert run.status == "completed"
    assert run.diagnostics == ()
    assert run.traces[0]["steps"][0]["status"] == "ok"
    reference_diff = industrial["reference_diff"]
    assert reference_diff["reference_ref"] == "golden"
    assert reference_diff["changed_area_px2"] <= 8
    assert reference_diff["passed"] is True
    np.testing.assert_allclose(
        (
            reference_diff["alignment_shift"]["x"],
            reference_diff["alignment_shift"]["y"],
        ),
        (7.0, 5.0),
        atol=0.1,
    )
    assert reference_diff["alignment_response"] > 0.9
    assert set(reference_diff) == {
        "reference_ref",
        "reference_hash",
        "alignment",
        "alignment_shift",
        "alignment_response",
        "diff_threshold",
        "changed_area_px2",
        "changed_ratio",
        "changed_component_count",
        "changed_bbox",
        "max_changed_area_px2",
        "passed",
    }


def test_template_match_finds_patterned_reference_inside_larger_image() -> None:
    source, template, (x, y) = _template_scene()
    plan = _make_plan(
        step_type="template_match",
        params={
            "reference_ref": "golden",
            "threshold": 0.95,
            "max_results": 3,
        },
        action_id="ia-template-match",
        plan_id="plan-template-match",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": source, "golden": template}),
    ).run

    industrial = _output_industrial_payload(run, "ia-template-match")

    assert run.status == "completed"
    assert run.diagnostics == ()
    assert run.traces[0]["steps"][0]["type"] == "template_match"
    assert run.traces[0]["steps"][0]["status"] == "ok"
    assert run.outputs["ia-template-match"]["status"] == "ok"
    match = industrial["template_matches"][0]
    assert match["bbox"] == [
        x,
        y,
        x + template.shape[1],
        y + template.shape[0],
    ]
    assert match["score"] >= 0.95
    assert match["reference_ref"] == "golden"


def test_template_match_missing_reference_reports_reference_missing() -> None:
    source, _template, _position = _template_scene()
    plan = _make_plan(
        step_type="template_match",
        params={
            "reference_ref": "golden",
            "threshold": 0.95,
            "max_results": 3,
        },
        action_id="ia-template-match-missing",
        plan_id="plan-template-match-missing",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": source}),
    ).run

    assert run.status == "failed"
    assert run.traces[0]["steps"][0]["issues"][0]["code"] == "reference_missing"
    assert run.diagnostics[0].code == "reference_missing"
    assert run.outputs["ia-template-match-missing"]["status"] == "user_config_error"


def test_template_match_rejects_reference_larger_than_source() -> None:
    source = np.zeros((36, 36, 3), dtype=np.uint8)
    source[8:24, 8:24] = (255, 255, 255)
    reference = np.zeros((48, 52, 3), dtype=np.uint8)
    reference[10:34, 14:38] = (255, 255, 255)
    plan = _make_plan(
        step_type="template_match",
        params={
            "reference_ref": "golden",
            "threshold": 0.95,
            "max_results": 3,
        },
        action_id="ia-template-match-mismatch",
        plan_id="plan-template-match-mismatch",
    )
    run = IndustrialCvPlanRunner().run_plan(
        plan,
        IndustrialInputBundle.from_frames({"current": source, "golden": reference}),
    ).run

    assert run.status == "failed"
    assert run.traces[0]["steps"][0]["issues"][0]["code"] == "reference_space_mismatch"
    assert run.diagnostics[0].code == "reference_space_mismatch"
