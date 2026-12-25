"""Open 36-scene dev corpus. This is not the separate, unopened GUI1 holdout."""

import importlib.util
import json
from pathlib import Path

import pytest

from vision.cv_algorithms.gui_features import _bbox_iou
from vision.cv_algorithms.template_target import produce_template_candidates, decide_unique_template_target


FIXTURES = Path(__file__).parent / "fixtures" / "gui_template_target"
_spec = importlib.util.spec_from_file_location("gui1_dev_geometry", FIXTURES / "generate.py")
geometry = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(geometry)


@pytest.mark.parametrize("spec", geometry.case_specs(), ids=lambda spec: spec["case_id"])
def test_dev_scene_decision_and_declared_localization(spec):
    source, template, truth = geometry.render_case(spec)
    receipt = produce_template_candidates(source, template)
    decision = decide_unique_template_target(receipt)
    assert receipt.complete and receipt.counts_exact
    assert decision.decision == truth["expected"]
    if truth["expected"] == "unique":
        box, expected = decision.groups[0].bbox, truth["targets"][0]
        assert _bbox_iou(box, expected) >= .8
        assert ((box[0] + box[2] - expected[0] - expected[2]) / 2) ** 2 + (
            (box[1] + box[3] - expected[1] - expected[3]) / 2) ** 2 <= 4
    elif truth["expected"] == "ambiguous":
        assert decision.group_count >= 2
        assert all(any(_bbox_iou(group.bbox, box) >= .8 for group in decision.groups) for box in truth["targets"])


def test_dev_manifest_labels_and_pixels_reproduce_without_holdout_pixels():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["holdout"] == geometry.holdout_plan()
    assert len(manifest["cases"]) == 36
    assert len(set(row["case_id"] for row in manifest["cases"])) == 36
    for row in manifest["cases"]:
        source, template, truth = geometry.render_case(row)
        assert json.loads(json.dumps(truth)) == row["truth"]
        for name, pixels in (("source", source), ("template", template)):
            assert geometry.pixel_hash(pixels) == row["images"][name]["pixel_sha256"]
