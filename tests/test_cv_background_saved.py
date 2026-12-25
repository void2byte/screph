from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from test_cv_background_persistence import completed_roi, make_completed_roi
from screen_selector.cv.auto_tune.background_saved import frame_from_saved_metadata, restore_element_saved_result
from screen_selector.cv.results.cv_saver import persist_background_cv_bundle
from screen_selector.cv.deferred_binding import binding_from_request
from screen_selector.selector.application.authoring.cv_state import CanvasCVState, CanvasCVLifecycle, lifecycle_from_state
from screen_selector.selector.domain.models import ScreenElement


def test_cropped_saved_mask_is_restored_to_original_roi(completed_roi):
    frozen, request, result, _ = completed_roi
    prepared = persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=lambda: None)
    restored = frame_from_saved_metadata(prepared.metadata, request)
    assert restored.preview_qimg is not None
    np.testing.assert_array_equal(restored.mask, result.frame.mask)
    assert restored.mask.shape == request.image.shape[:2]


def test_saved_contours_preserve_original_roi_coordinates(completed_roi):
    frozen, request, result, _ = completed_roi
    contour = np.array([[[4, 3]], [[12, 3]], [[12, 10]], [[4, 10]]], dtype=np.int32)
    result.frame.contours = [contour]
    prepared = persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=lambda: None)
    restored = frame_from_saved_metadata(prepared.metadata, request)
    np.testing.assert_array_equal(restored.contours[0].reshape(-1, 2), contour.reshape(-1, 2))
    assert restored.preview_qimg.size().width() == request.image.shape[1]


@pytest.mark.parametrize("changed", ["", "dirty", "frame", "pixels", "binding", "variant"])
def test_saved_element_restores_without_any_request_cache(completed_roi, monkeypatch, changed):
    frozen, request, result, _ = completed_roi
    prepared = persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=lambda: None)
    element = ScreenElement(8, 7, 32, 27, id="A")
    element.image_series.append(prepared.entry)
    binding = binding_from_request(request)
    element.properties["cv_compute_binding"] = binding
    element.properties["cv_compute_lifecycle"] = lifecycle_from_state(
        CanvasCVState("A", frozen.target.context.stable_key, CanvasCVLifecycle.READY, result_saved=True,
                      result={"run_id": prepared.run_id, "artifact_ref": prepared.artifact_ref, "artifact_sha256": ""}),
        binding, frozen.target.context.to_dict(), source_identity="source-A")
    current = replace(frozen.target.context, project_ref="reopened-project", source_revision=100)
    snapshot = frozen.input_snapshot
    if changed == "frame":
        current = replace(current, frame_ref="different-frame")
    elif changed == "pixels":
        snapshot = replace(snapshot, image=np.zeros_like(snapshot.image))
    elif changed == "binding":
        element.properties["cv_compute_binding"] = {**binding, "params": {"manual": True}}
    panel = SimpleNamespace(
        _params_dirty=changed == "dirty", current_selection_context_token=lambda: current,
        mw=SimpleNamespace(selection_manager=SimpleNamespace(get_element_by_id=lambda key: element)),
        context_ports=SimpleNamespace(input=SimpleNamespace(capture_selected_roi=lambda panel: snapshot)))
    projected = []
    monkeypatch.setattr("screen_selector.cv.variant_lab.editor_scope.active_scope", lambda panel: object() if changed == "variant" else None)
    monkeypatch.setattr("screen_selector.selector.application.background_cv_target.project_identity", lambda mw: (1, "reopened-project", "session"))
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_capture.editor_identity", lambda panel: "original")
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_projection.restore_background_result", lambda *args: projected.append(args) or True)
    assert restore_element_saved_result(panel) is (not changed)
    assert bool(projected) is (not changed)
    if projected:
        assert projected[0][2].execution_recipe_hash == request.execution_recipe_hash
        np.testing.assert_array_equal(projected[0][3].mask, result.frame.mask)


@pytest.mark.parametrize("source", ["same_bytes", "other_bytes", "no_digest"])
def test_saved_element_restores_after_save_as_moved_its_source(tmp_path, monkeypatch, source):
    """Save As writes the same source under another folder: the saved run still applies."""
    from screen_selector.cv.deferred_binding import binding_matches_request

    digest = "" if source == "no_digest" else "sha256:" + "a" * 64
    frozen, request, result, _ = make_completed_roi(tmp_path, source_sha256=digest)
    prepared = persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=lambda: None)
    element = ScreenElement(8, 7, 32, 27, id="A")
    element.image_series.append(prepared.entry)
    # Source publication moved the binding and intent to the new location.
    binding = {**binding_from_request(request), "source_ref": "copy-A"}
    current = replace(frozen.target.context, project_ref="copy-project", source_revision=100,
                      source_ref="copy-A")
    element.properties["cv_compute_binding"] = binding
    element.properties["cv_compute_lifecycle"] = lifecycle_from_state(
        CanvasCVState("A", current.stable_key, CanvasCVLifecycle.READY, result_saved=True,
                      result={"run_id": prepared.run_id, "artifact_ref": prepared.artifact_ref, "artifact_sha256": ""}),
        binding, current.to_dict(), source_identity="source-A")
    token = {**frozen.input_snapshot.roi_input_token, "canonical_source_ref": "copy-A",
             "selection_context": current.to_dict()}
    if source == "other_bytes":
        token["canonical_source_sha256"] = "sha256:" + "b" * 64
    snapshot = replace(frozen.input_snapshot, canonical_source_ref="copy-A", roi_input_token=token)
    panel = SimpleNamespace(
        _params_dirty=False, current_selection_context_token=lambda: current,
        mw=SimpleNamespace(selection_manager=SimpleNamespace(get_element_by_id=lambda key: element)),
        context_ports=SimpleNamespace(input=SimpleNamespace(capture_selected_roi=lambda panel: snapshot)))
    projected = []
    monkeypatch.setattr("screen_selector.cv.variant_lab.editor_scope.active_scope", lambda panel: None)
    monkeypatch.setattr("screen_selector.selector.application.background_cv_target.project_identity", lambda mw: (1, "copy-project", "session"))
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_capture.editor_identity", lambda panel: "original")
    monkeypatch.setattr("screen_selector.cv.auto_tune.background_projection.restore_background_result", lambda *args: projected.append(args) or True)
    restored = restore_element_saved_result(panel)
    assert restored is (source == "same_bytes")
    if restored:
        # The saved request keeps its own lineage (the old location) and recipe hash.
        saved_request = projected[0][2]
        assert saved_request.execution_recipe_hash == request.execution_recipe_hash
        assert binding_matches_request(binding, saved_request)
        np.testing.assert_array_equal(projected[0][3].mask, result.frame.mask)
    # A moved source never matches without equal recorded bytes.
    assert binding_matches_request({**binding, "source_sha256": "sha256:" + "b" * 64}, request) is False


def test_variant_scope_blocks_cached_projection_before_touching_editor(monkeypatch):
    from screen_selector.cv.auto_tune.background_projection import restore_background_result
    monkeypatch.setattr("screen_selector.cv.variant_lab.editor_scope.active_scope", lambda panel: object())
    assert restore_background_result(object(), None, None, None) is False
