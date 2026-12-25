"""Template matches keep their place when they become markup candidates."""
from __future__ import annotations

import numpy as np

from screen_selector.cv.industrial.domain.actions import IndustrialAction, IndustrialActionStep
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.markup import (
    _template_match_geometry,
    map_industrial_run_to_markup_refs,
)
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.execution.runner import IndustrialCvPlanRunner

_SOURCE = np.random.default_rng(7).integers(0, 256, (80, 120, 3), dtype=np.uint8)
_GOLDEN = _SOURCE[30:46, 50:74].copy()
_EXPECTED = {"x": 50.0, "y": 30.0, "width": 24.0, "height": 16.0}


def _run(*steps, image=_SOURCE):
    plan = IndustrialCvPlan(plan_id="template_markup", actions=(IndustrialAction(
        action_id="inspection", action_type="template_match", source_ref="current",
        steps=(*steps, IndustrialActionStep("match", "template_match", {
            "reference_ref": "golden", "threshold": 0.99,
        })),
    ),))
    return IndustrialCvPlanRunner().run_plan(
        plan, IndustrialInputBundle.from_frames({"current": image, "golden": _GOLDEN})).run


def test_match_candidate_has_the_matched_box():
    refs = map_industrial_run_to_markup_refs(_run()).refs
    assert [ref.type_id for ref in refs] == ["REFERENCE_MARK"]
    assert refs[0].geometry["bbox"] == _EXPECTED


def test_match_candidate_after_roi_extract_is_in_source_image_coordinates():
    run = _run(IndustrialActionStep("roi", "roi_extract", {"x": 40, "y": 20, "width": 60, "height": 50}))
    output = run.outputs["inspection"]["data"]
    assert output["industrial"]["template_matches"][0]["bbox"] == [10, 10, 34, 26]
    assert output["spatial"]["current_to_base"] == [[1.0, 0.0, 40.0], [0.0, 1.0, 20.0], [0.0, 0.0, 1.0]]
    refs = map_industrial_run_to_markup_refs(run).refs
    assert refs[0].geometry == {"type": "bbox", "space": "image_px", "bbox": _EXPECTED}


def test_match_after_unsupported_transform_stays_without_geometry():
    assert _template_match_geometry(
        {"bbox": [1, 2, 4, 6], "space": "current_px"},
        spatial={"current_to_base": [[0, -1, 20], [1, 0, 10], [0, 0, 1]]},
    ) == {}


def test_absent_fragment_completes_without_decision_or_candidate():
    run = _run(image=np.zeros_like(_SOURCE))
    assert run.status == "completed"
    assert run.outputs["inspection"]["status"] == "ok_empty"
    assert not run.outputs["inspection"]["data"]["industrial"].get("decisions")
    assert map_industrial_run_to_markup_refs(run).refs == ()
