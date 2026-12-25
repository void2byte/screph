"""Public plugin reads final CV contours without borrowing owner state."""
from dataclasses import replace
import json
from types import SimpleNamespace as NS
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget

from mode_plugins.owner_adapter import owner_service
from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
from screen_selector.cv.methods.core.spatial import CVSpatialState
from screen_selector.cv.methods.core.types import CVFrame, CVResultStatus
from screen_selector.cv.panel.context_ports import CallbackResultPort
from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from screen_selector.cv.panel.plugin_results import CVResultsService
from screen_selector.cv.panel.result_observation import remember_accepted_result
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec, serialize_pipeline_spec
from screen_selector.cv.pipeline.result_identity import publish_apply_identity
from test_cv_apply_jobs import _request


@pytest.fixture
def published(qtbot):
    panel = QWidget()
    qtbot.addWidget(panel)
    token = {"source_ref": "fixture-source", "source_revision": 2, "context_revision": 3}
    request = replace(_request(), automatic_revision=7, input_token_json=json.dumps(token),
                      roi_rect=(10, 20, 32, 32))
    contour = np.array([[[2, 3]], [[8, 3]], [[8, 12]], [[2, 12]]], dtype=np.int32)
    frame = CVFrame(image=np.zeros((32, 32, 3), dtype=np.uint8),
                    mask=np.zeros((32, 32), dtype=np.uint8), contours=[contour], status=CVResultStatus.OK)
    worker = CVApplyWorkerResult(request, frame)
    canvas = NS(data_manager=NS(current_project_id="plugin-project"), _project_generation=4)
    panel.mw = NS(canvas_controller=canvas)
    panel.execution_context = NS(owner_id=request.owner_id, method_catalog_mode="general", method_catalog_submode="default")
    panel.context_ports = NS(jobs=NS(is_running=False), result=CallbackResultPort())
    panel.current_selection_context_token = lambda: NS(stable_key=request.context_revision)
    panel.roi_source_router = NS(descriptor=NS(available=True, token=NS(to_dict=lambda: dict(token))))
    panel.automatic_compute = NS(revision=7)
    panel._runtime_algo_mode_override = "Edges"
    panel.method_params_editor = NS(get_params=lambda: {})
    panel._last_execution_recipe_hash = request.execution_recipe_hash
    panel.last_roi = request.image
    panel.last_mask = frame.mask
    state = NS(active=True)

    def guard():
        if not state.active:
            raise RuntimeError("extension_context_inactive")

    def publish(worker=worker, job_id="completed-job"):
        panel._last_execution_recipe_hash = worker.request.execution_recipe_hash
        panel.last_mask = worker.frame.mask
        panel.last_roi = worker.request.image
        publish_apply_identity(panel, worker.request, job_id, worker.frame)
        panel._result_publication_mask = panel.last_mask
        panel._result_publication_roi = panel.last_roi
        panel.context_ports.result.publish(worker)
        remember_accepted_result(panel, worker.request, NS(value=worker, request=NS(job_id=job_id)))

    publish()
    return NS(panel=panel, state=state, token=token, request=request, worker=worker,
              frame=frame, contour=contour, publish=publish, canvas=canvas,
              port=owner_service(panel, "cv.results", guard=guard))


def test_snapshot_is_exact_detached_publication_and_never_computes(published):
    p = published
    result = p.port.snapshot()
    assert result["job_id"] == "completed-job" and result["result_id"] == "completed-job:result"
    assert result["project_id"] == "plugin-project" and result["project_generation"] == 4
    assert result["recipe_hash"] == p.request.execution_recipe_hash
    assert result["roi_rect"] == [10, 20, 32, 32] and result["coordinates"] == "base_roi_px"
    assert result["contours"] == [{"index": 0, "polygon": [[2., 3.], [8., 3.], [8., 12.], [2., 12.]],
                                   "bbox": [2, 3, 7, 10], "largest_dimension_px": 10}]
    assert not result["image"].flags.writeable
    assert not np.shares_memory(result["image"], p.request.image)
    with pytest.raises(ValueError):
        result["image"][0, 0, 0] = 255
    # Even an intentional writeability override cannot reach the owner image.
    result["image"].setflags(write=True)
    result["image"][0, 0, 0] = 255
    result["contours"][0]["polygon"][0][0] = 1000
    result["input"]["source_revision"] = 999
    again = p.port.snapshot()
    assert again["image"][0, 0, 0] == 0 and again["contours"][0]["polygon"][0] == [2., 3.]
    assert again["input"]["source_revision"] == 2
    assert p.port.is_current(result["snapshot_id"])
    assert p.panel.context_ports.result.last_result is p.worker


@pytest.mark.parametrize("change", ["source", "roi", "material", "project", "generation", "owner",
    "context", "canvas", "params", "parameter_revision", "editing", "busy", "shutdown", "unmount",
    "display_replaced", "worker_replaced", "frame_failed", "recipe"])
def test_rejects_stale_busy_and_revoked_scope(published, change):
    p = published
    snapshot = p.port.snapshot()
    if change in {"source", "roi", "material"}:
        p.token[{"source": "source_revision", "roi": "context_revision", "material": "material_revision"}[change]] = 100
    elif change == "project":
        p.canvas.data_manager.current_project_id = "other-project"
    elif change == "generation":
        p.canvas._project_generation += 1
    elif change == "owner":
        p.panel.execution_context.owner_id = "another-owner"
    elif change == "context":
        p.panel.execution_context.method_catalog_submode = "another-context"
    elif change == "canvas":
        p.panel.mw.canvas_controller = NS(data_manager=p.canvas.data_manager)
    elif change == "params":
        p.panel.method_params_editor.get_params = lambda: {"threshold": 99}
    elif change == "parameter_revision":
        p.panel.automatic_compute.revision += 1
    elif change == "editing":
        p.panel._selection_context_status = "editing"
    elif change == "busy":
        p.panel.context_ports.jobs.is_running = True
    elif change == "shutdown":
        p.panel._cv_shutdown = True
    elif change == "unmount":
        p.state.active = False
    elif change == "display_replaced":
        p.panel.last_mask = np.zeros_like(p.panel.last_mask)
    elif change == "worker_replaced":
        p.panel.context_ports.result.last_result = replace(p.worker)
    elif change == "frame_failed":
        p.frame.status = CVResultStatus.RUNTIME_ERROR
    elif change == "recipe":
        p.panel._last_execution_recipe_hash = "another-recipe"
    for call in (p.port.snapshot, lambda: p.port.is_current(snapshot["snapshot_id"])):
        with pytest.raises((ValueError, RuntimeError)):
            call()


def test_worker_finish_without_final_publication_is_unavailable(published):
    p = published
    p.panel._published_result_observation = None
    with pytest.raises(ValueError, match="unavailable"):
        p.port.snapshot()


def test_maps_working_contours_back_to_exact_request_pixels(published):
    p = published
    p.frame.data = {"spatial": CVSpatialState.from_data({
        "base_to_current": [[2, 0, 0], [0, 2, 0], [0, 0, 1]],
        "current_to_base": [[.5, 0, 0], [0, .5, 0], [0, 0, 1]],
        "base_shape": [32, 32, 3], "current_shape": [64, 64, 3], "spatial_generation": 1,
    }).to_data()}
    p.frame.contours = [p.contour * 2]
    assert p.port.snapshot()["contours"][0]["bbox"] == [2, 3, 7, 10]


def test_pipeline_final_contours_already_in_base_space_are_not_remapped_twice(published):
    p = published
    p.frame.data = {"spatial": CVSpatialState.from_data({
        "base_to_current": [[2, 0, 0], [0, 2, 0], [0, 0, 1]],
        "current_to_base": [[.5, 0, 0], [0, .5, 0], [0, 0, 1]],
        "base_shape": [32, 32, 3], "current_shape": [64, 64, 3], "spatial_generation": 1,
    }).to_data(), "payload_space": "base_roi", "payload_spaces": {"contours": "base_roi"}}
    p.frame.image = np.zeros((64, 64, 3), dtype=np.uint8)
    assert p.port.snapshot()["contours"][0]["bbox"] == [2, 3, 7, 10]


def test_pipeline_draft_change_invalidates_publication_even_without_auto_revision(published):
    p = published
    spec = PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
    request = replace(p.request, mode="Pipeline", ui_mode="pipeline_linear",
                      pipeline_json=json.dumps(serialize_pipeline_spec(spec)))
    p.panel.mode_box = QComboBox(p.panel)
    p.panel.mode_box.addItem("pipeline")
    p.panel.mode_box.setItemData(0, "pipeline_linear", MODE_KEY_ROLE)
    p.panel._runtime_algo_mode_override = "Pipeline"
    p.panel.pipeline_editor = NS(get_spec=lambda: spec)
    p.publish(replace(p.worker, request=request))
    result = p.port.snapshot()
    spec.steps[0].params = {"threshold1": 100}
    with pytest.raises(RuntimeError, match="stale"):
        p.port.is_current(result["snapshot_id"])


def test_saved_manual_projection_uses_published_worker_and_original_revision(published):
    p = published
    projected = replace(p.worker, request=replace(p.request, automatic_revision=-1))
    p.publish(projected)
    remember_accepted_result(p.panel, p.request, NS(value=p.worker, request=NS(job_id="completed-job")))
    assert p.port.snapshot()["parameter_revision"] == 7
    p.panel.automatic_compute.revision = 8
    with pytest.raises(RuntimeError, match="stale"):
        p.port.snapshot()


def test_new_publication_retires_old_snapshot(published):
    p = published
    old = p.port.snapshot()["snapshot_id"]
    p.publish(job_id="another-completed-job")
    assert not p.port.is_current(old)
    assert p.port.snapshot()["job_id"] == "another-completed-job"


@pytest.mark.parametrize("case", ["contours", "points", "nonfinite", "mapping", "missing"])
def test_output_limits_and_unavailable_are_explicit(published, monkeypatch, case):
    from screen_selector.cv.panel import plugin_results
    p = published
    if case == "contours":
        monkeypatch.setattr(plugin_results, "MAX_CONTOURS", 0)
    elif case == "points":
        monkeypatch.setattr(plugin_results, "MAX_POINTS", 2)
    elif case == "nonfinite":
        p.frame.contours = [np.array([[1., np.inf]])]
    elif case == "mapping":
        p.frame.image = np.zeros((64, 64, 3), dtype=np.uint8)
    else:
        p.frame.contours = None
    with pytest.raises(ValueError):
        p.port.snapshot()


def test_successful_empty_output_is_not_unavailable(published):
    published.frame.contours = []
    published.frame.status = CVResultStatus.OK_EMPTY
    published.publish()
    assert published.port.snapshot()["contours"] == []


def test_gui_thread_is_required_before_reading_owner(published):
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(RuntimeError, match="gui_thread"):
            pool.submit(published.port.snapshot).result()


def test_real_workspace_host_advertises_port_and_revokes_before_shutdown(published):
    from application_plugins.api import PluginContribution, PluginHandle
    from screen_selector.cv.panel.plugin_host import install_cv_plugins
    p = published
    QVBoxLayout(p.panel)
    saved = {}

    def install(host):
        saved["description"] = host.describe()
        saved["port"] = host.service("cv.results")
        return PluginHandle()

    host = install_cv_plugins(p.panel, contributions=[PluginContribution("test.results", "Results", install)])
    try:
        assert not host.errors
        assert "cv.results" in saved["description"]["services"]
        assert saved["description"]["ports"]["cv.results"]["access"] == "read_only_published_result"
        result = saved["port"].snapshot()
        assert result["job_id"] == "completed-job"
    finally:
        host.shutdown()
    with pytest.raises(RuntimeError, match="inactive"):
        saved["port"].is_current(result["snapshot_id"])
