"""Frozen ROI evidence cannot be redirected by a later UI selection."""

import json
import hashlib
import time
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.async_ops.processing import (
    CVApplyRequest, execute_cv_apply_request, readonly_image_snapshot,
)
from screen_selector.cv.auto_tune.background_contracts import (
    BackgroundCVInput, BackgroundCVTarget, canonical_json,
)
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.pipeline.spec_identity import CVCatalogBinding
from screen_selector.cv.results import cv_saver
from screen_selector.shared.selection_context import SelectionContextToken


@pytest.fixture
def completed_roi(tmp_path):
    return make_completed_roi(tmp_path)


def make_completed_roi(tmp_path, *, source_sha256=""):
    """A real completed Edges run; ``source_sha256`` records the source digest."""
    pixels = np.full((48, 64, 3), (35, 80, 125), dtype=np.uint8)
    cv2.rectangle(pixels, (13, 12), (26, 22), (240, 240, 240), -1)
    rgb = cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB)
    canonical = QImage(rgb.data, 64, 48, rgb.strides[0], QImage.Format.Format_RGB888).copy()
    context = SelectionContextToken(
        project_ref="project-A", element_id="A", geometry_revision=3,
        source_revision=7, source_ref="source-A", frame_ref="frame-A",
    )
    geometry = {"shape": "rect", "bounds": {"x": 8, "y": 7, "w": 24, "h": 20}}
    token = {
        "canonical_source_ref": "source-A", "geometry": [64, 48],
        "roi_window_px": {"x": 8, "y": 7, "w": 24, "h": 20},
        "selection_context": context.to_dict(), "selection_geometry": geometry,
    }
    if source_sha256:
        token["canonical_source_sha256"] = source_sha256
    snapshot = CVPanelInputSnapshot(
        image=readonly_image_snapshot(pixels[7:27, 8:32]), rect=(8, 7, 24, 20),
        canonical_source_ref="source-A", source_revision=7, context_revision=2,
        roi_input_token=token, selection_geometry=geometry,
    )
    target = BackgroundCVTarget(
        "request-A", "A", "uuid-A", 1, "project-A", str(tmp_path / "session-A"),
        canonical_json(context.to_dict()), canonical_json(geometry), "{}", "{}", "{}",
    )
    params = {"threshold1": 20, "threshold2": 60, "blur": 0, "output_mode": ["binary"]}
    recipe = DefaultCVPanelRecipePort._builder_for_mode(AppMode.GENERAL).build_single(
        recipe_id=target.owner_id, cv_mode="general", lineage=snapshot.lineage,
        input_contract=snapshot.recipe_input(), method_key="Edges", params=params,
        settings_snapshot={}, reproducibility=CVCatalogBinding().to_reproducibility(),
    )
    request = CVApplyRequest(
        image=snapshot.image, mode="Edges", ui_mode="single_method", pipeline_runtime="",
        params_json=canonical_json(params), settings_json="{}", owner_id=target.owner_id,
        execution_recipe_json=canonical_json(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash,
        roi_rect=snapshot.rect, context_revision=context.stable_key,
        input_token_json=canonical_json(token),
    )
    frozen = BackgroundCVInput(
        target, snapshot, canonical, snapshot.image, snapshot.image, "Edges",
        canonical_json(params), "{}", "general", {}, "{}", None, None,
    )
    job = JobRequest("test-A", "cv_apply", 1, context.stable_key, time.monotonic(), None)
    result = execute_cv_apply_request(job, CancellationToken(job), request)
    return frozen, request, result, pixels


def test_persists_original_roi_with_another_active_selection(completed_roi, tmp_path):
    frozen, request, result, pixels = completed_roi
    # Active UI state is deliberately unrelated. It is not a saver dependency.
    active = SimpleNamespace(element="B", session=tmp_path / "session-B", params={"threshold1": 199})
    checks = []
    def validate():
        checks.append(active.element)
        return SimpleNamespace(id="A")
    prepared = cv_saver.persist_background_cv_bundle(
        frozen=frozen, request=request, result=result, validate_target=validate,
    )
    assert checks == ["B", "B"]
    assert not active.session.exists()
    assert prepared.metadata["element_id"] == "A"
    assert prepared.metadata["mode"] == "Edges"
    assert prepared.metadata["artifact_root"] == str(tmp_path / "session-A" / "cv_artifacts")
    assert prepared.execution_recipe_hash == request.execution_recipe_hash
    assert prepared.entry.cv_run_id == prepared.run_id
    assert prepared.entry.cv_metadata["spatial_provenance"]["selection_context"]["frame_ref"] == "frame-A"
    assert prepared.metadata["config_snapshot"]["single_method_params"]["threshold1"] == 20
    rgba = ImageArtifactReader().rgba(prepared.metadata["canonical_source_image_path"])
    np.testing.assert_array_equal(rgba[:, :, :3], cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB))
    roi = ImageArtifactReader().rgba(prepared.metadata["source_image_path"])
    np.testing.assert_array_equal(roi[:, :, :3], rgba[7:27, 8:32, :3])
    assert active.params == {"threshold1": 199}


def test_balanced_png_keeps_rgba_original_identity_and_recipe(completed_roi):
    frozen, request, result, _ = completed_roi
    canonical = frozen.canonical_image.convertToFormat(QImage.Format.Format_RGBA8888)
    # Hidden RGB must survive lossless source publication too.
    canonical.setPixelColor(0, 0, QColor(12, 34, 56, 0))
    original_png = cv_saver.qimage_to_png_bytes(canonical)
    original_digest = "sha256:" + hashlib.sha256(original_png).hexdigest()
    token = {**frozen.input_snapshot.roi_input_token_payload(),
             "canonical_source_sha256": original_digest}
    snapshot = replace(frozen.input_snapshot, canonical_source_sha256=original_digest,
                       roi_input_token=token)
    request = replace(request, input_token_json=canonical_json(snapshot.roi_input_token_payload()))
    frozen = replace(frozen, input_snapshot=snapshot, canonical_image=canonical)
    result = replace(result, request=request)

    prepared = cv_saver.persist_background_cv_bundle(
        frozen=frozen, request=request, result=result, validate_target=lambda: None,
    )
    metadata = prepared.metadata
    source_path = metadata["canonical_source_image_path"]
    actual = ImageArtifactReader().rgba(source_path, verify=True)
    expected = np.frombuffer(canonical.constBits(), dtype=np.uint8).reshape(48, 64, 4)
    np.testing.assert_array_equal(actual, expected)
    from pathlib import Path
    source_bytes = Path(source_path).read_bytes()
    actual_digest = hashlib.sha256(source_bytes).hexdigest()
    assert metadata["canonical_source_sha256"].removeprefix("sha256:") == actual_digest
    assert metadata["canonical_source_asset"]["sha256"].removeprefix("sha256:") == actual_digest
    assert metadata["canonical_source_asset"]["metadata"]["source_identity_sha256"] == original_digest
    assert metadata["config_snapshot"]["metadata"]["roi_input_provenance"]["canonical_source_sha256"] == original_digest
    assert prepared.execution_recipe_hash == request.execution_recipe_hash
    restored = json.loads(Path(metadata["execution_recipe_path"]).read_text(encoding="utf-8"))
    assert restored == request.execution_recipe().to_dict()


def test_stale_target_before_write_creates_no_bundle(completed_roi, tmp_path):
    frozen, request, result, _ = completed_roi
    def stale():
        raise ValueError("target_removed")
    with pytest.raises(ValueError, match="target_removed"):
        cv_saver.persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=stale)
    assert not (tmp_path / "session-A").exists()


def test_target_changed_during_write_returns_no_prepared_publication(completed_roi, monkeypatch):
    frozen, request, result, _ = completed_roi
    current = True
    writer = cv_saver._persist_cv_bundle
    def invalidate(inputs):
        nonlocal current
        metadata = writer(inputs)
        current = False
        return metadata
    monkeypatch.setattr(cv_saver, "_persist_cv_bundle", invalidate)
    def validate():
        if not current:
            raise ValueError("target_geometry_changed")
    with pytest.raises(ValueError, match="target_geometry_changed"):
        cv_saver.persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=validate)


@pytest.mark.parametrize("change", ["owner", "pixels", "token", "result", "failed_frame"])
def test_rejects_mismatched_or_failed_execution_before_write(completed_roi, tmp_path, change):
    frozen, request, result, _ = completed_roi
    if change == "owner":
        request = replace(request, owner_id="background-roi:B")
    elif change == "pixels":
        request = replace(request, image=readonly_image_snapshot(np.zeros_like(request.image)))
    elif change == "token":
        token = request.roi_input_token()
        token["roi_window_px"]["x"] += 1
        request = replace(request, input_token_json=canonical_json(token))
    elif change == "failed_frame":
        result.frame.status = "runtime_error"
    if change not in {"result", "failed_frame"}:
        result = replace(result, request=request)
    elif change == "result":
        result = replace(result, request=replace(request, owner_id="background-roi:B"))
    with pytest.raises(ValueError):
        cv_saver.persist_background_cv_bundle(frozen=frozen, request=request, result=result, validate_target=lambda: None)
    assert not (tmp_path / "session-A").exists()
