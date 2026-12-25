from __future__ import annotations

import threading
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QCoreApplication, QRectF, Qt
from PySide6.QtWidgets import QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from runtime.qt_jobs import (
    CancellationToken, JobError, JobErrorCode, JobRequest, JobResult, JobStatus,
)
from screen_selector.cv.async_ops.integration import init_async_processing
from screen_selector.cv.async_ops.processing import (
    CVApplyRequest,
    CVApplyWorkerResult,
    execute_cv_apply_request,
    readonly_image_snapshot,
)
from screen_selector.cv.panel.apply_handler import (
    execute_apply,
)
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import (
    CallbackResultPort,
    CVPanelContextPorts,
    CVPanelInputSnapshot,
    DisabledHistoryPort,
    DisabledOverlayPort,
    LocalCVPanelSettingsPort,
    LocalCVPanelStatePort,
)
from screen_selector.cv.panel.execution_context import (
    CVExecutionContextToken,
    CVPanelExecutionContext,
)
from screen_selector.selector.ui.cv_panel import CVPanel


class _Token:
    def __init__(self, stable_key: str) -> None:
        self.stable_key = stable_key


class _Panel(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.revision = "selection-r1"
        self.apply_btn = QPushButton(self)
        self.apply_now_btn = QPushButton(self)
        init_async_processing(self)

    def current_selection_context_token(self):
        return _Token(self.revision)


def _request(*, live_preview: bool = False) -> CVApplyRequest:
    snapshot = CVPanelInputSnapshot(
        image=np.zeros((32, 32, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 32.0, 32.0),
        canonical_source_ref="test-source",
        source_revision=0,
        context_revision=0,
    )
    recipe_settings = LocalCVPanelSettingsPort(
        initial_parameters={"cv": {"app_mode": "general"}},
    )
    recipe = DefaultCVPanelRecipePort().capture(
        panel=SimpleNamespace(settings_manager=recipe_settings.parameter_store),
        input_snapshot=snapshot,
        mode="Edges",
        ui_mode="single_method",
        params={},
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id="main-roi:test",
        presentation=False,
    )
    return CVApplyRequest(
        image=readonly_image_snapshot(np.zeros((32, 32, 3), dtype=np.uint8)),
        mode="Edges",
        ui_mode="single_method",
        pipeline_runtime="",
        params_json="{}",
        settings_json="{}",
        owner_id="main-roi",
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash,
        force_save=not live_preview,
        live_preview=live_preview,
        context_revision="selection-r1",
    )


def _point_prompt_request() -> CVApplyRequest:
    image = np.zeros((32, 32, 3), dtype=np.uint8)
    image[10:20, 11:21] = 255
    snapshot = CVPanelInputSnapshot(
        image=image,
        rect=(0.0, 0.0, 32.0, 32.0),
        canonical_source_ref="test-source",
        source_revision=2,
        context_revision=4,
    )
    params = {
        "color_space": "gray",
        "tolerance": 5.0,
        "min_area": 4,
        "max_area_ratio": 0.45,
        "close_k": 0,
        "output_mode": "auto",
    }
    recipe_settings = LocalCVPanelSettingsPort(
        initial_parameters={"cv": {"app_mode": "general"}},
    )
    recipe = DefaultCVPanelRecipePort().capture(
        panel=SimpleNamespace(settings_manager=recipe_settings.parameter_store),
        input_snapshot=snapshot,
        mode="Point-Region-Grow",
        ui_mode="point_prompt",
        params=params,
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id="main-roi:point-prompt",
        presentation=False,
    )
    metadata = {
        "schema_version": "cv-point-prompt-candidate-request.v1",
        "request_id": "point-request-1",
        "method_id": "Point-Region-Grow",
    }
    return CVApplyRequest(
        image=readonly_image_snapshot(image),
        mode="Point-Region-Grow",
        ui_mode="point_prompt",
        pipeline_runtime="",
        params_json=json.dumps(params, sort_keys=True),
        settings_json="{}",
        owner_id="main-roi",
        execution_recipe_json=json.dumps(recipe.to_dict(), sort_keys=True),
        execution_recipe_hash=recipe.recipe_hash,
        context_revision="point-context-r1",
        execution_mode="point_prompt",
        cv_app_mode="general",
        point_prompt=(15.0, 15.0),
        point_prompt_request_json=json.dumps(metadata, sort_keys=True),
    )


class _InputPort:
    def __init__(self, image):
        self.image = image

    def _snapshot(self):
        height, width = self.image.shape[:2]
        return CVPanelInputSnapshot(
            image=self.image,
            rect=(0.0, 0.0, float(width), float(height)),
            canonical_source_ref="test-source",
            source_revision=0,
            context_revision=0,
        )

    def capture_selected_roi(self, _panel):
        return self._snapshot()

    def capture_full_image(self, _panel):
        return self._snapshot()


def _context_and_ports(image, *, jobs=None, settings=None):
    token = CVExecutionContextToken("main-roi", 0, 0, 0)
    context = CVPanelExecutionContext.main_roi(
        owner_id="main-roi",
        context_token=token,
    )
    ports = CVPanelContextPorts(
        input=_InputPort(image),
        settings=LocalCVPanelSettingsPort(runtime_snapshot=settings or {}),
        state=LocalCVPanelStatePort(),
        result=CallbackResultPort(),
        history=DisabledHistoryPort(),
        overlay=DisabledOverlayPort(),
        recipe=DefaultCVPanelRecipePort(),
        jobs=jobs,
    )
    return context, ports


def test_cv_apply_job_runs_method_off_ui_thread(qtbot) -> None:
    panel = _Panel()
    results = []
    ui_thread_id = threading.get_ident()

    accepted = panel._cv_apply_jobs.submit(_request(), results.append)
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    QCoreApplication.processEvents()

    assert accepted is True
    assert results[0].status is JobStatus.SUCCEEDED
    assert results[0].worker_thread_id != ui_thread_id
    assert isinstance(results[0].value, CVApplyWorkerResult)
    assert results[0].value.frame.mask is not None
    assert panel.apply_btn.isEnabled() is True


def test_cv_start_failure_restores_controls_and_allows_retry(monkeypatch, qtbot):
    panel = _Panel()
    qtbot.addWidget(panel)
    jobs = panel._cv_apply_jobs
    with monkeypatch.context() as patch:
        def fail(*_args, **_kwargs):
            raise RuntimeError("Thread could not start")
        patch.setattr(jobs._jobs, "start", fail)
        with pytest.raises(RuntimeError, match="Thread could not start"):
            jobs.submit(_request(), lambda _result: None)
    assert jobs.active_request is None
    assert panel.apply_btn.isEnabled()
    assert panel._progress_widget.isHidden()
    results = []
    assert jobs.submit(_request(), results.append)
    qtbot.waitUntil(lambda: len(results) == 1)
    assert results[0].status is JobStatus.SUCCEEDED


@pytest.mark.parametrize("owner_kind", ["coordinator", "scheduler"])
@pytest.mark.parametrize("finish_kind", ["complete", "cancel"])
@pytest.mark.parametrize("focus_target", ["apply", "other"])
def test_cv_job_does_not_scroll_or_steal_focus_when_disabling_apply(
    monkeypatch, qtbot, owner_kind, finish_kind, focus_target,
):
    from screen_selector.cv.async_ops import integration, scheduler

    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.resize(500, 300)
    scroll.setWidgetResizable(True)
    panel = QWidget()
    layout = QVBoxLayout(panel)
    panel.apply_btn = QPushButton("Apply", panel)
    panel.apply_now_btn = panel.apply_btn
    distant_button = QPushButton("Next control in tab order", panel)
    other_field = QLineEdit(panel)
    layout.addWidget(panel.apply_btn)
    layout.addWidget(other_field)
    layout.addSpacing(900)
    layout.addWidget(distant_button)
    QWidget.setTabOrder(panel.apply_btn, distant_button)
    QWidget.setTabOrder(distant_button, other_field)
    scroll.setWidget(panel)
    panel.execution_context, _ = _context_and_ports(np.zeros((4, 4, 3), dtype=np.uint8))
    panel.current_selection_context_token = lambda: _Token("selection-r1")

    shared = None
    if owner_kind == "scheduler":
        shared = scheduler.CVExecutionScheduler(panel)
        jobs = scheduler.CVPanelScheduledJobPort(shared, owner_id="main-roi")
        jobs.bind_panel(panel)
        module = scheduler
    else:
        jobs = integration.CVApplyJobCoordinator(panel)
        module = integration

    entered, release = threading.Event(), threading.Event()
    results, accepted = [], []

    def execute(_job, token, _request):
        entered.set()
        release.wait(timeout=5)
        token.checkpoint()
        return "completed"

    monkeypatch.setattr(module, "execute_cv_apply_request", execute)
    panel.apply_btn.clicked.connect(
        lambda: accepted.append(jobs.submit(_request(), results.append))
    )
    scroll.show()
    scroll.activateWindow()
    focused = panel.apply_btn if focus_target == "apply" else other_field
    focused.setFocus()
    qtbot.waitUntil(focused.hasFocus)
    bar = scroll.verticalScrollBar()
    bar.setValue(0)
    QCoreApplication.processEvents()
    assert bar.maximum() > scroll.viewport().height()
    assert not scroll.viewport().rect().contains(
        distant_button.mapTo(scroll.viewport(), distant_button.rect().center())
    )

    try:
        if focus_target == "apply":
            qtbot.mouseClick(panel.apply_btn, Qt.MouseButton.LeftButton)
        else:
            # Programmatic/agent dispatch must preserve a different field's focus.
            accepted.append(jobs.submit(_request(), results.append))
        qtbot.waitUntil(entered.is_set)
        assert accepted == [True]
        assert not panel.apply_btn.isEnabled()
        assert not jobs.submit(_request(), results.append)
        QCoreApplication.processEvents()
        assert bar.value() == 0
        assert not distant_button.hasFocus()
        if focus_target == "other":
            assert other_field.hasFocus()

        if finish_kind == "cancel":
            assert jobs.cancel("Test cancellation")
        release.set()
        qtbot.waitUntil(lambda: bool(results) and not jobs.is_running)
        qtbot.waitUntil(panel.apply_btn.isEnabled)
        assert len(results) == 1
        assert results[0].status is (
            JobStatus.CANCELLED if finish_kind == "cancel" else JobStatus.SUCCEEDED
        )
        assert bar.value() == 0
        assert not distant_button.hasFocus()
        if focus_target == "other":
            assert other_field.hasFocus()
    finally:
        release.set()
        jobs.cancel("Test cleanup")
        qtbot.waitUntil(lambda: not jobs.is_running)
        jobs.shutdown()
        if shared is not None:
            shared.shutdown()


def test_previous_idle_cannot_unlock_job_started_by_completion(monkeypatch, qtbot):
    from screen_selector.cv.async_ops import integration as module

    panel = _Panel()
    qtbot.addWidget(panel)
    entered = threading.Event()
    release = threading.Event()
    execute = module.execute_cv_apply_request
    calls = []
    results = []

    def run(job, token, request):
        calls.append(job.job_id)
        if len(calls) == 2:
            entered.set()
            release.wait(timeout=5)
        return execute(job, token, request)

    def completed(result):
        results.append(result)
        assert panel._cv_apply_jobs.submit(_request(), results.append)

    monkeypatch.setattr(module, "execute_cv_apply_request", run)
    assert panel._cv_apply_jobs.submit(_request(), completed)
    try:
        qtbot.waitUntil(entered.is_set)
        assert panel._cv_apply_jobs.is_running
        assert not panel.apply_btn.isEnabled()
        assert not panel._progress_widget.isHidden()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not panel._cv_apply_jobs.is_running)
    assert len(results) == 2
    assert panel.apply_btn.isEnabled()


def test_failed_live_preview_retains_submitted_mode_and_warning_policy(monkeypatch):
    from screen_selector.cv.panel import apply_handler

    request = replace(_request(live_preview=True), show_warning_dialogs=False)
    result = JobResult(
        request=JobRequest(
            job_id="failed-preview", operation="cv_apply", generation=1,
            context_revision=request.context_revision,
            created_monotonic=time.monotonic(), deadline_monotonic=None,
        ),
        status=JobStatus.FAILED,
        error=JobError(JobErrorCode.EXECUTION_FAILED, "Worker failed"),
    )
    calls = []
    monkeypatch.setattr(
        apply_handler, "finalize_apply",
        lambda panel, frame, mode, **kwargs: calls.append((frame, mode, kwargs)),
    )
    apply_handler._handle_apply_job_result(SimpleNamespace(), result, request)
    frame, mode, options = calls[0]
    assert mode == request.mode
    assert frame.metrics["ui_mode"] == request.ui_mode
    assert "Worker failed" in frame.metrics["exception_message"]
    assert options == {"force_save": False, "show_warning_dialogs": False}


def test_point_prompt_worker_executes_bound_provider_once_with_local_point() -> None:
    request = _point_prompt_request()
    job_request = JobRequest(
        job_id="point-prompt-job",
        operation="cv_apply:point_prompt",
        generation=1,
        context_revision=request.context_revision,
        created_monotonic=time.monotonic(),
        deadline_monotonic=None,
    )

    result = execute_cv_apply_request(
        job_request,
        CancellationToken(job_request),
        request,
    )

    assert result.request is request
    assert result.frame.mask is not None
    assert result.frame.mask[15, 15] == 255
    assert np.count_nonzero(result.frame.mask) == 100


def test_cv_apply_job_rejects_stale_selection_result(monkeypatch, qtbot) -> None:
    from screen_selector.cv.async_ops import integration as integration_module

    panel = _Panel()
    results = []
    entered = threading.Event()
    release = threading.Event()
    original_execute = integration_module.execute_cv_apply_request

    def execute(job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        return original_execute(job_request, token, request)

    monkeypatch.setattr(integration_module, "execute_cv_apply_request", execute)
    panel._cv_apply_jobs.submit(_request(), results.append)
    assert entered.wait(timeout=2)
    panel.revision = "selection-r2"
    release.set()
    qtbot.waitUntil(lambda: bool(results), timeout=5000)

    assert results[0].status is JobStatus.STALE
    assert results[0].value is None


def test_cv_apply_manual_overlap_is_rejected(monkeypatch, qtbot) -> None:
    from screen_selector.cv.async_ops import integration as integration_module

    panel = _Panel()
    results = []
    entered = threading.Event()
    release = threading.Event()
    original_execute = integration_module.execute_cv_apply_request

    def execute(job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        return original_execute(job_request, token, request)

    monkeypatch.setattr(integration_module, "execute_cv_apply_request", execute)
    assert panel._cv_apply_jobs.submit(_request(), results.append) is True
    assert entered.wait(timeout=2)

    assert panel._cv_apply_jobs.submit(_request(), results.append) is False

    release.set()
    qtbot.waitUntil(lambda: bool(results), timeout=5000)
    assert results[0].status is JobStatus.SUCCEEDED


def test_cv_apply_live_preview_coalesces_to_latest_request(monkeypatch, qtbot) -> None:
    from screen_selector.cv.async_ops import integration as integration_module

    panel = _Panel()
    results = []
    entered = threading.Event()
    release = threading.Event()
    original_execute = integration_module.execute_cv_apply_request

    def execute(job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        return original_execute(job_request, token, request)

    monkeypatch.setattr(integration_module, "execute_cv_apply_request", execute)
    assert panel._cv_apply_jobs.submit(
        _request(live_preview=True),
        results.append,
    )
    assert entered.wait(timeout=2)
    assert panel._cv_apply_jobs.submit(
        _request(live_preview=True),
        results.append,
    )

    release.set()
    qtbot.waitUntil(lambda: len(results) == 2, timeout=5000)

    assert [result.status for result in results] == [
        JobStatus.CANCELLED,
        JobStatus.SUCCEEDED,
    ]
    assert panel._cv_apply_jobs.is_running is False


def test_cv_apply_commit_supersedes_only_running_live_preview(monkeypatch, qtbot) -> None:
    from screen_selector.cv.async_ops import integration as integration_module

    panel = _Panel()
    results = []
    entered = threading.Event()
    release = threading.Event()
    original_execute = integration_module.execute_cv_apply_request

    def execute(job_request, token, request):
        entered.set()
        release.wait(timeout=2)
        return original_execute(job_request, token, request)

    monkeypatch.setattr(integration_module, "execute_cv_apply_request", execute)
    assert panel._cv_apply_jobs.submit(
        _request(live_preview=True),
        results.append,
    )
    assert entered.wait(timeout=2)

    assert panel._cv_apply_jobs.submit(_request(), results.append) is True
    assert panel._cv_apply_jobs.submit(_request(), results.append) is False

    release.set()
    qtbot.waitUntil(lambda: len(results) == 2, timeout=5000)

    assert [result.status for result in results] == [
        JobStatus.CANCELLED,
        JobStatus.SUCCEEDED,
    ]
    assert results[1].value.request.force_save is True
    assert panel._cv_apply_jobs.is_running is False


@pytest.mark.parametrize("explicit_run", [False, True])
def test_execute_apply_captures_widget_free_immutable_request(monkeypatch, explicit_run) -> None:
    captured = []

    class _Coordinator:
        def submit(self, request, _callback):
            captured.append(request)
            return True

    class _Settings:
        def get_setting(self, key, default=None, expected_type=None):
            value = "general" if key == "cv.app_mode" else default
            if expected_type is not None and not isinstance(value, expected_type):
                return default
            return value

        def get_all_settings(self):
            return {"cv": {"ocr": {"language": "eng"}}}

    roi = np.zeros((24, 24, 3), dtype=np.uint8)
    context, ports = _context_and_ports(
        roi,
        jobs=_Coordinator(),
        settings={"cv": {"ocr": {"language": "eng"}}},
    )
    panel = SimpleNamespace(
        apply_to_full_image_chk=SimpleNamespace(isChecked=lambda: True),
        method_params_editor=SimpleNamespace(
            set_mode=lambda _mode: None,
            get_params=lambda: {"threshold1": 25, "threshold2": 80},
        ),
        pipeline_editor=None,
        last_roi_error={},
        mw=SimpleNamespace(settings_manager=_Settings()),
        execution_context=context,
        context_ports=ports,
        _cv_request_revision=0,
        current_selection_context_token=lambda: _Token("selection-r1"),
        _cv_apply_jobs=ports.jobs,
        _auto_save_on_apply=True,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_mode_key",
        lambda _panel: "Edges",
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_ui_mode",
        lambda _panel: "single_method",
    )
    execute_apply(
        panel,
        force_save=False,
        show_warning_dialogs=False,
        series_target_element_id="1",
        series_annotation="2",
        series_replace_image_path="session/initial.png",
        save_mask_as_new=True,
        explicit_run=explicit_run,
    )

    assert len(captured) == 1
    request = captured[0]
    assert request.context_revision == "selection-r1"
    assert request.live_preview is (not explicit_run)
    assert request.force_save is False and request.automatic is False
    assert request.image is not roi
    assert request.image.flags.writeable is False
    assert request.params_json == '{"threshold1":25,"threshold2":80}'
    assert request.series_target_element_id == "1"
    assert request.series_annotation == "2"
    assert request.series_replace_image_path == "session/initial.png"
    assert request.save_mask_as_new is True
    assert request.is_full_image is False
    assert request.execution_recipe().recipe_hash == request.execution_recipe_hash
    assert request.owner_id == "main-roi"
    assert not hasattr(request, "panel")


def test_transient_preview_is_identified_in_ui_and_result_receipt(qtbot):
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QLabel
    from screen_selector.cv.methods.core.types import CVFrame
    from screen_selector.cv.panel.apply_handler import _set_result_preview, _build_result_ready_payload

    preview = QLabel()
    qtbot.addWidget(preview)
    panel = SimpleNamespace(preview=preview)
    frame = CVFrame.from_roi_image(np.zeros((2, 2, 3), np.uint8))
    frame.metrics = {"cv_result_kind": "live_preview", "cv_save_requested": False}
    _set_result_preview(panel, frame, QPixmap(2, 2))
    assert "не сохранён" in preview.toolTip()
    payload = _build_result_ready_payload(panel, frame)
    assert payload["result_kind"] == "live_preview" and payload["save_requested"] is False


def test_series_capture_without_processing_uses_fresh_roi(monkeypatch) -> None:
    captured = []
    roi = np.zeros((12, 18, 3), dtype=np.uint8)
    roi[:, :, 1] = 180
    context, ports = _context_and_ports(roi)
    panel = SimpleNamespace(
        apply_to_full_image_chk=SimpleNamespace(isChecked=lambda: True),
        execution_context=context,
        context_ports=ports,
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_mode_key",
        lambda _panel: "без обработки",
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.get_current_algo_ui_mode",
        lambda _panel: "no_processing",
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.finalize_apply",
        lambda *args, **kwargs: captured.append((args, kwargs)),
    )

    execute_apply(
        panel,
        series_target_element_id="6",
        series_annotation="3",
        series_replace_image_path="session/initial.png",
    )

    assert len(captured) == 1
    args, kwargs = captured[0]
    assert args[0] is panel
    assert not args[1].preview_qimg.isNull()
    assert args[1].preview_qimg.width() == 18
    assert args[1].preview_qimg.height() == 12
    assert kwargs["series_target_element_id"] == "6"
    assert kwargs["series_annotation"] == "3"
    assert kwargs["series_replace_image_path"] == "session/initial.png"


def test_cv_panel_series_capture_finalizes_geometry_before_apply(monkeypatch) -> None:
    calls = []
    panel = SimpleNamespace(
        prepare_context_sensitive_operation=lambda trigger: calls.append(
            ("prepare", trigger)
        )
    )
    monkeypatch.setattr(
        "screen_selector.cv.panel.apply_handler.execute_apply",
        lambda _panel, **kwargs: calls.append(("apply", kwargs)),
    )

    CVPanel.apply(
        panel,
        force_save=True,
        show_warning_dialogs=True,
        series_target_element_id="6",
        series_annotation="4",
        series_replace_image_path="session/initial.png",
    )

    assert calls == [
        ("prepare", "cv_apply"),
        (
            "apply",
            {
                "force_save": True,
                "show_warning_dialogs": True,
                "series_target_element_id": "6",
                "series_annotation": "4",
                "series_replace_image_path": "session/initial.png",
                "save_mask_as_new": False,
                    "automatic": False,
                    "explicit_run": False,
                    "initiator": "user",
            },
        ),
    ]


def test_request_record_keeps_identity_without_pixels() -> None:
    request = _request()
    record = request.record()

    assert not hasattr(record, "image") and not hasattr(record, "roi_shape_mask")
    assert record.execution_recipe().recipe_hash == request.execution_recipe_hash
    assert record.roi_rect == request.roi_rect
    assert record.roi_input_token() == request.roi_input_token()
    assert record.record() is record
