"""A selected zero threshold must reach the Industrial count-parts pipeline."""

from __future__ import annotations

from copy import deepcopy

import numpy as np
import pytest

from screen_selector.cv.methods import get_method_by_step_type


@pytest.mark.parametrize("invert", [False, True])
@pytest.mark.parametrize(
    ("override", "effective"),
    [({}, 127), ({"threshold": None}, 127), ({"threshold": 0}, 0),
     ({"threshold": 32}, 32), ({"threshold": 255}, 255)],
    ids=["omitted", "none", "zero", "positive", "upper-bound"],
)
def test_fixed_threshold_honors_zero_and_preserves_defaults(override, effective, invert):
    image = np.array([[0, 1, 31], [32, 127, 255]], dtype=np.uint8)
    before = image.copy()
    params = {"method": "fixed", "invert": invert, **override}
    params_before = deepcopy(params)

    method = get_method_by_step_type("threshold_mask", cv_mode="industrial")
    assert method is not None
    result = method.run_as_step(image, params, {})

    foreground = image <= effective if invert else image > effective
    expected = foreground.astype(np.uint8) * 255
    assert result.mask.dtype == np.uint8
    np.testing.assert_array_equal(result.mask, expected)
    assert result.metrics["industrial.threshold_mask.mask_pixels"] == int(foreground.sum())
    assert result.metrics["industrial.threshold_mask.method"] == "fixed"
    np.testing.assert_array_equal(image, before)
    assert params == params_before


@pytest.mark.parametrize("intensity", [1, 32, 255])
def test_count_parts_uses_zero_threshold_inside_selected_roi(intensity):
    # Project case: real preset, request, runner and mapper; no GUI or substitutes.
    from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
    from screen_selector.cv.industrial.domain.markup import map_industrial_run_to_markup_refs
    from screen_selector.cv.industrial.planning.presets import (
        IndustrialPresetRequest,
        build_industrial_preset,
    )
    from screen_selector.cv.industrial.run_service import (
        IndustrialRunRequest,
        execute_industrial_run_request,
    )

    image = np.zeros((64, 80, 3), dtype=np.uint8)
    image[1:7, 1:7] = 255  # A fourth object outside the inspection ROI.
    roi = {"space": "image_px", "x": 10, "y": 8, "w": 50, "h": 40}
    boxes = [(4, 4, 6, 6), (20, 10, 6, 6), (35, 25, 6, 6)]
    for x, y, width, height in boxes:
        image[8 + y:8 + y + height, 10 + x:10 + x + width] = intensity
    before = image.copy()
    inputs = IndustrialInputBundle.from_frames({"source": image})
    plan = build_industrial_preset(IndustrialPresetRequest(
        preset_id="count_parts", plan_id="count-zero", action_id="count",
        source_ref="source", roi=roi,
        params={"threshold_mask": {"threshold": 0}},
    ))
    plan_before = deepcopy(plan.to_dict())
    request = IndustrialRunRequest(plan, inputs, "count-zero-run")

    execution = execute_industrial_run_request(request)

    run = execution.result.run
    assert run.status == "completed", run.diagnostics
    assert run.diagnostics == ()
    output = run.outputs["count"]
    assert output["source"] == inputs.frames[0].provenance()
    assert output["metrics"]["threshold_mask.industrial.threshold_mask.mask_pixels"] == 108
    assert output["metrics"]["measure_contour.industrial.measure_contour.count"] == 3
    measurements = output["data"]["industrial"]["measurements"]
    assert len(measurements) == 3
    assert output["artifacts"]["industrial_result"]["measurements"] == measurements
    # Evidence stays in current (cropped) pixels; canonical apply is not tested.
    assert {row["space"] for row in measurements} == {"current_px"}
    actual_boxes = sorted(
        tuple(row["bbox_px"][key] for key in ("x", "y", "width", "height"))
        for row in measurements
    )
    assert actual_boxes == boxes
    package = map_industrial_run_to_markup_refs(run)
    assert len(package.refs) == 3
    assert {ref.type_id for ref in package.refs} == {"PART"}
    assert {ref.action_id for ref in package.refs} == {"count"}
    assert {ref.run_id for ref in package.refs} == {"count-zero-run"}
    assert len({ref.markup_candidate_id for ref in package.refs}) == 3
    assert plan.to_dict() == plan_before
    np.testing.assert_array_equal(image, before)
    assert execution.stored_run is None
