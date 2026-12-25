"""Dry-run preview must resolve the action source, not a frame label.

The mapper, input bundle and image resolver are real. Evidence and the dry-run
plan envelope are explicit fixtures; no runner, provider or Qt widget is used.
"""
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.uav.canonical_evidence import _uav_source_image
from screen_selector.cv.uav.domain.markup import map_uav_run_to_markup_refs
from screen_selector.cv.uav.domain.runs import UavCvRun
from screen_selector.cv.uav.domain.sources import UavFrameInput, UavInputBundle
from screen_selector.cv.uav.plan_preview import (
    build_uav_plan_dry_run_source_preview,
    build_uav_plan_dry_run_temporal_preview,
)


SOURCE = "media/source-one"
FRAME = "frame-local"
ROI = {"x": 2, "y": 3, "width": 20, "height": 16}


def _scene(frame_id=FRAME, *, collision=True, source_present=True):
    source = UavFrameInput(SOURCE, np.full((32, 48, 3), 51, np.uint8), frame_id=frame_id)
    # Deliberately the same shape: only source identity/pixels distinguish them.
    other_ref = frame_id if collision and frame_id != SOURCE else "media/other"
    other = UavFrameInput(other_ref, np.full((32, 48, 3), 204, np.uint8), frame_id="other")
    frames = {other_ref: other}
    if source_present:
        frames[SOURCE] = source
    panel = SimpleNamespace(uav_cv_input_bundle=UavInputBundle(frames))
    run = UavCvRun(run_id="preview-run", plan_id="preview-plan", status="completed",
                   outputs={"detect": {"source": source.provenance(), "data": {"uav": {
                       "detections": [{"detection_id": "det-1", "frame_id": source.frame_id,
                                       "bbox": {"x": 5, "y": 6, "width": 7, "height": 8}}],
                   }}}})
    candidate = map_uav_run_to_markup_refs(run).refs[0].to_dict()
    dry_run = {"plan": {"actions": [{"action_id": "detect", "source_ref": SOURCE,
                                      "roi": dict(ROI)}]}, "candidates": [candidate]}
    calls = []

    def resolve(ref):
        calls.append(ref)
        return _uav_source_image(panel, ref)

    return SimpleNamespace(source=source, other=other, panel=panel,
                           dry_run=dry_run, resolve=resolve, calls=calls)


def _preview(case):
    before = deepcopy(case.dry_run)
    candidates = case.dry_run["candidates"]
    selected = candidates[0]["markup_candidate_id"] if candidates else ""
    result = build_uav_plan_dry_run_source_preview(
        case.resolve, case.dry_run, selected_candidate_id=selected,
    )
    assert case.dry_run == before
    return result


@pytest.mark.parametrize("frame_id,collision", [(SOURCE, False), (FRAME, False), (FRAME, True)],
                         ids=["same-id", "distinct-id", "other-source-collision"])
def test_preview_resolves_action_source_even_when_frame_id_names_another_image(frame_id, collision):
    case = _scene(frame_id, collision=collision)
    preview = _preview(case)
    assert case.calls == [SOURCE]
    assert preview["source_ref"] == SOURCE
    assert _uav_source_image(case.panel, preview["source_ref"]) is case.source.image
    assert preview["state"] == "ready" and preview["available"]
    assert preview["source_shape"] == [32, 48, 3] and not preview["blockers"]
    assert preview["action_id"] == "detect" and preview["overlay_available"]
    assert preview["candidate_bounds"] == {"x": 5, "y": 6, "width": 7, "height": 8}
    assert preview["roi_bounds"] == ROI
    np.testing.assert_array_equal(case.source.image, np.full((32, 48, 3), 51, np.uint8))
    np.testing.assert_array_equal(case.other.image, np.full((32, 48, 3), 204, np.uint8))


def test_missing_action_source_never_falls_back_to_frame_id_image():
    case = _scene(source_present=False)
    preview = _preview(case)
    assert case.calls == [SOURCE] and preview["source_ref"] == SOURCE
    assert not preview["available"] and preview["state"] == "blocked"
    assert preview["source_shape"] == [] and preview["blockers"] == ["source_frame_missing"]


@pytest.mark.parametrize("broken", ["unknown-action", "missing-action-id", "no-actions", "no-source-ref"])
def test_unbound_candidate_cannot_borrow_single_action_or_frame_label(broken):
    case = _scene()
    candidate = case.dry_run["candidates"][0]
    if broken == "unknown-action":
        candidate["action_id"] = "not-in-plan"
    elif broken == "missing-action-id":
        del candidate["action_id"]
    elif broken == "no-actions":
        case.dry_run["plan"]["actions"] = []
    else:
        del case.dry_run["plan"]["actions"][0]["source_ref"]
    preview = _preview(case)
    assert case.calls == [] and preview["source_ref"] == ""
    assert not preview["available"] and preview["state"] == "blocked"
    assert preview["source_shape"] == [] and preview["blockers"] == ["source_ref_missing"]


def test_selected_candidate_uses_its_action_not_the_first_action():
    case = _scene()
    case.dry_run["plan"]["actions"].insert(0, {"action_id": "other-action", "source_ref": FRAME})
    preview = _preview(case)
    assert case.calls == [SOURCE] and preview["action_id"] == "detect"
    assert _uav_source_image(case.panel, preview["source_ref"]) is case.source.image


@pytest.mark.parametrize("action_count", [1, 2])
def test_no_candidates_preserves_single_action_preview_without_guessing_among_actions(action_count):
    case = _scene()
    case.dry_run["candidates"] = []
    if action_count == 2:
        case.dry_run["plan"]["actions"].append({"action_id": "other", "source_ref": FRAME})
    preview = _preview(case)
    assert preview["candidate_id"] == "" and not preview["overlay_available"]
    assert case.calls == ([SOURCE] if action_count == 1 else [])
    assert preview["source_ref"] == (SOURCE if action_count == 1 else "")
    assert preview["available"] is (action_count == 1)
    assert preview["state"] == ("ready" if action_count == 1 else "blocked")


def test_temporal_wrapper_retains_explicit_pair_sources_and_read_only_authority():
    case = _scene()
    case.dry_run["temporal_preview"] = {
        "available": True, "state": "no_change_detected",
        "current_frame_ref": SOURCE, "reference_frame_ref": FRAME,
    }
    before = deepcopy(case.dry_run)
    preview = build_uav_plan_dry_run_temporal_preview(
        case.resolve, case.dry_run,
        selected_candidate_id=case.dry_run["candidates"][0]["markup_candidate_id"],
    )
    assert preview["current_preview"]["source_ref"] == SOURCE
    assert preview["reference_preview"]["source_ref"] == FRAME
    assert not preview["blockers"] and not preview["review_authority"] and not preview["apply_authority"]
    assert case.dry_run == before


def test_absent_dry_run_still_returns_empty_preview():
    case = _scene()
    assert build_uav_plan_dry_run_source_preview(case.resolve, {}, selected_candidate_id="") == {}
    assert case.calls == []
