"""Real ROI editor, AutoTuner, transport dispatch and CV processing; no provider."""

from dataclasses import replace
import asyncio
import json
from threading import Event
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication, QCheckBox

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.cv_auto_tune import CVAutoTuneAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.permissions import AgentPolicy
from llm.core.contracts import LLMInvokeResponse
from screen_selector.cv.methods.core.registry import get_method
from screen_selector.cv.async_ops.scheduler import (
    CVExecutionScheduler,
    CVPanelScheduledJobPort,
)
from screen_selector.cv.panel.automatic_compute import CVAutomaticCompute
from screen_selector.cv.panel.constants import (
    get_current_algo_mode_key,
    set_current_algo_mode,
)
from screen_selector.shared.selection_context import SelectionContextToken
from tests.test_cv_panel_roles import _presentation
from tests.test_cv_autotune_sync_ui import _FakeSettingsManager, _set_llm_profile


@pytest.fixture(params=["local", "scheduled"])
def roi(qtbot, monkeypatch, request):
    scheduler = CVExecutionScheduler() if request.param == "scheduled" else None
    jobs = (
        CVPanelScheduledJobPort(scheduler, owner_id="presentation:presentation-a")
        if scheduler
        else None
    )
    panel = _presentation(qtbot, jobs=jobs)
    settings = _FakeSettingsManager()
    for key, value in {
        "ai_agent.enabled": True,
        "ai_agent.context.allow_images": True,
        "ai_agent.context.default_payload_mode": "text_with_images",
        "cv.autotune.mode": "llm_only",
        "cv.autotune.llm.enabled": True,
        "cv.autotune.llm.cache_results": False,
        "llm.roles.cv.profile_id": "cv-test",
        "llm.roles.cv.model_id": "test-vision",
    }.items():
        settings.set_setting(key, value)
    _set_llm_profile(
        settings,
        profile_id="cv-test",
        label="Test CV",
        kind="direct",
        model="test-vision",
    )
    panel.mw.settings_manager = settings
    assert set_current_algo_mode(panel, "Edges", emit_signal=False)
    panel.method_params_editor.set_mode("Edges")
    panel.method_params_editor.apply_external_params(
        {"threshold1": 15, "threshold2": 110}
    )
    pixels = np.zeros((24, 32, 3), dtype=np.uint8)
    pixels[5:18, 8:23] = (20, 170, 90)
    monkeypatch.setattr(
        "screen_selector.cv.auto_tune.ui.prepare_tuning_images",
        lambda _: (pixels, pixels, None),
    )
    router = AgentActionRouter(
        registry=build_default_action_registry(),
        adapters={"cv_auto_tune": CVAutoTuneAgentAdapter(panel)},
        policy=AgentPolicy(),
    )
    try:
        yield panel, settings, router, pixels
    finally:
        panel.shutdown()
        qtbot.waitUntil(
            lambda: not panel.auto_tune_tasks.jobs.is_running, timeout=10000
        )
        qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=10000)
        if scheduler:
            scheduler.shutdown()


def prepare(router, operation="parameters"):
    target = router.apply(ActionRequest("cv.describe_auto_tune"))
    assert target.status == ActionStatus.APPLIED, target
    args = {
        "expected_revision": target.output_payload["revision"],
        "operation": operation,
        "user_goal": "Find clear object boundaries",
    }
    result = router.preview(ActionRequest("cv.start_auto_tune", args))
    assert result.status == ActionStatus.PREVIEW, result.output_payload
    return ActionRequest(
        "cv.start_auto_tune", args, confirmed=True, preview_token=result.preview_token
    )


def test_cv_task_route_proposes_confirmed_shared_job_without_calling_provider(roi):
    from ai_agent.application.task_routes.cv import route_task

    panel, _, router, _ = roi
    # The narrow routing port supplies preview only, not arbitrary execution.
    port = SimpleNamespace(action_router=router, preview_action=router.preview)
    before = dict(panel.method_params_editor.get_params())
    response = route_task(port, 'preview cv autotune delegate goal="read text"', source="cv")
    assert response.diagnostics["code"] == "agent.cv.auto_tune_job_suggested"
    assert len(response.proposed_actions) == 1
    action = response.proposed_actions[0]
    assert action.kind == "cv.start_auto_tune" and action.permission_required
    assert action.input_payload["operation"] == "method_and_parameters"
    assert not panel.auto_tune_tasks.jobs.is_running
    assert panel.method_params_editor.get_params() == before


@pytest.mark.parametrize("operation", ["parameters", "method_and_parameters"])
@pytest.mark.parametrize("run_processing", [False, True])
def test_roi_job_reuses_autotuner_then_reviews_and_runs_existing_cv(
    roi, qtbot, monkeypatch, operation, run_processing
):
    panel, settings, router, pixels = roi
    color_params = get_method("Color").get_default_params(panel)
    calls, temporary = [], []

    async def invoke(runtime, request):
        assert QThread.currentThread() is not QApplication.instance().thread()
        assert request.profile_id == "cv-test" and request.model_id == "test-vision"
        assert request.feature == "cv" and request.retry_count == 0
        temporary.append(request.image_path)
        assert Path(request.image_path).is_file()
        calls.append(request)
        payload = {
            "params": {"threshold1": 45},
            "confidence": 0.8,
            "explanation": "Fixture boundaries",
        }
        if operation == "method_and_parameters":
            payload.update(
                algorithm="Color", params=color_params, reasoning="Fixture colors"
            )
        return LLMInvokeResponse(
            json.dumps(payload), request.profile_id, request.model_id, image_sent=True
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.ainvoke", invoke)
    before = dict(panel.method_params_editor.get_params())
    request = prepare(router, operation)
    assert not calls and panel.method_params_editor.get_params() == before
    frozen = panel.auto_tune_tasks._prepared[3].analysis_image
    pixels[:] = 255
    assert not frozen.flags.writeable and not np.all(frozen == 255)
    blocked = router.apply(replace(request, confirmed=False))
    assert blocked.status == ActionStatus.BLOCKED and not calls
    started = router.apply(request)
    assert started.status == ActionStatus.APPLIED, started
    job_id = started.output_payload["job_id"]
    qtbot.waitUntil(lambda: not panel.auto_tune_tasks.jobs.is_running, timeout=10000)
    status = panel.auto_tune_tasks.status(job_id)
    assert status["state"] == "reviewing", status
    assert len(calls) == 1 and panel.method_params_editor.get_params() == before
    assert all(not Path(path).exists() for path in temporary)
    args = {"job_id": job_id, "run_processing": run_processing}
    preview = router.preview(ActionRequest("cv.apply_auto_tune_result", args))
    assert preview.status == ActionStatus.PREVIEW, preview
    applied = router.apply(
        ActionRequest(
            "cv.apply_auto_tune_result",
            args,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert applied.status == ActionStatus.APPLIED, applied
    assert applied.output_payload["processing"]["parameters_verified"] is True
    assert get_current_algo_mode_key(panel) == (
        "Edges" if operation == "parameters" else "Color"
    )
    if run_processing:
        qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=10000)
        status = panel.auto_tune_tasks.status(job_id)
        assert status["state"] == "completed", status
        assert status["processing"]["execution_recipe_hash"]
        assert status["processing"]["publication_accepted"] is True
    else:
        assert applied.output_payload["state"] == "applied"
    assert router.apply(request).status == ActionStatus.BLOCKED


@pytest.mark.parametrize("change", ["source", "model", "catalog", "permission", "cancel", "close"])
def test_inflight_roi_job_cannot_publish_after_source_policy_or_model_change(
    roi, qtbot, monkeypatch, change
):
    panel, settings, router, _ = roi
    entered = Event()

    async def invoke(runtime, request):
        entered.set()
        while not request.cancel_requested():
            await asyncio.sleep(0.01)
        return LLMInvokeResponse(
            '{"params":{"threshold1":45},"confidence":0.8,"explanation":"late"}',
            "cv-test",
            "test-vision",
            image_sent=True,
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.ainvoke", invoke)
    request = prepare(router)
    started = router.apply(request)
    job_id = started.output_payload["job_id"]
    before = dict(panel.method_params_editor.get_params())
    qtbot.waitUntil(entered.is_set, timeout=10000)
    if change == "source":
        panel.current_selection_context_token = lambda: SelectionContextToken(
            source_revision=999
        )
    elif change == "model":
        settings.set_setting("llm.roles.cv.model_id", "replacement-model")
    elif change == "catalog":
        panel.execution_context = replace(panel.execution_context, method_catalog_mode="gui_automation")
    elif change == "permission":
        settings.set_setting("ai_agent.context.allow_images", False)
    elif change == "close":
        panel.context_ports.close()
    else:
        args = {"job_id": job_id}
        preview = router.preview(ActionRequest("cv.cancel_auto_tune", args))
        assert (
            router.apply(
                ActionRequest(
                    "cv.cancel_auto_tune",
                    args,
                    confirmed=True,
                    preview_token=preview.preview_token,
                )
            ).status
            == ActionStatus.APPLIED
        )
    qtbot.waitUntil(lambda: not panel.auto_tune_tasks.jobs.is_running, timeout=10000)
    status = panel.auto_tune_tasks.status(job_id)
    assert status["state"] == (
        "cancelled" if change in {"cancel", "close"} else "invalidated"
    ), status
    assert (
        status["result"] is None and panel.method_params_editor.get_params() == before
    )


def test_stale_roi_preview_cannot_send_images(roi):
    panel, _, router, _ = roi
    request = prepare(router)
    panel.current_selection_context_token = lambda: SelectionContextToken(
        source_revision=999
    )
    result = router.apply(request)
    assert (
        result.status == ActionStatus.BLOCKED
        and not panel.auto_tune_tasks.jobs.is_running
    )


def test_revoked_image_permission_during_encoding_prevents_dispatch(roi, qtbot, monkeypatch):
    from llm.core.adapters import cv

    panel, settings, router, _ = roi
    encode = cv._write_temp_jpeg
    temporary, invoked = [], []

    def revoke(image):
        path = encode(image)
        temporary.append(path)
        settings.set_setting("ai_agent.context.allow_images", False)
        return path

    async def invoke(*args):
        invoked.append(args)
        raise AssertionError("Revoked consent must prevent image dispatch")

    monkeypatch.setattr(cv, "_write_temp_jpeg", revoke)
    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.ainvoke", invoke)
    started = router.apply(prepare(router))
    assert started.status == ActionStatus.APPLIED, started
    qtbot.waitUntil(lambda: not panel.auto_tune_tasks.jobs.is_running, timeout=10000)
    assert temporary and not any(path.exists() for path in temporary)
    assert not invoked
    assert panel.auto_tune_tasks.status(started.output_payload["job_id"])["state"] == "invalidated"


def recommendation(
    roi, qtbot, monkeypatch, *, run_processing=False, operation="parameters"
):
    panel, _, router, _ = roi

    async def invoke(runtime, request):
        payload = {
            "params": {"threshold1": 45},
            "confidence": 0.8,
            "explanation": "Fixture",
        }
        if operation == "method_and_parameters":
            payload.update(
                algorithm="Color", params=get_method("Color").get_default_params(panel)
            )
        return LLMInvokeResponse(
            json.dumps(payload), "cv-test", "test-vision", image_sent=True
        )

    monkeypatch.setattr("llm.core.router.LLMRuntimeRouter.ainvoke", invoke)
    started = router.apply(prepare(router, operation))
    assert started.status == ActionStatus.APPLIED, started
    job_id = started.output_payload["job_id"]
    qtbot.waitUntil(lambda: not panel.auto_tune_tasks.jobs.is_running, timeout=10000)
    args = {"job_id": job_id, "run_processing": run_processing}
    preview = router.preview(ActionRequest("cv.apply_auto_tune_result", args))
    assert preview.status == ActionStatus.PREVIEW, preview
    return ActionRequest(
        "cv.apply_auto_tune_result",
        args,
        confirmed=True,
        preview_token=preview.preview_token,
    )


@pytest.mark.parametrize("change", ["source", "editor"])
def test_reviewed_recommendation_rejects_changed_target(
    roi, qtbot, monkeypatch, change
):
    panel, _, router, _ = roi
    request = recommendation(roi, qtbot, monkeypatch)
    if change == "source":
        panel.current_selection_context_token = lambda: SelectionContextToken(
            source_revision=999
        )
    else:
        panel.method_params_editor.apply_external_params({"threshold1": 73})
    before = dict(panel.method_params_editor.get_params())
    result = router.apply(request)
    assert result.status == ActionStatus.BLOCKED, result
    assert panel.method_params_editor.get_params() == before


@pytest.mark.parametrize("rollback", [False, True])
def test_parameter_only_transaction_suppresses_automatic_runs_including_rollback(
    roi, qtbot, monkeypatch, rollback
):
    from screen_selector.cv.methods.core.params_store import load_method_params
    from screen_selector.cv.settings_access import cv_method_catalog_mode_for_panel

    panel, _, router, _ = roi
    operation = "method_and_parameters" if rollback else "parameters"
    request = recommendation(roi, qtbot, monkeypatch, operation=operation)
    before = dict(panel.method_params_editor.get_params())
    catalog_mode = cv_method_catalog_mode_for_panel(panel)
    target_before = load_method_params(panel, "Color", cv_mode=catalog_mode)
    panel.auto_recalculate_result_chk = QCheckBox(panel)
    panel.auto_recalculate_result_chk.setChecked(True)
    panel.automatic_compute = CVAutomaticCompute(panel)
    panel.automatic_compute.request()
    assert panel.automatic_compute.timer.isActive()
    if rollback:
        panel.auto_tune_tasks._prepared_apply[3]["after_params"] = {
            "invalid": "postcondition"
        }
    submitted = []
    original = panel.context_ports.jobs.submit

    def submit(*args):
        submitted.append(args[0])
        return original(*args)

    monkeypatch.setattr(panel.context_ports.jobs, "submit", submit)
    result = router.apply(request)
    assert result.status == (
        ActionStatus.BLOCKED if rollback else ActionStatus.APPLIED
    ), result
    if rollback:
        assert get_current_algo_mode_key(panel) == "Edges"
        assert panel.method_params_editor.get_params() == before
        assert load_method_params(panel, "Color", cv_mode=catalog_mode) == target_before
    assert not panel.automatic_compute.timer.isActive()
    qtbot.wait(250)
    assert not submitted


@pytest.mark.parametrize("failure", ["editing", "finalize"])
def test_worker_success_requires_owner_publication(roi, qtbot, monkeypatch, failure):
    from screen_selector.cv.async_ops import integration, scheduler
    from screen_selector.cv.panel import apply_handler

    panel, _, router, _ = roi
    request = recommendation(roi, qtbot, monkeypatch, run_processing=True)
    module = (
        scheduler
        if isinstance(panel.context_ports.jobs, CVPanelScheduledJobPort)
        else integration
    )
    execute = module.execute_cv_apply_request
    entered, release = Event(), Event()

    def worker(*args):
        result = execute(*args)
        entered.set()
        assert release.wait(timeout=5)
        return result

    monkeypatch.setattr(module, "execute_cv_apply_request", worker)
    if failure == "finalize":

        def fail(*args, **kwargs):
            raise RuntimeError("Injected finalize failure")

        monkeypatch.setattr(apply_handler, "finalize_apply", fail)
    completions = []
    panel.context_ports.jobs.completed.connect(lambda *args: completions.append(args))
    result = router.apply(request)
    assert result.status == ActionStatus.APPLIED, result
    try:
        qtbot.waitUntil(entered.is_set, timeout=5000)
        panel.auto_tune_tasks.guard.stop()
        if failure == "editing":
            panel._selection_context_status = "editing"
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(completions), timeout=5000)
    assert completions[0][1].ok
    assert not completions[0][2].accepted
    assert completions[0][2].reason == (
        "geometry_editing" if failure == "editing" else "finalize_failed"
    )
    status = panel.auto_tune_tasks.status(request.input_payload["job_id"])
    assert status["state"] == (
        "invalidated" if failure == "editing" else "failed"
    ), status
    assert status["processing"]["publication_accepted"] is False


@pytest.mark.parametrize("roi", ["scheduled"], indirect=True)
def test_cancel_queued_cv_request_releases_only_its_owner(roi, qtbot, monkeypatch):
    from screen_selector.cv.async_ops import scheduler as module
    from tests.test_selector_presentation_processing_scheduler import (
        _owner,
        _apply_request,
    )

    panel, _, router, _ = roi
    request = recommendation(roi, qtbot, monkeypatch, run_processing=True)
    scheduler = panel.context_ports.jobs.scheduler
    entered, release = Event(), Event()
    started, other_results = [], []

    def execute(job, token, apply_request):
        started.append(apply_request.owner_id)
        entered.set()
        assert release.wait(timeout=5)
        token.checkpoint()
        return apply_request.owner_id

    monkeypatch.setattr(module, "execute_cv_apply_request", execute)
    assert scheduler.submit(
        _owner("presentation:other"),
        _apply_request("presentation:other"),
        other_results.append,
        current_revision=lambda: "ctx",
    )
    try:
        qtbot.waitUntil(entered.is_set, timeout=5000)
        result = router.apply(request)
        assert result.status == ActionStatus.APPLIED, result
        assert result.output_payload["state"] == "processing"
        assert (
            panel.context_ports.jobs.active_request is panel.auto_tune_tasks._processing
        )
        assert not panel.apply_btn.isEnabled()
        panel.auto_tune_tasks.cancel(request.input_payload["job_id"])
        assert (
            not panel.auto_tune_tasks.busy and not panel.context_ports.jobs.is_running
        )
        assert panel.context_ports.jobs.active_request is None
        assert panel.apply_btn.isEnabled()
        assert scheduler.owner_is_running("presentation:other")
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(other_results), timeout=5000)
    assert started == ["presentation:other"] and other_results[0].ok
