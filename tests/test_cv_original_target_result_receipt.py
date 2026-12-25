"""Saved manual projection preserves the request's freshness evidence."""
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import numpy as np
import pytest

from runtime.qt_jobs import JobResult, JobStatus
from screen_selector.cv.async_ops.processing import CVApplyPublication, CVApplyWorkerResult
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.panel import apply_handler, result_observation
from test_cv_apply_jobs import _request


@pytest.mark.parametrize("projected,editor_matches", [(True, True), (False, True), (True, False)])
def test_saved_manual_projection_retains_revision_and_rejects_stale_changes(
        monkeypatch, projected, editor_matches):
    from screen_selector.cv.async_ops import original_target
    from screen_selector.selector.application import background_cv_publication
    from screen_selector.cv.results import cv_saver
    admission = NS(replace_image_path="", target=NS(editor_before_json="original"))
    request = replace(_request(), mode="Edges", ui_mode="single_method",
                      automatic=False, automatic_revision=17, persistence_admission=admission)
    mask = np.array([[0, 255], [255, 0]], dtype=np.uint8)
    worker = CVApplyWorkerResult(request, CVFrame(mask=mask), prepared_bundle=NS(metadata={}))
    result = JobResult(request=NS(job_id="saved-manual-job"), status=JobStatus.SUCCEEDED, value=worker)
    panel = NS(mw=object(), _accepted_apply_receipt=None,
        execution_context=NS(owner_id=request.owner_id),
        current_selection_context_token=lambda: NS(stable_key=request.context_revision),
        _last_execution_recipe_hash=request.execution_recipe_hash,
        automatic_compute=NS(revision=17, notify_completed=lambda *args: None),
        method_params_editor=NS(get_params=lambda: json.loads(request.params_json)))
    events = []
    monkeypatch.setattr(original_target, "request_guard", lambda *_: NS(validate=lambda: events.append("validate")))
    monkeypatch.setattr(original_target, "editor_identity", lambda _: "original" if editor_matches else "changed")
    monkeypatch.setattr(background_cv_publication, "publish_background_cv_result", lambda *a, **k: events.append("saved"))
    monkeypatch.setattr(cv_saver, "_emit_result_persisted", lambda *a: None)
    monkeypatch.setattr(result_observation, "get_current_algo_mode_key", lambda _: "Edges")
    monkeypatch.setattr(result_observation, "get_current_algo_ui_mode", lambda _: "single_method")

    def project(target, projected_result, projected_request):
        assert projected_request.automatic_revision == -1
        assert projected_request.persistence_admission is None
        if projected:
            result_observation.remember_accepted_result(target, projected_request, projected_result)
        return CVApplyPublication(projected, "published" if projected else "stale")
    monkeypatch.setattr(apply_handler, "_handle_apply_job_result", project)
    publication = apply_handler._publish_original_target_result(panel, result, request)
    assert publication.accepted and events == ["validate", "saved"]
    assert request.automatic_revision == 17 and worker.request is request
    receipt = result_observation.current_result_receipt(panel)
    if not (projected and editor_matches):
        assert receipt is None
        return
    assert receipt is not None and receipt.parameter_revision == 17
    assert receipt.job_id == "saved-manual-job" and receipt.recipe_hash == request.execution_recipe_hash
    panel.automatic_compute.revision += 1
    assert result_observation.current_result_receipt(panel) is None
