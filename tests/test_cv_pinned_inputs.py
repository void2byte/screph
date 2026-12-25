from dataclasses import replace
from hashlib import sha256
import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.async_ops.processing import CVApplyRequest, readonly_image_snapshot
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot, LocalCVPanelSettingsPort
from screen_selector.cv.frame_trials.pinned_inputs import bind_pinned_request, execute_pinned, source_key
from screen_selector.cv.frame_trials.store import FrameTrialStore


PARAMS = {"threshold1": 45, "threshold2": 135, "blur": 3, "aperture_size": 3,
          "l2gradient": False, "output_mode": ["binary"]}


def source(width=40, height=32, revision=2):
    image = np.zeros((height, width, 3), np.uint8)
    cv2.rectangle(image, (5, 5), (15, 16), (220, 220, 220), -1)
    return CVPanelInputSnapshot(image, (0., 0., width, height), "actual-canvas-image", revision, 3)


def template():
    snapshot = source()
    settings = LocalCVPanelSettingsPort(initial_parameters={"cv": {"app_mode": "general"}})
    recipe = DefaultCVPanelRecipePort().capture(
        panel=SimpleNamespace(settings_manager=settings.parameter_store), input_snapshot=snapshot,
        mode="Edges", ui_mode="single_method", params=PARAMS, pipeline_json="", method_flow_json="",
        settings_snapshot={}, recipe_id="pinned-template", presentation=False)
    return CVApplyRequest(image=readonly_image_snapshot(snapshot.image), mode="Edges", ui_mode="single_method",
                          pipeline_runtime="", params_json=json.dumps(PARAMS), settings_json="{}", owner_id="main-roi",
                          execution_recipe_json=json.dumps(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash,
                          roi_rect=(2., 3., 20., 19.), is_full_image=False, context_revision="original-roi",
                          force_save=True, auto_save_on_apply=True, series_target_element_id="ordinary-target")


def token():
    return CancellationToken(JobRequest("job", "pinned", 0, "pinned", time.monotonic(), None))


@pytest.mark.parametrize("size", [(40, 32), (60, 50)])
def test_pinned_actual_source_executes_same_roi_without_ordinary_publication(tmp_path, qapp, size):
    snapshot = source(*size, revision=8)
    request = template()
    before = request.execution_recipe_json
    store = FrameTrialStore(tmp_path)
    run = store.create_run({"indices": [0]})
    try:
        manifest = execute_pinned(request, snapshot, store, run, token())
        result = store.read_result(run, 0)
        crop = snapshot.image[3:22, 2:22]
        expected = cv2.Canny(cv2.cvtColor(cv2.GaussianBlur(crop, (3, 3), 0), cv2.COLOR_BGR2GRAY), 45, 135)
        np.testing.assert_equal(result.frame.mask, expected)
        np.testing.assert_equal(result.input_image, crop)
        assert not result.input_image.flags.writeable
        recipe = manifest["frames"][0]["source"]["execution_recipe"]
        assert recipe["lineage"]["canonical_source_ref"] == "actual-canvas-image"
        assert recipe["lineage"]["source_revision"] == 8
        assert recipe["inputs"][0]["shape"] == [19, 20, 3]
        assert request.execution_recipe_json == before and request.series_target_element_id == "ordinary-target"
        bound = bind_pinned_request(request, snapshot, run)
        assert not bound.force_save and not bound.auto_save_on_apply
        assert bound.persistence_admission is None and not bound.series_target_element_id
    finally:
        store.close()


def test_pinned_out_of_bounds_is_explicit_failed_result(tmp_path, qapp):
    store = FrameTrialStore(tmp_path)
    run = store.create_run({"indices": [0]})
    try:
        with pytest.raises(ValueError, match="does not fit"):
            execute_pinned(template(), source(10, 10), store, run, token())
        manifest = store.inspect_run(run)
        assert manifest["state"] == "failed"
        assert manifest["frames"][0]["image"] is None
        assert manifest["frames"][0]["result"] is None
    finally:
        store.close()


def test_cache_content_identity_survives_revisit_but_changes_with_pixels():
    snapshot = source()
    original = source_key(snapshot)
    assert source_key(replace(snapshot, source_revision=99, context_revision=88)) == original
    assert source_key(replace(snapshot, canonical_source_ref="another-image")) != original
    changed = snapshot.image.copy()
    changed[0, 0] = 1
    assert source_key(replace(snapshot, image=changed)) != original


def test_rectangular_selection_mask_is_normalized_but_shaped_roi_is_rejected():
    mask = readonly_image_snapshot(np.full((32, 40), 255, np.uint8))
    request = replace(template(), roi_shape_mask=mask,
                      input_token_json=json.dumps({"roi_shape_mask_sha256": "sha256:" + sha256(mask.tobytes()).hexdigest()}))
    bound = bind_pinned_request(request, source(), "rectangular")
    assert bound.roi_shape_mask is None
    shaped = np.array(mask, copy=True)
    shaped[0, 0] = 0
    request = replace(request, roi_shape_mask=readonly_image_snapshot(shaped),
                      input_token_json=json.dumps({"roi_shape_mask_sha256": "sha256:" + sha256(shaped.tobytes()).hexdigest()}))
    with pytest.raises(ValueError, match="rectangular ROI"):
        bind_pinned_request(request, source(), "shaped")
