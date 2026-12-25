"""An empty contour result is a valid count, not a missing pipeline input."""

from __future__ import annotations

from copy import deepcopy

import numpy as np
import pytest

from screen_selector.cv.methods import CVResultStatus, get_method_by_step_type


def _method(step_type):
    method = get_method_by_step_type(step_type, cv_mode="industrial")
    assert method is not None
    return method


@pytest.mark.parametrize("prior_measurement", [False, True])
def test_empty_all_reports_zero_without_erasing_other_evidence(prior_measurement):
    image = np.zeros((12, 16, 3), dtype=np.uint8)
    found = _method("find_contours").run_as_step(
        image, {}, {"mask": np.zeros(image.shape[:2], dtype=np.uint8)}
    )
    assert found.contours == []
    prior = [{"measurement_id": "distance_001", "kind": "distance"}] if prior_measurement else []
    state = {"contours": found.contours, "data": {"industrial": {
        "source": {"source_ref": "frame"}, "measurements": prior,
    }}}
    before = deepcopy(state)

    result = _method("measure_contour").run_as_step(
        image, {"selection_policy": "all", "units": "px"}, state
    )

    assert result.status == CVResultStatus.OK
    assert result.issues == ()
    assert result.metrics == {
        "industrial.measure_contour.count": 0,
        "industrial.measure_contour.units": "px",
    }
    assert result.data["industrial"] == before["data"]["industrial"]
    assert result.data["industrial"]["measurements"] is not prior
    assert result.preserve_derived_payloads is True
    assert state == before


@pytest.mark.parametrize(
    ("state", "params", "code"),
    [
        ({}, {"selection_policy": "all"}, "industrial_contours_required"),
        ({"contours": None}, {"selection_policy": "all"}, "industrial_contours_required"),
        ({"contours": []}, {}, "industrial_contours_required"),
        ({"contours": []}, {"selection_policy": "single"}, "industrial_contours_required"),
        ({"contours": []}, {"selection_policy": "largest"}, "industrial_contours_required"),
        ({"contours": []}, {"selection_policy": "unknown"}, "industrial_contours_required"),
        ({"contours": []}, {"selection_policy": "all", "units": "bad"}, "invalid_action_contract"),
        ({"contours": []}, {"selection_policy": "all", "units": "mm"}, "missing_world_transform"),
    ],
)
def test_empty_count_does_not_relax_input_selection_or_units(state, params, code):
    before = deepcopy(state)
    result = _method("measure_contour").run_as_step(
        np.zeros((12, 16, 3), dtype=np.uint8), params, state
    )
    assert result.status == CVResultStatus.USER_CONFIG_ERROR
    assert [issue.code for issue in result.issues] == [code]
    assert state == before


@pytest.mark.parametrize("empty_case", ["blank", "outside_roi", "filtered"])
def test_count_parts_can_follow_nonempty_run_with_zero_candidates(empty_case):
    # Real preset/request/runner/mapper; no GUI, registry replacement or bypass.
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

    plan = build_industrial_preset(IndustrialPresetRequest(
        preset_id="count_parts", plan_id="count-empty", action_id="count",
        source_ref="frame", roi={"space": "image_px", "x": 10, "y": 8, "w": 50, "h": 40},
        params={"find_contours": {"area_min": 50.0 if empty_case == "filtered" else 1.0}},
    ))
    first_image = np.zeros((64, 80, 3), dtype=np.uint8)
    first_image[14:26, 16:28] = 255
    first = execute_industrial_run_request(IndustrialRunRequest(
        plan, IndustrialInputBundle.from_frames({"frame": first_image}), "with-part"
    ))
    assert first.result.run.status == "completed", first.result.run.diagnostics
    assert len(map_industrial_run_to_markup_refs(first.result.run).refs) == 1
    first_before = deepcopy(first.run_payload)

    image = np.zeros_like(first_image)
    if empty_case == "outside_roi":
        image[1:7, 1:7] = 255
    elif empty_case == "filtered":
        image[14:20, 16:22] = 255
    inputs = IndustrialInputBundle.from_frames({"frame": image})
    execution = execute_industrial_run_request(IndustrialRunRequest(plan, inputs, "no-parts"))

    run = execution.result.run
    assert run.status == "completed", run.diagnostics
    assert run.diagnostics == ()
    output = run.outputs["count"]
    assert output["source"] == inputs.frames[0].provenance()
    assert output["metrics"]["find_contours.industrial.find_contours.count"] == 0
    assert output["metrics"]["measure_contour.industrial.measure_contour.count"] == 0
    assert output["data"]["industrial"]["measurements"] == []
    assert output["artifacts"]["industrial_result"]["measurements"] == []
    assert map_industrial_run_to_markup_refs(run).refs == ()
    assert first.run_payload == first_before
    assert execution.stored_run is None
