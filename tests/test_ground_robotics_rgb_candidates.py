"""GR-RGB-1 numeric projection; native method/DTO conformance is separate.

Portable tests use the actual shared algorithms and Ground mapper. Only common
request/recipe/input/frame *envelopes* are doubles. Native cases use the real
method and DTOs and require PySide6; neither group runs the GUI publication owner.
"""
from __future__ import annotations

import copy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS

import cv2
import numpy as np
import pytest

from screen_selector.cv.ground_robotics.domain.markup import GroundRoboticsMarkupRefPackage
from screen_selector.cv.ground_robotics.rgb_candidates import build_ground_rgb_candidates
from vision.cv_algorithms.contours import ContourFilters, extract_contours
from vision.cv_algorithms.shapes import analyze_connected_components_image


FIXTURE = Path(__file__).parent / "cv_fixtures" / "ground_rgb_roi_v1"


def _input(case, rect_override=None):
    manifest = json.loads((FIXTURE / "fixture.json").read_text(encoding="utf-8"))
    record = next(item for item in manifest["cases"] if item["case_id"] == case)
    encoded = (FIXTURE / record["image"]).read_bytes()
    assert hashlib.sha256(encoded).hexdigest() == record["png_sha256"]
    bgr = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    assert hashlib.sha256(rgb.tobytes()).hexdigest() == record["decoded_rgb_sha256"]
    x, y, w, h = rect_override or manifest["roi_xywh"]
    roi = bgr[y:y+h, x:x+w].copy()
    roi.setflags(write=False)
    return roi, (x, y, w, h), dict(manifest["cv_recipe"]["params"])


def _mapping(**values):
    return NS(**values, to_dict=lambda: copy.deepcopy(values))


def _portable(case="positive", rect_override=None):
    image, rect, params = _input(case, rect_override)
    lineage = _mapping(canonical_source_ref=f"source:{case}", source_revision=1,
                       context_revision=2, input_presentation_id="",
                       input_material_revision=0, applied_pipeline_revision=0)
    lineage.derived = False
    input_contract = _mapping(source_ref=f"source:{case}", color_space="BGR",
                              mapping_ref="identity",
                              shape=list(image.shape), source_revision=1,
                              context_revision=2)
    token = {"source_ref": f"source:{case}", "revision": 1}
    recipe = NS(lineage=lineage, inputs=(input_contract,), cv_mode="general",
                nodes=(NS(steps=(NS(method_key="Connected-Components",
                                   params=copy.deepcopy(params)),)),), recipe_hash="a"*64)
    current = NS(image=image.copy(), rect=rect, presentation_id="", data_kind="image",
                 roi_shape_mask=None, lineage=lineage,
                 recipe_input=lambda: input_contract,
                 roi_input_token_payload=lambda: copy.deepcopy(token))
    request = NS(image=image, mode="Connected-Components", ui_mode="single_method",
                 execution_mode="ui", cv_app_mode="general", pipeline_json="", method_flow_json="",
                 roi_shape_mask=None, params_json=json.dumps(params), roi_rect=rect,
                 owner_id="owner:one", context_revision="context:one",
                 execution_recipe_hash=recipe.recipe_hash, execution_recipe=lambda: recipe,
                 roi_input_token=lambda: copy.deepcopy(token))
    # The same two production numerical owners used by ConnectedComponentsCVMethod.
    analysis = analyze_connected_components_image(
        image, thresh_method=params["thresh_method"],
        area_min=params["area_min"], area_max=params["area_max"],
    )
    contours, _ = extract_contours(
        analysis.filtered_mask, ContourFilters(params["area_min"], params["area_max"])
    )
    frame = NS(base_image=image.copy(), mask=analysis.filtered_mask, contours=contours,
               normalized_status=lambda: "ok" if contours else "ok_empty",
               normalized_issues=lambda: ())
    return NS(request=request, frame=frame), dict(
        publication=NS(accepted=True, reason="published", execution_recipe_hash=recipe.recipe_hash),
        current_input=current, current_recipe_hash=recipe.recipe_hash,
        current_context_key="context:one",
        current_params=params, run_id="job:one",
    )


@pytest.mark.parametrize("case,count,pixels", [("positive", 1, 320), ("negative", 0, 0)])
def test_real_common_algorithms_project_fixture(case, count, pixels):
    completed, kwargs = _portable(case)
    image_before = completed.request.image.copy()
    mask_before = completed.frame.mask.copy()
    batch = build_ground_rgb_candidates(completed, **kwargs)
    assert len(batch.markup_refs.refs) == count
    assert np.count_nonzero(mask_before) == pixels
    assert batch.markup_refs.source_id == f"source:{case}"
    evidence = batch.evidence()
    assert evidence["status"] == ("ok" if count else "ok_empty")
    assert evidence["provenance"]["execution_recipe_hash"] == kwargs["current_recipe_hash"]
    assert evidence["provenance"]["roi_xywh"] == [16, 12, 64, 40]
    if count:
        ref = batch.markup_refs.refs[0]
        assert ref.geometry == {"type": "bbox", "space": "image_px", "bbox": {
            "x": 40, "y": 24, "width": 20, "height": 16}}
        assert ref.properties["roi_bbox_xywh"] == [24, 12, 20, 16]
        assert ref.properties["contour_area_px2"] == 285
        assert ref.properties["semantic_state"] == "unreviewed_geometric_candidate"
        assert ref.source_artifact_ref == ""  # Nothing was persisted.
    else:
        assert evidence["obstacles"] == []
    assert GroundRoboticsMarkupRefPackage.from_dict(batch.markup_refs.to_dict()) == batch.markup_refs
    np.testing.assert_array_equal(completed.request.image, image_before)
    np.testing.assert_array_equal(completed.frame.mask, mask_before)


def test_second_real_crop_keeps_source_bbox_and_does_not_reuse_manifest_roi_bbox():
    completed, kwargs = _portable(rect_override=(20, 16, 64, 40))
    batch = build_ground_rgb_candidates(completed, **kwargs)
    ref = batch.markup_refs.refs[0]
    assert ref.properties["roi_bbox_xywh"] == [20, 8, 20, 16]
    assert ref.geometry["bbox"] == {"x": 40, "y": 24, "width": 20, "height": 16}
    assert batch.evidence()["provenance"]["roi_xywh"] == [20, 16, 64, 40]


def test_retry_is_stable_but_new_run_does_not_inherit_candidate_identity():
    completed, kwargs = _portable()
    first = build_ground_rgb_candidates(completed, **kwargs)
    assert build_ground_rgb_candidates(completed, **kwargs) == first
    second = build_ground_rgb_candidates(completed, **{**kwargs, "run_id": "job:two"})
    assert first.markup_refs.source_id == second.markup_refs.source_id
    assert first.markup_refs.refs[0].markup_candidate_id != second.markup_refs.refs[0].markup_candidate_id
    assert first.markup_refs.refs[0].geometry == second.markup_refs.refs[0].geometry
    edited = first.evidence()
    edited["provenance"]["params"]["area_min"] = 999
    assert first.evidence()["provenance"]["params"]["area_min"] == 100


@pytest.mark.parametrize("change", ["recipe", "params", "source", "revision", "roi", "pixels", "token", "project"])
def test_stale_input_or_recipe_fails_without_output(change):
    completed, kwargs = _portable()
    current = kwargs["current_input"]
    if change == "recipe":
        kwargs["current_recipe_hash"] = "b"*64
    elif change == "params":
        kwargs["current_params"]["area_min"] = 101
    elif change in {"source", "revision"}:
        values = current.lineage.to_dict()
        values["canonical_source_ref" if change == "source" else "source_revision"] = (
            "source:other" if change == "source" else 99
        )
        current.lineage = _mapping(**values)
    elif change == "roi":
        current.rect = (17, 12, 64, 40)
    elif change == "pixels":
        current.image[0, 0] = 251
    elif change == "project":
        kwargs["current_context_key"] = "context:other-project"
    else:
        current.roi_input_token_payload = lambda: {"source_ref": "different"}
    before = completed.request.image.copy()
    with pytest.raises(ValueError):
        build_ground_rgb_candidates(completed, **kwargs)
    np.testing.assert_array_equal(completed.request.image, before)


@pytest.mark.parametrize("failure", ["unpublished", "receipt_hash", "nonfinal", "runtime_error", "issues",
                                     "mask_shape", "nonbinary", "bad_contour", "multiple",
                                     "frame_pixels", "other_method", "wrong_profile", "tampered_params", "nonidentity", "empty_run"])
def test_invalid_or_unpublished_result_is_not_an_empty_success(failure):
    completed, kwargs = _portable()
    frame = completed.frame
    if failure == "unpublished": kwargs["publication"].accepted = False
    elif failure == "receipt_hash": kwargs["publication"].execution_recipe_hash = "b"*64
    elif failure == "nonfinal": kwargs["publication"].reason = "preview_only"
    elif failure == "runtime_error": frame.normalized_status = lambda: "runtime_error"
    elif failure == "issues": frame.normalized_issues = lambda: ("issue",)
    elif failure == "mask_shape": frame.mask = frame.mask[:-1]
    elif failure == "nonbinary": frame.mask[0, 0] = 7
    elif failure == "bad_contour": frame.contours[0] = frame.contours[0] + 100
    elif failure == "multiple": frame.contours = frame.contours * 2
    elif failure == "frame_pixels": frame.base_image[0, 0] = 10
    elif failure == "other_method": completed.request.mode = "Edges"
    elif failure == "wrong_profile": completed.request.cv_app_mode = "industrial"
    elif failure == "nonidentity": completed.request.execution_recipe().inputs[0].mapping_ref = "affine"
    elif failure == "tampered_params":
        completed.request.params_json = json.dumps({**kwargs["current_params"], "area_min": 101})
    else: kwargs["run_id"] = ""
    with pytest.raises(ValueError):
        build_ground_rgb_candidates(completed, **kwargs)


@pytest.mark.parametrize("case,count", [("positive", 1), ("negative", 0)])
def test_native_method_and_common_contracts_without_window(case, count):
    pytest.importorskip("PySide6", reason="Native CV method/DTO conformance needs project Qt")
    from screen_selector.cv.async_ops.processing import (
        CVApplyPublication, CVApplyRequest, CVApplyWorkerResult,
    )
    from screen_selector.cv.methods.connected_components.method import ConnectedComponentsCVMethod
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
    from screen_selector.cv.result_store.execution_recipe import (
        CVExecutionRecipeGraph, CVExecutionRecipeNode, CVExecutionRecipeStep,
    )

    image, rect, params = _input(case)
    snapshot = CVPanelInputSnapshot(
        image=image, rect=rect, canonical_source_ref=f"source:{case}",
        source_revision=1, context_revision=2,
        roi_input_token={"color_space": "BGR", "pixel_format": "uint8x3"},
    )
    recipe = CVExecutionRecipeGraph(
        recipe_id="native:one", cv_mode="general", lineage=snapshot.lineage,
        inputs=(snapshot.recipe_input(),), nodes=(CVExecutionRecipeNode(
            node_id="cc", kind="method", input_ids=("input",), output_kind="mask",
            steps=(CVExecutionRecipeStep(step_id="cc", method_key="Connected-Components",
                                         params=params, settings_scope="declared_none"),),
        ),),
    )
    request = CVApplyRequest(
        image=image, mode="Connected-Components", ui_mode="single_method", pipeline_runtime="",
        params_json=json.dumps(params), settings_json="{}", owner_id="owner:native",
        execution_recipe_json=json.dumps(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash,
        roi_rect=rect, context_revision="native:context",
        input_token_json=json.dumps(snapshot.roi_input_token_payload()),
    )
    result = ConnectedComponentsCVMethod().run(None, image, params)
    frame = CVFrame(base_image=image.copy(), image=image.copy(), mask=result.mask,
                    contours=result.contours, metrics=result.metrics,
                    status=result.normalized_status(), issues=result.issues)
    completed = CVApplyWorkerResult(request=request, frame=frame)
    # Explicit test receipt, not a claim that the GUI publication owner ran.
    receipt = CVApplyPublication(True, "published", recipe.recipe_hash)
    kwargs = dict(publication=receipt, current_input=snapshot,
                  current_recipe_hash=recipe.recipe_hash, current_context_key="native:context",
                  current_params=params, run_id="native:job")
    batch = build_ground_rgb_candidates(completed, **kwargs)
    assert len(batch.markup_refs.refs) == count
    if count:
        assert batch.markup_refs.refs[0].geometry["bbox"] == {
            "x": 40, "y": 24, "width": 20, "height": 16}
    with pytest.raises(ValueError, match="stale"):
        build_ground_rgb_candidates(completed, **{
            **kwargs, "current_input": replace(snapshot, source_revision=2),
        })
