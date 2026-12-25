"""Real CPU CV and durable project seams exercised on Linux without widgets."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import time

import cv2
import numpy as np
import pytest

from project_core.storage import ArtifactStore
from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.async_ops.processing import CVApplyRequest, execute_cv_apply_request
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.pipeline.models import PipelineSpec, serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from screen_selector.cv.result_store.contracts import ConfigSnapshot, ResultManifest
from screen_selector.cv.result_store.recipe_persistence import (
    CVRecipePersistenceError, load_codegen_recipe_ir_from_run, load_verified_recipe_for_run,
)
from screen_selector.cv.result_store.store import save_result
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.cv.task_catalog.builtins import build_builtin_task_catalog
from screen_selector.cv.task_catalog.service import TaskCatalogService
from screen_selector.selector.project_io import file_ops
from screen_selector.selector.project_io.scanner import ProjectScanner


def _scene(seed, *, gray=False):
    # Distinct color channels catch accidental RGB/BGR reinterpretation.
    image = np.random.default_rng(seed).integers(0, 18, (48, 64, 3), dtype=np.uint8)
    image[7:36, 10:51] = (40, 180, 230)
    image[17:29, 23:37] = (240, 80, 20)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if gray else image


def _catalog_draft(*, graph=False):
    return TaskCatalogService(build_builtin_task_catalog()).create_native_draft(
        "cv.extract_text" if graph else "cv.detect_edges_contours",
        recipe_id=("cv.recipe.extract_text.ocr_cleanup_graph" if graph else
                   "cv.recipe.detect_edges_contours.canny"),
    )


def _capture(spec, image, *, origin=(0, 0), recipe_id="linux-source"):
    linear = isinstance(spec, PipelineSpec)
    payload = serialize_pipeline_spec(spec) if linear else serialize_graph_spec(spec)
    snapshot = CVPanelInputSnapshot(
        image=image, rect=(*origin, image.shape[1], image.shape[0]),
        canonical_source_ref="source:unicode-project", source_revision=3, context_revision=7,
    )
    recipe = DefaultCVPanelRecipePort().capture(
        panel=object(), input_snapshot=snapshot, mode="Pipeline",
        ui_mode="pipeline_linear" if linear else "pipeline_graph", params={},
        pipeline_json=json.dumps(payload) if linear else "",
        method_flow_json="" if linear else json.dumps(payload), settings_snapshot={},
        recipe_id=recipe_id, presentation=False,
    )
    return recipe, payload


def _run(spec, image, *, origin=(0, 0), recipe_id="linux-source"):
    recipe, payload = _capture(spec, image, origin=origin, recipe_id=recipe_id)
    frozen = image.copy()
    frozen.flags.writeable = False
    request = CVApplyRequest(
        image=frozen, mode="Pipeline", ui_mode="pipeline_linear", pipeline_runtime="frame",
        params_json="{}", settings_json="{}", owner_id="linux-source-test",
        execution_recipe_json=json.dumps(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash,
        pipeline_json=json.dumps(payload), roi_rect=(*origin, image.shape[1], image.shape[0]),
        context_revision="source:3:7", is_full_image=origin == (0, 0),
    )
    job = JobRequest(job_id=recipe_id, operation="cv_apply", generation=1,
                     context_revision=request.context_revision,
                     created_monotonic=time.monotonic(), deadline_monotonic=None)
    result = execute_cv_apply_request(job, CancellationToken(job), request)
    assert result.frame.normalized_status().value == "ok"
    return recipe, payload, result.frame


@pytest.mark.parametrize("graph", [False, True], ids=["linear", "graph"])
def test_catalog_identity_does_not_qualify_uncaptured_implementation(graph):
    # OCR graph is captured only; no OCR provider or model is launched.
    recipe, _ = _capture(_catalog_draft(graph=graph), _scene(9))
    assert recipe.reproducibility["catalog_binding"]["state"] == "resolved"
    assert recipe.reproducibility["catalog_identity"] != "unresolved"
    assert "implementation_identity_unresolved" in recipe.reproducibility["issues"]
    assert recipe.reproducibility["status"] == "non_reproducible"
    snapshot = ConfigSnapshot.from_dict(build_config_snapshot(
        mode="Pipeline", applied_config={"execution_recipe_graph": recipe.to_dict()},
    ).to_dict())
    assert snapshot.reproducibility_status == "non_reproducible"


@pytest.mark.skipif(sys.platform != "linux", reason="Requires native Linux case-sensitive project rename")
@pytest.mark.parametrize("gray,origin", [(False, (0, 0)), (True, (5, 7))],
                         ids=["full-bgr", "roi-gray"])
def test_real_canny_run_save_rename_copy_keeps_pixels_recipe_and_source(tmp_path, gray, origin):
    from test_automation_project_cv import _project

    root = tmp_path / "Проекты с пробелом" / "CaseProject"
    root.mkdir(parents=True)
    project = _project(root)
    project_payload = json.loads(project.read_bytes())
    artifact_root = root / project_payload["artifact_root"]
    image = _scene(33, gray=gray)
    if origin != (0, 0):
        image = image[7:43, 5:57]
    before = image.copy()
    spec = _catalog_draft()
    blurred = cv2.GaussianBlur(image, (3, 3), 0)
    expected_gray = blurred if gray else cv2.cvtColor(blurred, cv2.COLOR_BGR2GRAY)
    expected = cv2.Canny(expected_gray, 50, 150)
    run_ids, recipe_hashes = [], []
    for index in range(3):
        recipe, payload, frame = _run(spec, image, origin=origin, recipe_id=f"repeat-{index}")
        np.testing.assert_array_equal(image, before)
        np.testing.assert_array_equal(frame.mask, expected)
        assert frame.metrics["compiled_plan_digest"] == recipe.execution_settings["compiled_plan_digest"]
        snapshot = build_config_snapshot(mode="Pipeline", applied_config={
            "linear_pipeline": payload, "execution_recipe_graph": recipe.to_dict(),
        })
        saved = save_result(
            "linux-source", dict(x=origin[0], y=origin[1], w=image.shape[1], h=image.shape[0],
                                 source_image_id="source:unicode-project"),
            {"type": "pipeline", "mode_key": "Pipeline"}, frame.mask, frame.contours,
            frame.metrics, source_image=image, config_snapshot=snapshot.to_dict(),
            primary_output_kind="mask", session_dir=artifact_root,
        )
        np.testing.assert_array_equal(cv2.imread(str(saved.mask_path), cv2.IMREAD_GRAYSCALE), expected)
        manifest = ResultManifest.from_dict(json.loads(saved.manifest_path.read_bytes()))
        run = manifest.cv_runs[-1]
        assert run.status == "completed_non_reproducible"
        store = ArtifactStore(artifact_root)
        assert load_verified_recipe_for_run(store, run).recipe_hash == recipe.recipe_hash
        with pytest.raises(CVRecipePersistenceError, match="not codegen-ready"):
            load_codegen_recipe_ir_from_run(store, run)
        run_ids.append(run.run_id)
        recipe_hashes.append(recipe.recipe_hash)
    assert len(set(run_ids)) == len(set(recipe_hashes)) == 3
    project_payload["cv_result_manifest_path"] = saved.manifest_path.relative_to(root).as_posix()
    project_payload["regions"] = {"saved-edges": {"cv_run_id": run_ids[-1]}}
    project.write_text(json.dumps(project_payload, ensure_ascii=False), encoding="utf-8")
    artifact_bytes = {path.relative_to(artifact_root): path.read_bytes()
                      for path in artifact_root.rglob("*") if path.is_file() and not path.name.endswith(".lock")}
    scanner = ProjectScanner(tmp_path)
    renamed = Path(file_ops.rename_project(scanner.entry_from_path(project), "caseproject"))
    copied = Path(file_ops.duplicate_project(scanner.entry_from_path(renamed), "Копия проект"))
    assert renamed.parent.name == "caseproject" and copied.parent.name == "Копия_проект"
    identities = []
    for current in (renamed, copied):
        current_payload = json.loads(current.read_bytes())
        identities.append(current_payload["project_info"]["project_id"])
        current_root = current.parent / current_payload["artifact_root"]
        for ref, content in artifact_bytes.items():
            assert (current_root / ref).read_bytes() == content
        restored = ResultManifest.from_dict(json.loads(
            (current.parent / current_payload["cv_result_manifest_path"]).read_bytes()))
        assert [run.run_id for run in restored.cv_runs] == run_ids
        for run, digest in zip(restored.cv_runs, recipe_hashes):
            assert load_verified_recipe_for_run(ArtifactStore(current_root), run).recipe_hash == digest
    assert identities[0] == project_payload["project_info"]["project_id"]
    assert identities[1] != identities[0]
    assert not list(root.parent.glob(".p[cr]-*"))


def test_mjpg_unicode_video_decodes_distinct_frames_and_canny_uses_each(tmp_path):
    path = tmp_path / "Видео с пробелом" / "Scene.AVI"
    path.parent.mkdir()
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 12.0, (64, 48))
    try:
        assert writer.isOpened(), "Linux native MJPG encoder is unavailable"
        for index in range(4):
            image = np.zeros((48, 64, 3), np.uint8)
            image[8:32, 6 + index * 7:20 + index * 7] = (20, 170, 240)
            writer.write(image)
    finally:
        writer.release()
    decoder = cv2.VideoCapture(str(path))
    try:
        assert decoder.isOpened(), "Linux native MJPG decoder is unavailable"
        digests = []
        for index in range(4):
            ok, image = decoder.read()
            assert ok and image.shape == (48, 64, 3)
            recipe, _, frame = _run(_catalog_draft(), image, recipe_id=f"video-{index}")
            expected = cv2.Canny(cv2.cvtColor(cv2.GaussianBlur(image, (3, 3), 0), cv2.COLOR_BGR2GRAY), 50, 150)
            np.testing.assert_array_equal(frame.mask, expected)
            digests.append(hashlib.sha256(frame.mask.tobytes()).hexdigest())
            assert recipe.inputs[0].shape == image.shape
        assert len(set(digests)) == 4
        assert not decoder.read()[0]
    finally:
        decoder.release()


@pytest.mark.parametrize("recipe_status,issues", [
    ("reproducible", ["implementation_identity_unresolved"]),
    ("non_reproducible", []),
], ids=["pre-fix-claim", "manifest-status-conflict"])
def test_pre_fix_catalog_result_remains_readable_but_is_not_codegen_qualified(
    tmp_path, recipe_status, issues,
):
    image = _scene(72)
    recipe, payload, frame = _run(_catalog_draft(), image)
    # Reconstruct the exact contradictory claim emitted before this fix. Do not
    # modify an already-published recipe or manufacture implementation evidence.
    recipe = replace(recipe, reproducibility={
        **recipe.reproducibility, "status": recipe_status, "issues": issues,
    })
    snapshot = build_config_snapshot(mode="Pipeline", applied_config={
        "linear_pipeline": payload, "execution_recipe_graph": recipe.to_dict(),
    })
    saved = save_result(
        "pre-fix", dict(x=0, y=0, w=64, h=48),
        {"type": "pipeline", "mode_key": "Pipeline"}, frame.mask, frame.contours,
        frame.metrics, source_image=image, config_snapshot=snapshot.to_dict(),
        primary_output_kind="mask", session_dir=tmp_path,
    )
    manifest = ResultManifest.from_dict(json.loads(saved.manifest_path.read_bytes()))
    run = manifest.cv_runs[0]
    assert run.metadata["reproducibility_status"] == recipe_status
    # A current run with conflicting manifest metadata must also fail closed.
    run.metadata["reproducibility_status"] = "reproducible"
    store = ArtifactStore(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*")
              if path.is_file() and not path.name.endswith(".lock")}
    restored = load_verified_recipe_for_run(store, run)
    assert restored.recipe_hash == recipe.recipe_hash
    assert restored.reproducibility["catalog_binding"]["state"] == "resolved"
    with pytest.raises(CVRecipePersistenceError, match="not codegen-ready"):
        load_codegen_recipe_ir_from_run(store, run)
    for status in ("non_reproducible", "lineage_unknown", "future_status", ""):
        run.metadata["reproducibility_status"] = status
        with pytest.raises(CVRecipePersistenceError, match="not codegen-ready"):
            load_codegen_recipe_ir_from_run(store, run)
    assert all(path.read_bytes() == content for path, content in before.items())
