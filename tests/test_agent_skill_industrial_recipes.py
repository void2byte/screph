"""Executable recipe evidence; photographic inputs with controlled synthetic oracles.

These cases qualify algorithms and recipe persistence, not factory inspection.
"""
from __future__ import annotations

import json

import cv2
import numpy as np
import pytest

from screen_selector.cv.demo_images import get_demo_image, load_demo_image_bgr
from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.coordinates import SpatialContract
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner
from screen_selector.cv.industrial.execution_recipe import industrial_codegen_recipe_ir
from screen_selector.cv.industrial.planning.presets import IndustrialPresetRequest, build_industrial_preset
from screen_selector.cv.industrial.planning.validator import IndustrialPlanValidationError, validate_industrial_plan
from screen_selector.cv.industrial.store import IndustrialCvRunStore
from screen_selector.cv.industrial.steps.primitives import NormalizeLightingStep
from vision.cv_algorithms.registration import register_image_2d


def _run(image, steps, *, reference=None, spatial=None):
    plan = IndustrialCvPlan(
        plan_id="recipe-evaluation",
        spatial=spatial or SpatialContract(),
        actions=(IndustrialAction(
            action_id="inspection", action_type=steps[-1][0], source_ref="current",
            steps=tuple(IndustrialActionStep(str(i), kind, params) for i, (kind, params) in enumerate(steps)),
        ),),
    )
    frames = {"current": image}
    if reference is not None:
        frames["golden"] = reference
    return IndustrialCvPlanRunner().run_plan(plan, IndustrialInputBundle.from_frames(frames))


def _data(execution):
    return execution.run.outputs["inspection"]["data"]["industrial"]


def _report(recipe, **metrics):
    print(json.dumps({"recipe": recipe, **metrics}, sort_keys=True))


def _photo_background():
    # Range compression makes synthetic shapes independently separable.
    photo = load_demo_image_bgr("camera")[160:288, 160:288]
    return (photo.astype(np.uint16) * 80 // 255).astype(np.uint8)


@pytest.mark.parametrize("bridge, expected", [(False, 3), (True, 2)])
def test_part_counting_photo_derived_oracle_and_touching_failure(bridge, expected):
    image = _photo_background()
    image[12:28, 12:32] = 255
    image[12:28, 52:72] = 255
    image[68:84, 22:42] = 255
    if bridge:
        image[19:21, 32:52] = 255
    execution = _run(image, [
        ("threshold_mask", {"method": "fixed", "threshold": 220}),
        ("connected_components", {"connectivity": 8, "area_min": 100, "area_max": 1000}),
    ])
    rows = _data(execution)["components"]
    assert execution.run.status == "completed"
    assert len(rows) == expected
    assert sum(row["area_px2"] for row in rows) == (1000 if bridge else 960)
    if not bridge:
        assert sorted((row["bbox"]["x"], row["bbox"]["y"]) for row in rows) == [(12, 12), (22, 68), (52, 12)]
    _report("part-counting", input_kind="photographic-input-derived/synthetic", bridge=bridge,
            actual=len(rows), oracle=expected, part_semantic_count=3)


@pytest.mark.parametrize("ambiguous", [False, True])
def test_dimensional_inspection_rotated_rect_and_ambiguity(ambiguous):
    image = _photo_background()
    corners = np.int32(np.round(cv2.boxPoints(((64, 64), (54, 26), 30))))
    cv2.fillPoly(image, [corners], (255, 255, 255))
    if ambiguous:
        image[5:15, 5:15] = 255
    execution = _run(image, [
        ("threshold_mask", {"method": "fixed", "threshold": 220}),
        ("find_contours", {"area_min": 10}),
        ("measure_rotated_rect", {"selection_policy": "single", "units": "mm"}),
    ], spatial=SpatialContract(mm_per_pixel=0.25))
    if ambiguous:
        assert execution.run.status == "failed"
        assert execution.run.diagnostics[0].code == "ambiguous_contour_selection"
        _report("dimensional-inspection", ambiguous=True, issue="ambiguous_contour_selection")
        return
    row = _data(execution)["measurements"][0]
    sides = sorted([row["width_px"], row["height_px"]])
    np.testing.assert_allclose(sides, [26, 54], atol=2.5)
    assert row["width_mm"] == pytest.approx(row["width_px"] * .25)
    assert row["height_mm"] == pytest.approx(row["height_px"] * .25)
    assert abs(row["angle_deg"] - 30) <= 5
    _report("dimensional-inspection", sides_px=sides, sides_mm=sorted([row["width_mm"], row["height_mm"]]),
            angle_deg=row["angle_deg"], oracle_sides_px=[26, 54], oracle_angle_deg=30)


@pytest.mark.parametrize("changed", [False, True])
def test_reference_defects_real_photo_exact_induced_geometry(changed):
    golden = load_demo_image_bgr("camera")
    current = golden.copy()
    if changed:
        current[210:222, 200:220] = (current[210:222, 200:220].astype(np.uint16) + 128).astype(np.uint8)
    execution = _run(current, [("reference_diff", {
        "reference_ref": "golden", "alignment": "none", "diff_threshold": 24,
        "max_changed_area_px2": 0,
    })], reference=golden)
    evidence = _data(execution)["reference_diff"]
    assert evidence["changed_area_px2"] == (240 if changed else 0)
    assert evidence["passed"] is (not changed)
    assert execution.run.status == ("decision_failed" if changed else "completed")
    if changed:
        assert evidence["changed_bbox"] == {"x": 200, "y": 210, "width": 20, "height": 12}
    assert evidence["reference_hash"]
    _report("reference-defects", changed=changed, changed_area_px2=evidence["changed_area_px2"],
            bbox=evidence["changed_bbox"], input_kind="real-photo plus induced defect" if changed else "real-photo")


def test_reference_registration_photo_translation_direction_and_low_texture():
    golden = load_demo_image_bgr("camera")
    current = cv2.warpAffine(golden, np.float32([[1, 0, 5], [0, 1, -3]]), (512, 512), flags=cv2.INTER_NEAREST)
    result = register_image_2d(current, golden, min_correlation=.95, min_overlap_ratio=.95,
                               max_translation_px=10, epsilon=1e-6)
    assert result.valid, result.issue_code
    assert result.transform.direction == "source_to_target"
    translation = result.transform.normalized_matrix()[:2, 2]
    np.testing.assert_allclose(translation, [-5, 3], atol=.35)
    uniform = np.full_like(golden, 128)
    rejected = register_image_2d(uniform, uniform)
    assert not rejected.valid
    assert rejected.issue_code == "registration_low_texture"
    _report("reference-registration", translation=translation.tolist(), correlation=result.correlation,
            overlap=result.overlap_ratio, low_texture_issue=rejected.issue_code)


@pytest.mark.parametrize("present", [True, False])
def test_template_presence_real_photo_crop_and_absence(present):
    photo = load_demo_image_bgr("camera")
    template = photo[160:210, 230:280].copy()
    image = photo if present else np.zeros_like(photo)
    execution = _run(image, [("template_match", {
        "reference_ref": "golden", "method": "ccoeff_normed", "threshold": .99, "max_results": 5,
    })], reference=template)
    rows = _data(execution)["template_matches"]
    if present:
        assert len(rows) == 1
        assert rows[0]["bbox"] == [230, 160, 280, 210]
        assert rows[0]["score"] >= .99
    else:
        assert rows == []
        assert execution.run.outputs["inspection"]["status"] == "ok_empty"
    _report("template-presence", present=present, count=len(rows), best_score=_data(execution)["template_match"]["best_score"])


@pytest.mark.parametrize("nominal, passes", [(10.0, True), (12.0, False)])
def test_calibrated_circle_tolerance_photo_derived(nominal, passes):
    image = _photo_background()
    cv2.circle(image, (64, 64), 20, (255, 255, 255), -1)
    execution = _run(image, [
        ("threshold_mask", {"method": "fixed", "threshold": 220}),
        ("find_contours", {"area_min": 100}),
        ("measure_circle", {"units": "mm", "selection_policy": "single"}),
        ("check_tolerance", {"measurement": "diameter", "units": "mm", "nominal": nominal,
                             "tolerance_minus": .2, "tolerance_plus": .3}),
    ], spatial=SpatialContract(mm_per_pixel=.25))
    row = _data(execution)["measurements"][0]
    decision = _data(execution)["decisions"][0]
    assert row["diameter_mm"] == pytest.approx(10, abs=.1)
    assert decision["passed"] is passes
    assert decision["lower_bound"] == pytest.approx(nominal - .2)
    assert decision["upper_bound"] == pytest.approx(nominal + .3)
    _report("calibration-tolerances", diameter_mm=row["diameter_mm"], nominal=nominal, passed=passes)


@pytest.mark.parametrize("kind", ["gray", "bgr", "constant_color", "varying_alpha"])
def test_template_constant_reference_is_not_presence_evidence(kind):
    photo = load_demo_image_bgr("camera")
    if kind == "gray":
        constant = np.full((50, 50), 128, dtype=np.uint8)
    elif kind == "varying_alpha":
        constant = np.full((50, 50, 4), 128, dtype=np.uint8)
        constant[:, :, 3] = np.arange(50, dtype=np.uint8)[None, :]
    else:
        constant = np.full((50, 50, 3), 128, dtype=np.uint8)
        if kind == "constant_color":
            constant[:] = (20, 100, 230)
    execution = _run(photo, [("template_match", {
        "reference_ref": "golden", "method": "ccoeff_normed", "threshold": .99, "max_results": 5,
    })], reference=constant)
    assert execution.run.status == "failed"
    output = execution.run.outputs["inspection"]
    assert output["status"] == "user_config_error"
    assert execution.run.diagnostics[0].code == "invalid_action_contract"
    assert "spatial variation" in execution.run.diagnostics[0].message
    assert not output.get("data", {}).get("industrial", {}).get("template_matches")
    _report("template-presence", constant_template=kind, issue="invalid_action_contract",
            acceptance="owner-rejected-before-matching")


@pytest.mark.parametrize("method", ["ccorr_normed", "sqdiff_normed"])
def test_template_other_metrics_allow_black_reference(method):
    execution = _run(load_demo_image_bgr("camera"), [("template_match", {
        "reference_ref": "golden", "method": method, "threshold": .99, "max_results": 5,
    })], reference=np.zeros((50, 50, 3), dtype=np.uint8))
    assert execution.run.status == "completed"
    assert execution.run.diagnostics == ()
    assert execution.run.outputs["inspection"]["status"] in {"ok", "ok_empty"}
    _report("template-presence", black_reference=True, method=method, config_accepted=True)


def test_template_ccoeff_exact_guard_preserves_nonzero_spatial_variation():
    template = np.full((50, 50, 3), 128, dtype=np.uint8)
    template[0, 0, 0] = 129
    execution = _run(load_demo_image_bgr("camera"), [("template_match", {
        "reference_ref": "golden", "method": "ccoeff_normed", "threshold": .99, "max_results": 5,
    })], reference=template)
    assert execution.run.status == "completed"
    assert execution.run.diagnostics == ()
    _report("template-presence", exact_nonzero_variation=True, config_accepted=True)


def test_calibration_missing_scale_rejects_mm_plan():
    plan = IndustrialCvPlan(plan_id="missing-scale", actions=(IndustrialAction(
        action_id="distance", action_type="measure_distance", source_ref="current",
        steps=(IndustrialActionStep("distance", "measure_distance", {"units": "mm", "x1": 0, "y1": 0, "x2": 3, "y2": 4}),),
    ),))
    with pytest.raises(IndustrialPlanValidationError) as caught:
        validate_industrial_plan(plan)
    assert "missing_world_transform" in {row.code for row in caught.value.diagnostics}
    _report("calibration-tolerances", missing_scale_issue="missing_world_transform")


def test_inspection_program_recipe_freeze_and_persisted_ir(tmp_path):
    photo = load_demo_image_bgr("camera")
    plan = build_industrial_preset(IndustrialPresetRequest(
        preset_id="registered_reference_check", plan_id="program-input", action_id="inspection", source_ref="current",
        reference_ref="golden", roi={"space": "image_px", "x": 0, "y": 0, "w": 512, "h": 512},
        params={"reference_diff": {"diff_threshold": 24, "max_changed_area_px2": 100}},
    ))
    golden = NormalizeLightingStep().run_as_step(photo, {"method": "clahe", "clip_limit": 2., "tile_grid_size": 8}, {}).image
    execution = IndustrialCvPlanRunner().run_plan(plan, IndustrialInputBundle.from_frames({"current": photo, "golden": golden}))
    assert execution.run.status == "completed"
    recipe = execution.run.execution_recipes["inspection"]
    ir = industrial_codegen_recipe_ir(execution.run.to_dict(), action_id="inspection")
    assert [step.method_key for step in ir.nodes[-1].steps] == ["roi_extract", "normalize_lighting", "align_reference_ecc", "reference_diff", "connected_components", "stop_on_fail", "emit_result"]
    assert ir.recipe_hash == recipe["recipe_hash"]
    plan.actions[0].steps[3].params["diff_threshold"] = 200
    assert ir.nodes[-1].steps[3].params["diff_threshold"] == 24
    stored = IndustrialCvRunStore.at(tmp_path, session_id="recipe-evaluation").persist(execution)
    payload = json.loads((tmp_path / stored.run_ref).read_text(encoding="utf-8"))
    reread = industrial_codegen_recipe_ir(payload, action_id="inspection")
    assert reread.recipe_hash == ir.recipe_hash
    assert reread.nodes[-1].steps[3].resources[0]["content_hash"] == ir.nodes[-1].steps[3].resources[0]["content_hash"]
    provenance = get_demo_image("camera").provenance()
    assert provenance["sha256"] == "b0793d2adda0fa6ae899c03989482bff9a42d3d5690fc7e3648f2795d730c23a"
    _report("inspection-program", frozen_threshold=24, persisted_hash_matches=True, source_sha256=provenance["sha256"])


def test_inspection_program_plain_reference_preset_has_no_codegen_recipe():
    photo = load_demo_image_bgr("camera")
    execution = _run(photo, [("reference_diff", {"reference_ref": "golden", "diff_threshold": 24})], reference=photo.copy())
    assert execution.run.status == "completed"
    assert execution.run.execution_recipes == {}
    with pytest.raises(ValueError, match="no execution recipe"):
        industrial_codegen_recipe_ir(execution.run.to_dict(), action_id="inspection")
    _report("inspection-program", missing_recipe_rejected=True)
