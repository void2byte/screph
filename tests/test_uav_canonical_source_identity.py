"""Bind a canonical evidence preview to recorded run/frame/ROI, without Qt."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.uav.canonical_evidence import (
    _uav_canonical_markup_evidence_summary,
    _uav_canonical_source_preview,
    _uav_source_image,
)
from screen_selector.cv.uav.domain.sources import UavFrameInput, UavInputBundle


@pytest.fixture
def context():
    frame = UavFrameInput(
        "image-A", np.arange(18 * 24, dtype=np.uint8).reshape(18, 24),
        frame_index=7, timestamp_ms=250.0, media_ref="/private/input.png",
    )
    roi = {
        "space": "frame_px", "x": 4, "y": 3, "width": 9, "height": 8,
        "source_shape": [18, 24],
        "requested": {"x": 4, "y": 3, "width": 9, "height": 8},
        "clamped": False,
    }
    source = frame.provenance()
    # Exact field shape written by runner + UavRoiExtractStep. This fixture
    # is not a substitute for execution of the CV runner or store.persist.
    run = {
        "run_id": "run-1", "plan_id": "plan-1", "outputs": {
            "detect": {
                "source": deepcopy(source),
                "data": {"uav": {
                    "frame": deepcopy(source), "preprocessing": {"roi": roi},
                }},
            },
        },
    }
    properties = {
        "cv_mode": "uav", "type_catalog_id": "uav", "type_id": "OBJECT_CANDIDATE",
        "run_id": "run-1", "action_id": "detect", "frame_id": "image-A",
        "markup_candidate_id": "candidate-1", "evidence_kind": "detection",
        "markup_ref": {"target_kind": "element", "target_ref": "element-1"},
        "evidence_refs": [{"kind": "detections"}],
    }
    target = SimpleNamespace(
        id="element-1", x1=5, y1=4, x2=8, y2=7,
        type_catalog_id="uav", type_id="OBJECT_CANDIDATE", properties=properties,
    )
    panel = SimpleNamespace(
        uav_cv_run=run, uav_cv_input_bundle=UavInputBundle({frame.source_ref: frame}),
        uav_cv_plan={"actions": [{"action_id": "detect", "roi": dict(roi)}]},
        uav_cv_selected_markup_element_id=target.id,
        canvas=SimpleNamespace(elements={target.id: target}),
    )
    return panel, target, frame


def preview(context):
    panel, target, _frame = context
    return _uav_canonical_source_preview(
        panel, target=target, properties=target.properties,
        frame_id=target.properties.get("frame_id", ""),
        action_id=target.properties.get("action_id", ""),
    )


def output(context):
    return context[0].uav_cv_run["outputs"]["detect"]


def assert_blocked(payload, code):
    assert not payload["available"]
    assert payload["state"] == "degraded"
    assert code in payload["blockers"]
    # CandidateSourcePreviewPanel resolves every nonempty source_ref, regardless
    # of available. An untrusted image must not reach that unchanged consumer.
    assert payload["source_ref"] == ""
    assert payload["roi_bounds"] == {}
    assert payload["candidate_bounds"] == {}
    assert not payload["overlay_available"]


def test_valid_recorded_source_and_roi(context):
    payload = preview(context)
    assert payload["available"] and payload["overlay_available"]
    assert payload["blockers"] == []
    assert payload["source_ref"] == "image-A"
    assert payload["roi_bounds"] == {"x": 4, "y": 3, "width": 9, "height": 8}
    assert payload["candidate_bounds"] == {"x": 5, "y": 4, "width": 3, "height": 3}
    assert _uav_source_image(context[0], payload["source_ref"]) is context[2].image
    encoded = json.dumps(payload, allow_nan=False)
    assert "/private/" not in encoded
    assert context[2].content_hash not in encoded


@pytest.mark.parametrize("change", ["pixels", "shape", "dtype"])
def test_reimport_same_ref_cannot_reuse_old_evidence(context, change):
    panel, _target, frame = context
    image = frame.image.copy()
    if change == "pixels":
        image[0, 0] ^= 255
    elif change == "shape":
        image = image.reshape(24, 18)
    else:
        image = image.astype(np.uint16)
    replacement = replace(frame, image=image)
    panel.uav_cv_input_bundle = UavInputBundle({frame.source_ref: replacement})
    assert_blocked(preview(context), "source_content_mismatch")


@pytest.mark.parametrize("field,value", [("frame_id", "other"), ("frame_index", 8), ("timestamp_ms", 500.0)])
def test_same_pixels_do_not_replace_frame_or_time_identity(context, field, value):
    panel, _target, frame = context
    replacement = replace(frame, **{field: value})
    assert replacement.content_hash == frame.content_hash
    panel.uav_cv_input_bundle = UavInputBundle({frame.source_ref: replacement})
    assert_blocked(preview(context), "source_frame_identity_mismatch")


def test_frame_id_is_not_the_bundle_lookup_key(context):
    panel, target, frame = context
    replacement = replace(frame, frame_id="decoded-frame-7")
    panel.uav_cv_input_bundle = UavInputBundle({frame.source_ref: replacement})
    output(context)["source"] = replacement.provenance()
    output(context)["data"]["uav"]["frame"] = replacement.provenance()
    target.properties["frame_id"] = replacement.frame_id
    payload = preview(context)
    assert payload["available"]
    assert payload["source_ref"] == frame.source_ref


def test_media_path_and_extra_metadata_are_not_pixel_identity(context):
    panel, _target, frame = context
    replacement = replace(frame, media_ref="/moved/input.png", metadata={"note": "moved"})
    panel.uav_cv_input_bundle = UavInputBundle({frame.source_ref: replacement})
    assert preview(context)["available"]


@pytest.mark.parametrize("case", ["missing_run", "other_run", "missing_target_run", "other_action", "missing_target_frame"])
def test_exact_run_action_and_target_frame_are_required(context, case):
    panel, target, _frame = context
    code = "source_run_mismatch"
    if case == "missing_run":
        del panel.uav_cv_run
    elif case == "other_run":
        panel.uav_cv_run["run_id"] = "run-2"
    elif case == "missing_target_run":
        target.properties.pop("run_id")
    elif case == "other_action":
        target.properties["action_id"] = "absent"
        code = "source_action_missing"
    else:
        target.properties.pop("frame_id")
        code = "frame_id_missing"
    assert_blocked(preview(context), code)


@pytest.mark.parametrize("key", ["source_ref", "content_hash", "shape", "dtype", "frame_id"])
def test_incomplete_provenance_cannot_be_verified(context, key):
    output(context)["source"].pop(key)
    code = "source_provenance_missing" if key in {"source_ref", "content_hash"} else "source_frame_identity_mismatch"
    assert_blocked(preview(context), code)


@pytest.mark.parametrize("case", ["no_inputs", "different_ref", "invalid_bundle"])
def test_missing_or_invalid_inputs_do_not_fall_back(context, case):
    panel, _target, frame = context
    code = "source_frame_missing"
    if case == "no_inputs":
        del panel.uav_cv_input_bundle
    elif case == "different_ref":
        replacement = replace(frame, source_ref="image-B")
        panel.uav_cv_input_bundle = UavInputBundle({replacement.source_ref: replacement})
    else:
        panel.uav_cv_input_bundle = {frame.source_ref: frame}
        code = "source_frame_lookup_failed"
    assert_blocked(preview(context), code)


def test_roi_comes_from_recorded_crop_not_current_plan_or_requested_bounds(context):
    panel, _target, _frame = context
    panel.uav_cv_plan["actions"][0]["roi"] = {"x": 0, "y": 0, "width": 24, "height": 18}
    roi = output(context)["data"]["uav"]["preprocessing"]["roi"]
    roi["requested"] = {"x": 4, "y": 3, "width": 50, "height": 50}
    roi["clamped"] = True
    roi.update(width=20, height=15)
    assert preview(context)["roi_bounds"] == {"x": 4, "y": 3, "width": 20, "height": 15}


def test_no_recorded_crop_does_not_borrow_roi_from_current_plan(context):
    output(context)["data"]["uav"].pop("preprocessing")
    payload = preview(context)
    assert payload["available"]
    assert payload["roi_bounds"] == {}


@pytest.mark.parametrize("patch", [
    {"x": -1}, {"width": 100}, {"height": 0}, {"x": float("nan")},
    {"height": float("inf")}, {"space": "roi_px"}, {"source_shape": [8, 9]},
])
def test_invalid_recorded_roi_is_not_drawn(context, patch):
    output(context)["data"]["uav"]["preprocessing"]["roi"].update(patch)
    assert_blocked(preview(context), "source_roi_invalid")


@pytest.mark.parametrize("case", ["empty_roi", "missing_coordinate", "invalid_preprocessing", "missing_data"])
def test_missing_roi_contract_is_not_assumed_to_be_full_frame(context, case):
    recorded = output(context)
    pre = recorded["data"]["uav"]["preprocessing"]
    if case == "empty_roi":
        pre["roi"] = {}
    elif case == "missing_coordinate":
        pre["roi"].pop("x")
    elif case == "invalid_preprocessing":
        recorded["data"]["uav"]["preprocessing"] = []
    else:
        recorded.pop("data")
    assert_blocked(preview(context), "source_roi_invalid")


def test_json_roundtrip_works_without_current_plan_and_does_not_mutate(context, tmp_path):
    panel, target, frame = context
    before_run = deepcopy(panel.uav_cv_run)
    before_target = deepcopy(vars(target))
    path = tmp_path / "run.json"
    path.write_text(json.dumps(before_run), encoding="utf-8")
    restored = SimpleNamespace(
        uav_cv_run=json.loads(path.read_text(encoding="utf-8")),
        uav_cv_input_bundle=UavInputBundle({frame.source_ref: frame}),
    )
    payload = preview((restored, target, frame))
    assert payload["available"]
    assert payload["roi_bounds"] == {"x": 4, "y": 3, "width": 9, "height": 8}
    assert restored.uav_cv_run == before_run
    assert vars(target) == before_target
    assert restored.uav_cv_input_bundle.get(frame.source_ref) is frame


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_summary_degrades_source_without_losing_canonical_target(context, kind):
    panel, target, frame = context
    if kind == "feature":
        del panel.uav_cv_selected_markup_element_id
        panel.uav_cv_selected_markup_feature_id = target.id
        panel.canvas = SimpleNamespace(features_map={target.id: target})
    original = deepcopy(vars(target))
    panel.uav_cv_input_bundle = UavInputBundle({
        frame.source_ref: replace(frame, image=np.zeros_like(frame.image)),
    })
    summary = _uav_canonical_markup_evidence_summary(panel, promotion_summary={})
    assert summary["available"]
    assert summary["target_kind"] == kind and summary["target_ref"] == target.id
    assert summary["state"] == "degraded"
    assert "source_preview_unavailable" in summary["blockers"]
    assert_blocked(summary["source_preview"], "source_content_mismatch")
    assert vars(target) == original
