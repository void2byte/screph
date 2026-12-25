from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtWidgets import QCheckBox, QWidget

from runtime.qt_jobs import CancellationToken, JobRequest
from screen_selector.cv.async_ops.processing import execute_cv_apply_request
from screen_selector.cv.panel.apply_handler import (
    execute_apply,
    _handle_apply_job_result,
)
from screen_selector.cv.panel.automatic_compute import CVAutomaticCompute
from screen_selector.cv.panel.params import (
    mark_params_dirty,
    request_auto_recalculate_result,
)
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.selector.application.selection_coordinator import (
    SelectionCoordinator,
)

from test_cv_apply_jobs import _context_and_ports
from test_cv_autotune_sync_ui import _build_main_window


def _set_simplified(panel, enabled=True):
    panel.context_ports.settings.parameter_store.set_setting("general.simplified_mode", enabled)


class AutoPanel(QWidget):
    def __init__(self, qtbot, monkeypatch, mode="Edges", size=32, *, register=True):
        super().__init__()
        if register:
            qtbot.addWidget(self)
        self.mode = mode
        # This dispatch fixture has no Selector persistence owner or source
        # document. Saved-result owner admission has its own integration tests.
        self._auto_save_on_apply = False
        self.calls = []
        self.submitted = []
        self.context = SelectionContextToken(element_id="one", source_ref="test-source")
        self.execution_context, self.context_ports = _context_and_ports(
            np.zeros((size, size, 3), np.uint8),
            jobs=SimpleNamespace(
                submit=lambda request, callback: self.submitted.append(request) or True
            ),
        )
        self.mw = SimpleNamespace(
            settings_manager=self.context_ports.settings.parameter_store
        )
        self.auto_recalculate_result_chk = QCheckBox(self)
        self.auto_recalculate_result_chk.setChecked(True)
        self.auto_compute_cost_chk = QCheckBox(self)
        self.auto_compute_cost_chk.setChecked(True)
        self.apply_to_full_image_chk = QCheckBox(self)
        self.method_params_editor = SimpleNamespace(
            set_mode=lambda _: None, get_params=lambda: {}
        )
        self.last_roi_error = {}
        self.automatic_compute = CVAutomaticCompute(self)
        monkeypatch.setattr(
            "screen_selector.cv.panel.apply_handler.get_current_algo_mode_key",
            lambda p: p.mode,
        )
        monkeypatch.setattr(
            "screen_selector.cv.panel.apply_handler.get_current_algo_ui_mode",
            lambda _: "single_method",
        )
        monkeypatch.setattr(
            "screen_selector.cv.panel.params.get_current_algo_ui_mode",
            lambda _: "single_method",
        )

    def current_selection_context_token(self):
        return self.context

    def apply(self, **kwargs):
        self.calls.append(kwargs)
        return execute_apply(self, **kwargs)


def assign_current_test_workflow(panel, controller):
    """Explicitly assign a captured draft; automatic admission is not authorship."""
    panel.apply(force_save=False, explicit_run=True)
    request = panel.submitted.pop()
    controller.assign_request(request, element_id=panel.context.element_id)
    return request


def test_small_roi_runs_automatically_through_real_dispatch_and_worker(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.context_ports.input.image[8:24, 8:24] = 255
    assert request_auto_recalculate_result(panel)
    qtbot.waitUntil(lambda: bool(panel.submitted))
    request = panel.submitted[0]
    assert request.live_preview and not request.force_save
    job = JobRequest("test", "cv", 1, request.context_revision, 0.0, None)
    result = execute_cv_apply_request(job, CancellationToken(job), request)
    assert result.frame.mask.shape == (32, 32)
    assert np.count_nonzero(result.frame.mask) > 0
    assert panel.automatic_compute.pending is None


def test_heavy_roi_defers_without_worker_and_explicit_click_uses_normal_dispatch(
    qtbot, monkeypatch
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    deferred = []
    panel.automatic_compute.deferred.connect(deferred.append)
    panel.automatic_compute.request(force_save=True)
    qtbot.waitUntil(lambda: panel.automatic_compute.pending is not None)
    assert panel.submitted == [] and len(deferred) == 1
    assert panel.automatic_compute.pending.element_id == "one"
    assert not hasattr(panel.automatic_compute.pending, "image")
    assert panel.automatic_compute.run_pending()
    assert len(panel.submitted) == 1
    assert panel.submitted[0].force_save
    assert panel.automatic_compute.pending is None
    submitted = panel.submitted[0]
    assert panel.automatic_compute.accepts_result(submitted)
    assert not panel.automatic_compute.run_pending()
    assert len(panel.submitted) == 1
    assert panel.automatic_compute.accepts_result(submitted)


def test_stale_pending_action_cannot_run_another_region(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    panel.apply(force_save=False, automatic=True)
    panel.context = replace(panel.context, element_id="two")
    assert not panel.automatic_compute.run_pending()
    assert not panel.submitted


def test_disabling_cost_policy_allows_existing_auto_mode(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    panel.auto_compute_cost_chk.setChecked(False)
    panel.apply(force_save=False, automatic=True)
    assert len(panel.submitted) == 1


def test_debounce_cannot_leak_save_intent_to_next_selection(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.automatic_compute.request(force_save=True)
    panel.context = replace(panel.context, element_id="two")
    panel.automatic_compute.request(force_save=False)
    qtbot.waitUntil(lambda: bool(panel.submitted))
    assert len(panel.submitted) == 1 and not panel.submitted[0].force_save


@pytest.mark.parametrize("automatic", [False, True])
def test_new_configuration_rejects_older_result(qtbot, monkeypatch, automatic):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.apply(force_save=False, automatic=automatic)
    old = panel.submitted[0]
    panel.automatic_compute.request()
    # Delivery must return before inspecting/applying the old result payload.
    _handle_apply_job_result(panel, object(), old)
    assert not panel.automatic_compute.accepts_result(old)
    panel.automatic_compute.shutdown()


@pytest.mark.parametrize("empty_pipeline", [False, True])
def test_parameter_changes_cancel_a_pending_run_when_no_recalculation_follows(
    qtbot, monkeypatch, empty_pipeline
):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    panel.apply(force_save=True, automatic=True)
    assert panel.automatic_compute.pending is not None
    panel.auto_recalculate_result_chk.setChecked(empty_pipeline)
    if empty_pipeline:
        monkeypatch.setattr(
            "screen_selector.cv.panel.params.get_current_algo_ui_mode",
            lambda _: "pipeline_linear",
        )
        panel.pipeline_editor = SimpleNamespace(
            get_spec=lambda: SimpleNamespace(steps=())
        )
    mark_params_dirty(panel)
    assert not panel.automatic_compute.run_pending()
    assert not panel.submitted and not panel.automatic_compute.timer.isActive()


def test_cost_aware_creation_does_not_start_parameter_search():
    window = _build_main_window(auto_apply=False)
    request = Mock()
    window.cv_panel_widget.automatic_compute = SimpleNamespace(
        enabled=True, request=request
    )
    window.cv_panel_widget.auto_recalculate_result_chk = SimpleNamespace(
        isChecked=lambda: True
    )
    coordinator = SelectionCoordinator(window)
    coordinator.on_element_created_on_canvas("el-1")
    request.assert_called_once_with(force_save=False)
    assert not window.cv_panel_widget.async_auto_tune_calls
    assert not window.capture_tabs.indices


@pytest.mark.parametrize("recalculate", [False, True])
def test_future_roi_option_does_not_turn_frame_changes_into_saved_roi_runs(
    qtbot, monkeypatch, recalculate
):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.auto_apply_future_chk = QCheckBox(panel)
    panel.auto_apply_future_chk.setChecked(True)
    panel.auto_recalculate_result_chk.setChecked(recalculate)
    panel._start_auto_tune_async = Mock()
    panel._on_auto_tune = Mock()
    panel.context = replace(panel.context, source_ref="next-frame")

    assert request_auto_recalculate_result(panel, "input_changed") is recalculate
    if recalculate:
        qtbot.waitUntil(lambda: bool(panel.submitted))
        assert len(panel.submitted) == 1
        assert not panel.submitted[0].force_save
        assert panel.submitted[0].live_preview
    else:
        assert not panel.automatic_compute.timer.isActive()
        assert not panel.submitted
    panel._start_auto_tune_async.assert_not_called()
    panel._on_auto_tune.assert_not_called()


def test_simplified_configured_method_saves_without_cost_confirmation(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    _set_simplified(panel)
    panel.auto_recalculate_result_chk.setChecked(False)

    assert request_auto_recalculate_result(panel, "mode_changed")
    qtbot.waitUntil(lambda: bool(panel.submitted))

    assert len(panel.submitted) == 1
    assert panel.submitted[0].force_save and not panel.submitted[0].live_preview
    assert panel.automatic_compute.pending is None


def test_simplified_new_roi_uses_configured_method_without_parameter_search(monkeypatch):
    window = _build_main_window(auto_apply=False)
    window.settings_manager = SimpleNamespace(get_setting=lambda *_args, **_kwargs: True)
    request = Mock()
    window.cv_panel_widget.automatic_compute = SimpleNamespace(enabled=False, request=request)
    coordinator = SelectionCoordinator(window)

    coordinator.on_element_created_on_canvas("el-1")

    request.assert_called_once_with(force_save=True)
    assert not window.cv_panel_widget.async_auto_tune_calls
    assert not window.cv_panel_widget.apply_calls
    assert not window.info_panel_controller.added_views


def test_simplified_no_processing_keeps_raw_initial_view():
    window = _build_main_window(auto_apply=False, mode="без обработки")
    window.settings_manager = SimpleNamespace(get_setting=lambda *_args, **_kwargs: True)
    request = Mock()
    window.cv_panel_widget.automatic_compute = SimpleNamespace(enabled=True, request=request)

    SelectionCoordinator(window).on_element_created_on_canvas("el-1")

    request.assert_not_called()
    assert window.info_panel_controller.added_views == ["el-1"]
    assert not window.cv_panel_widget.async_auto_tune_calls


def test_simplified_parameter_change_saves_with_manual_auto_flag_disabled(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    _set_simplified(panel)
    panel.auto_recalculate_result_chk.setChecked(False)
    mark_params_dirty(panel)
    qtbot.waitUntil(lambda: bool(panel.submitted))
    assert len(panel.submitted) == 1 and panel.submitted[0].force_save


def test_simplified_debounce_does_not_apply_to_changed_selection(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    _set_simplified(panel)
    request_auto_recalculate_result(panel)
    panel.context = replace(panel.context, element_id="two")
    qtbot.wait(200)
    assert not panel.submitted


def test_simplified_shutdown_cancels_queued_apply(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    _set_simplified(panel)
    request_auto_recalculate_result(panel)
    panel.automatic_compute.shutdown()
    qtbot.wait(200)
    assert not panel.submitted


def test_simplified_live_toggle_restores_manual_recalculation_flag(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.auto_recalculate_result_chk.setChecked(False)
    _set_simplified(panel)
    assert request_auto_recalculate_result(panel)
    panel.automatic_compute.invalidate()
    _set_simplified(panel, False)
    assert not request_auto_recalculate_result(panel)
    assert not panel.submitted


def test_turning_simplified_off_before_debounce_obeys_manual_flag(qtbot, monkeypatch):
    panel = AutoPanel(qtbot, monkeypatch)
    panel.auto_recalculate_result_chk.setChecked(False)
    _set_simplified(panel)
    assert request_auto_recalculate_result(panel)
    _set_simplified(panel, False)
    qtbot.wait(200)
    assert not panel.submitted
