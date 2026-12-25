"""Real UAV runner/store regression, without Canvas or substituted CV methods."""
from __future__ import annotations

from copy import deepcopy
import json

import numpy as np
import pytest

from screen_selector.cv.uav.domain.actions import UavActionStep, UavMissionAction
from screen_selector.cv.uav.domain.markup import map_uav_run_to_markup_refs
from screen_selector.cv.uav.domain.plans import UavCvPlan
from screen_selector.cv.uav.domain.sources import UavInputBundle, UavSourceBundle
from screen_selector.cv.uav.execution.runner import UavCvPlanRunner
from screen_selector.cv.uav.store import UavCvRunStore


ARTIFACT_REFS = {"detections": "artifacts/detections.jsonl"}


def _run(*, early_mapping: bool):
    # One component at both thresholds, but a strictly smaller bbox at 200.
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[16:40, 20:56] = 160
    image[22:34, 28:48] = 240
    broad = UavActionStep(id="broad", step_type="detect_objects",
                         params={"threshold": 100, "min_area": 1})
    tight = UavActionStep(id="tight", step_type="detect_objects",
                         params={"threshold": 200, "min_area": 1})
    mapping = UavActionStep(id="mapping", step_type="map_to_markup")
    plan = UavCvPlan(
        plan_id="pipeline-evidence-plan", mission_id="pipeline-evidence-test",
        source_bundle=UavSourceBundle(source_id="synthetic", source_kind="image_file",
                                      media_refs=("frame-one",)),
        actions=(UavMissionAction(
            action_id="detect", action_type="detect_and_map", source_ref="frame-one",
            steps=(broad, mapping, tight) if early_mapping else (broad, tight, mapping),
        ),),
    )
    result = UavCvPlanRunner().run_plan(
        plan, UavInputBundle.from_frames({"frame-one": image}), run_id="pipeline-evidence",
    )
    assert result.run.status == "completed", result.run.to_dict()
    assert not result.run.diagnostics
    return result


def _packages(result):
    output = result.run.outputs["detect"]
    copies = [output["artifacts"]["markup_refs"], output["data"]["markup_refs"],
              output["data"]["uav"]["markup_refs"]]
    assert copies[0] == copies[1] == copies[2]
    assert len(copies[0]["refs"]) == 1
    return copies


def test_store_rejects_early_mapping_with_same_id_and_changed_geometry(tmp_path):
    result = _run(early_mapping=True)
    package = _packages(result)[0]
    expected = map_uav_run_to_markup_refs(result.run, artifact_refs=ARTIFACT_REFS).to_dict()
    assert len(expected["refs"]) == 1
    old, current = package["refs"][0], expected["refs"][0]
    assert old["markup_candidate_id"] == current["markup_candidate_id"]
    assert old["geometry"]["bbox"] == {"x": 20.0, "y": 16.0, "width": 36.0, "height": 24.0}
    assert current["geometry"]["bbox"] == {"x": 28.0, "y": 22.0, "width": 20.0, "height": 12.0}
    before = deepcopy(result.run.to_dict())
    store = UavCvRunStore.at(tmp_path / "store", session_id="pipeline-test")
    with pytest.raises(ValueError, match="pipeline markup_refs do not match"):
        store.persist(result)
    np.testing.assert_equal(result.run.to_dict(), before)
    # Rejection is before run publication; this does not promise global rollback.
    assert not store.layout.run_dir(result.run.run_id).exists()


def test_store_preserves_final_mapping_with_additional_metadata(tmp_path):
    result = _run(early_mapping=False)
    copies = _packages(result)
    expected = map_uav_run_to_markup_refs(result.run, artifact_refs=ARTIFACT_REFS).to_dict()
    assert copies[0] == expected
    # All published copies stay identical, whether they alias or are independent.
    for package in copies:
        package["refs"][0]["properties"]["pipeline_marker"] = {"note": "kept"}
    _packages(result)
    before = deepcopy(result.run.to_dict())
    store = UavCvRunStore.at(tmp_path / "store", session_id="pipeline-test")
    stored = store.persist(result)
    saved = json.loads((store.layout.root / stored.markup_refs_ref).read_text(encoding="utf-8"))
    assert saved == copies[0]
    assert saved["refs"][0]["properties"]["pipeline_marker"] == {"note": "kept"}
    evidence_path = (store.layout.root / stored.run_ref).parent / ARTIFACT_REFS["detections"]
    detections = [json.loads(line) for line in evidence_path.read_text(encoding="utf-8").splitlines()]
    assert len(detections) == 1
    assert detections[0]["bbox"] == saved["refs"][0]["geometry"]["bbox"]
    np.testing.assert_equal(result.run.to_dict(), before)
