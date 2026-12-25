"""Real CPU results and request isolation for selected-frame trial execution."""
from dataclasses import replace
import json
from types import SimpleNamespace
import time

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QImage

from runtime.qt_jobs import CancellationToken, JobRequest, JobCancelled
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.capture.application.temporal_reader import (
    CapturedFrameTemporalReader, TemporalInputEntry, TemporalInputSnapshot, DecodedFramePacket,
)
from screen_selector.cv.async_ops.processing import CVApplyRequest, readonly_image_snapshot
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot, LocalCVPanelSettingsPort
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from screen_selector.cv.frame_trials.execution import frame_request, run_frames, TrialWorkLifetime
from screen_selector.cv.frame_trials.store import FrameTrialStore


PARAMS = {"threshold1": 45, "threshold2": 135, "blur": 3, "aperture_size": 3,
          "l2gradient": False, "output_mode": ["binary"]}


def _request(kind):
    image = np.zeros((32, 40, 3), np.uint8)
    source = CVPanelInputSnapshot(image, (0., 0., 40., 32.), "original-source", 0, 0)
    spec = PipelineSpec(cv_mode="general", steps=[StepSpec("edge", "canny", params=PARAMS)])
    pipeline = json.dumps(serialize_pipeline_spec(spec)) if kind == "linear" else ""
    graph = json.dumps(serialize_graph_spec(pipeline_spec_to_graph_spec(spec))) if kind == "graph" else ""
    mode = "Edges" if kind == "single" else "Pipeline"
    ui_mode = "single_method" if kind == "single" else "pipeline_" + kind
    settings = LocalCVPanelSettingsPort(initial_parameters={"cv": {"app_mode": "general"}})
    recipe = DefaultCVPanelRecipePort().capture(
        panel=SimpleNamespace(settings_manager=settings.parameter_store), input_snapshot=source,
        mode=mode, ui_mode=ui_mode, params=PARAMS if kind == "single" else {},
        pipeline_json=pipeline, method_flow_json=graph, settings_snapshot={}, recipe_id="trial-template", presentation=False)
    return CVApplyRequest(image=readonly_image_snapshot(image), mode=mode, ui_mode=ui_mode,
                          pipeline_runtime="graph" if kind == "graph" else "linear" if kind == "linear" else "",
                          params_json=json.dumps(PARAMS if kind == "single" else {}), settings_json="{}", owner_id="main-roi",
                          execution_recipe_json=json.dumps(recipe.to_dict()), execution_recipe_hash=recipe.recipe_hash,
                          pipeline_json=pipeline, method_flow_json=graph, is_full_image=True,
                          roi_rect=source.rect, force_save=False, auto_save_on_apply=False, context_revision="trial")


def _source():
    images = []
    entries = []
    for index in range(3):
        image = np.zeros((32, 40, 3), np.uint8)
        cv2.rectangle(image, (3 + index * 4, 5), (24 + index * 3, 23), (220, 220, 220), -1)
        images.append(image)
        ref = SourceFrameRef("asset", "revision", index)
        entries.append(TemporalInputEntry(index, ref, TimelinePlacement("timeline", 1, "clip", index, ref)))
    return images, TemporalInputSnapshot("snapshot", tuple(entries), "timeline", 1)


def _token():
    return CancellationToken(JobRequest("job", "trial", 0, "trial", time.monotonic(), None))


@pytest.mark.parametrize("kind", ["single", "linear", "graph"])
def test_real_frame_trials_save_clear_reopen(tmp_path, qapp, kind):
    images, snapshot = _source()
    store = FrameTrialStore(tmp_path)
    template = _request(kind)
    before = template.execution_recipe_json
    run_id = store.create_run({"indices": [0, 1, 2], "recipe": template.execution_recipe().to_dict()})
    reader = CapturedFrameTemporalReader(lambda index, space: images[index])
    events = []
    manifest = run_frames(template, snapshot, reader, store, run_id, _token(), lambda *args: events.append(args))
    assert manifest["state"] == "completed"
    assert [row["frame_index"] for row in manifest["frames"]] == [0, 1, 2]
    assert len(events) == 3 and template.execution_recipe_json == before
    expected_images = []
    for index, raw in enumerate(images):
        expected = cv2.Canny(cv2.cvtColor(cv2.GaussianBlur(raw, (3, 3), 0), cv2.COLOR_BGR2GRAY), 45, 135)
        image = store.read_image(run_id, index).convertToFormat(QImage.Format.Format_Grayscale8)
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()]
        assert np.array_equal(pixels, expected)
        expected_images.append(image.copy())
    store.save_run(run_id)
    store.clear_run(run_id)
    store.close()
    reopened = FrameTrialStore(tmp_path)
    assert reopened.read_run(run_id)["saved"]
    for index, expected in enumerate(expected_images):
        assert reopened.read_image(run_id, index).convertToFormat(expected.format()) == expected
    reopened.close()


def test_roi_contract_and_cancel_keep_partial_result(tmp_path, qapp):
    images, snapshot = _source()
    template = replace(_request("single"), is_full_image=False, roi_rect=(2., 3., 12., 10.))
    packet = DecodedFramePacket(0, snapshot.entries[0].source_frame_ref, snapshot.entries[0].timeline_placement, images[0], "BGR")
    request = frame_request(template, packet, "run", 0)
    assert request.image.shape == (10, 12, 3)
    assert request.execution_recipe().inputs[0].shape == request.image.shape
    assert not request.image.flags.writeable and not request.force_save and request.persistence_admission is None
    store, token = FrameTrialStore(tmp_path), _token()
    run_id = store.create_run({"indices": [0, 1, 2]})
    with pytest.raises(JobCancelled):
        run_frames(template, snapshot, CapturedFrameTemporalReader(lambda index, space: images[index]),
                   store, run_id, token, lambda *args: token.cancel("test stop"))
    manifest = store.read_run(run_id)
    assert manifest["state"] == "cancelled" and len(manifest["frames"]) == 1
    store.close()


def test_batch_uses_each_frames_roi_without_changing_shared_recipe(tmp_path, qapp):
    images, snapshot = _source()
    template = replace(_request("single"), is_full_image=False, roi_rect=(2., 3., 12., 10.))
    overrides = {"asset@revision:1": (8., 4., 18., 16.), "asset@revision:2": (30., 20., 20., 20.)}
    store = FrameTrialStore(tmp_path)
    try:
        run_id = store.create_run({"indices": [0, 1, 2]})
        manifest = run_frames(template, snapshot, CapturedFrameTemporalReader(lambda index, space: images[index]),
                              store, run_id, _token(), lambda *args: None, roi_rects=overrides)
        assert manifest["state"] == "partial"
        np.testing.assert_equal(store.read_result(run_id, 0).input_image, images[0][3:13, 2:14])
        np.testing.assert_equal(store.read_result(run_id, 1).input_image, images[1][4:20, 8:26])
        assert manifest["frames"][2]["status"] == "failed"
        assert manifest["frames"][2]["image"] is None
        assert template.roi_rect == (2., 3., 12., 10.)
    finally:
        store.close()


def test_executor_failure_is_retained_without_an_invented_preview(tmp_path, qapp, monkeypatch):
    import screen_selector.cv.frame_trials.execution as execution
    images, snapshot = _source()
    store = FrameTrialStore(tmp_path)
    run_id = store.create_run({"indices": [0, 1, 2]})
    def fail(*args):
        raise RuntimeError("configured runtime unavailable")
    monkeypatch.setattr(execution, "execute_cv_apply_request", fail)
    with pytest.raises(RuntimeError, match="configured runtime unavailable"):
        run_frames(_request("single"), snapshot,
                   CapturedFrameTemporalReader(lambda index, space: images[index]),
                   store, run_id, _token(), lambda *args: None)
    manifest = store.read_run(run_id)
    assert manifest["state"] == "failed"
    assert len(manifest["frames"]) == 1
    assert manifest["frames"][0]["image"] is None
    assert manifest["frames"][0]["error"] == "configured runtime unavailable"
    store.close()


def test_session_files_are_released_only_after_last_worker_drains(tmp_path, qapp):
    from threading import Event, Thread
    store = FrameTrialStore(tmp_path)
    lifetime = TrialWorkLifetime(store)
    entered, release = Event(), Event()
    def work(token):
        entered.set()
        assert release.wait(5)
        return store.create_run({"indices": []})
    worker = Thread(target=lambda: lifetime.execute(work, _token()))
    worker.start()
    assert entered.wait(5)
    lifetime.close()
    assert not store._closed
    release.set()
    worker.join(5)
    assert not worker.is_alive() and store._closed


def test_ordinary_result_pruning_never_claims_preview_store(tmp_path, qapp):
    from screen_selector.cv.result_store.retention import preview_cv_result_prune
    store = FrameTrialStore(tmp_path / "frame_trials")
    run_id = store.create_run({"indices": []})
    plan = preview_cv_result_prune(tmp_path, max_sessions=0, minimum_retained=0, grace_period_hours=0)
    assert plan.candidate_count == 0
    assert not plan.issues
    assert store.inspect_run(run_id)["state"] == "running"
    store.close()
