"""Changing CV input uses the owner, a one-use preview and a distinct run."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PySide6.QtWidgets import QCheckBox

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_ai_agent_cv_workflow import _Combo, _panel, _spec


def _scope_panel(qtbot, monkeypatch):
    panel, jobs, source = _panel()
    panel.apply_to_full_image_chk = QCheckBox()
    qtbot.addWidget(panel.apply_to_full_image_chk)
    panel.apply_to_full_image_chk.toggled.connect(lambda _value: panel.apply(force_save=False, show_warning_dialogs=False))
    full = SimpleNamespace(image=np.zeros((30, 40, 3), np.uint8), rect=(0, 0, 40, 30),
                           canonical_source_ref="source-A", source_revision=1, material_revision=1,
                           roi_input_token_payload=lambda: {**source, "scope": "full"})
    panel.context_ports.input.capture_full_image = lambda _: full
    panel.automatic_compute = SimpleNamespace(invalidate=Mock())
    panel._clear_full_image_data = Mock()
    monkeypatch.setattr("screen_selector.cv.segmentation.modes.disable_segment_click_mode", Mock())
    monkeypatch.setattr("screen_selector.cv.segmentation.modes._refresh_auto_tune_ui", Mock())
    monkeypatch.setattr("screen_selector.cv.panel.settings_access.save_cv_panel_apply_to_full_image_for_panel", Mock(return_value=True))
    return panel, jobs, source, full


def test_cv_input_scope_changes_real_input_without_auto_run_and_reverts(qtbot, monkeypatch):
    panel, jobs, _source, _full = _scope_panel(qtbot, monkeypatch)
    adapter = CVAgentAdapter(panel)
    spec = _spec("cv.set_input_scope")
    before = adapter.workflow._snapshot()
    args = {"scope": "full_image", "expected_revision": before["revision"]}
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["input_size"] == [40, 30]
    assert not panel.apply_to_full_image_chk.isChecked()
    applied = adapter.apply(ActionRequest(spec.kind, args, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    assert panel.apply_to_full_image_chk.isChecked()
    assert adapter.workflow._snapshot()["input_size"] == [40, 30]
    assert jobs.active_request is None
    panel.automatic_compute.invalidate.assert_called_once()
    panel._clear_full_image_data.assert_called_once()
    replay = adapter.apply(ActionRequest(spec.kind, args, confirmed=True, preview_token=preview.preview_token), spec)
    assert replay.status is ActionStatus.BLOCKED
    assert adapter.revert(applied.output_payload["revert_token"]).status is ActionStatus.APPLIED
    assert adapter.workflow._snapshot()["revision"] == before["revision"]


def test_cv_scope_rechecks_target_material_after_preview(qtbot, monkeypatch):
    panel, jobs, _source, full = _scope_panel(qtbot, monkeypatch)
    adapter = CVAgentAdapter(panel)
    spec = _spec("cv.set_input_scope")
    args = {"scope": "full_image", "expected_revision": adapter.workflow._snapshot()["revision"]}
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    full.material_revision += 1
    applied = adapter.apply(ActionRequest(spec.kind, args, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.error_code == "agent.cv.scope_stale"
    assert not panel.apply_to_full_image_chk.isChecked() and jobs.active_request is None


def test_cv_scope_requires_available_owner_material(qtbot, monkeypatch):
    panel, _jobs, _source, _full = _scope_panel(qtbot, monkeypatch)
    adapter = CVAgentAdapter(panel)
    spec = _spec("cv.set_input_scope")
    args = {"scope": "full_image", "expected_revision": adapter.workflow._snapshot()["revision"]}
    panel.context_ports.input.capture_full_image = lambda _: None
    assert adapter.preview(ActionRequest(spec.kind, args), spec).error_code == "agent.cv.scope_unavailable"
    assert not panel.apply_to_full_image_chk.isChecked()


def test_cv_scope_can_choose_full_image_without_a_selection(qtbot, monkeypatch):
    panel, jobs, _source, _full = _scope_panel(qtbot, monkeypatch)
    panel.context_ports.input.capture_selected_roi = lambda _: None
    adapter = CVAgentAdapter(panel)
    inspected = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    assert inspected.status is ActionStatus.APPLIED
    assert inspected.output_payload["input_available"] is False
    assert inspected.output_payload["input_size"] is None
    assert inspected.output_payload["roi_rect"] is None
    run = adapter.preview(ActionRequest("cv.run_current", {"expected_revision": inspected.output_payload["revision"]}), _spec("cv.run_current"))
    assert run.error_code == "agent.cv.input_unavailable" and jobs.active_request is None
    spec = _spec("cv.set_input_scope")
    args = {"scope": "full_image", "expected_revision": inspected.output_payload["revision"]}
    preview = adapter.preview(ActionRequest(spec.kind, args), spec)
    applied = adapter.apply(ActionRequest(spec.kind, args, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    assert adapter.workflow._snapshot()["input_size"] == [40, 30]
    assert jobs.active_request is None


def test_cv_bootstrap_no_processing_selects_graph_and_full_input_without_manual_ui(qtbot, monkeypatch):
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

    panel, jobs, source, _full = _scope_panel(qtbot, monkeypatch)
    panel.mode_box = _Combo(["no_processing", "single_method", "pipeline_linear", "pipeline_graph"])
    panel.context_ports.input.capture_selected_roi = lambda _: None
    graph = GraphSpec()
    panel.pipeline_editor = SimpleNamespace(get_runtime_mode_key=lambda: panel.mode_box.currentData(),
                                           get_graph_spec=lambda: graph)
    monkeypatch.setattr("screen_selector.cv.panel.mode.update_visible_groups_for_mode", lambda _: None)
    adapter = CVAgentAdapter(panel)
    monkeypatch.setattr(adapter.workflow, "_method_catalog", lambda: {
        "methods": [{"method_key": "text_ocr"}], "pipeline_modes": ["pipeline_linear", "pipeline_graph"]})
    initial = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    assert initial.status is ActionStatus.APPLIED
    assert initial.output_payload["recipe_available"] is False
    assert initial.output_payload["recipe_kind"] == "none"
    assert initial.output_payload["input_available"] is False
    args = {"expected_revision": initial.output_payload["revision"]}
    run = adapter.preview(ActionRequest("cv.run_current", args), _spec("cv.run_current"))
    assert run.error_code == "agent.cv.recipe_unavailable"
    assignment = adapter.preview(ActionRequest("cv.assign_current_workflow", {
        "subject_id": "fixture", "expected_cv_revision": args["expected_revision"],
        "expected_canvas_revision": "0" * 64}), _spec("cv.assign_current_workflow"))
    assert assignment.error_code == "agent.cv.assignment_unavailable"

    select = _spec("cv.select_method")
    select_args = {**args, "method_key": "pipeline_graph"}
    preview = adapter.preview(ActionRequest(select.kind, select_args), select)
    assert preview.status is ActionStatus.PREVIEW
    source["material_revision"] = 2
    stale = adapter.apply(ActionRequest(select.kind, select_args, confirmed=True,
                                       preview_token=preview.preview_token), select)
    assert stale.error_code == "agent.cv.workflow_stale"
    assert panel.mode_box.currentData() == "no_processing"
    source["material_revision"] = 1
    preview = adapter.preview(ActionRequest(select.kind, select_args), select)
    selected = adapter.apply(ActionRequest(select.kind, select_args, confirmed=True,
                                          preview_token=preview.preview_token), select)
    assert selected.status is ActionStatus.APPLIED, selected
    inspected = adapter.workflow._snapshot()
    assert inspected["recipe_available"] is True and inspected["recipe_kind"] == "graph"
    assert not inspected["input_available"]
    scope = _spec("cv.set_input_scope")
    scope_args = {"scope": "full_image", "expected_revision": inspected["revision"]}
    preview = adapter.preview(ActionRequest(scope.kind, scope_args), scope)
    changed = adapter.apply(ActionRequest(scope.kind, scope_args, confirmed=True,
                                         preview_token=preview.preview_token), scope)
    assert changed.status is ActionStatus.APPLIED, changed
    run = adapter.preview(ActionRequest("cv.run_current", {"expected_revision": changed.output_payload["revision"]}),
                          _spec("cv.run_current"))
    assert run.status is ActionStatus.PREVIEW, run
    assert run.preview_payload["input_size"] == [40, 30]
    assert jobs.active_request is None
    assert adapter.revert(selected.output_payload["revert_token"]).status is ActionStatus.APPLIED
    restored = adapter.workflow._snapshot()
    assert restored["recipe_available"] is False and restored["recipe_kind"] == "none"
    assert restored["ui_mode"] == "no_processing" and restored["scope"] == "full_image"
    panel.mode_box.values[0] = "unknown_mode"
    invalid = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    assert invalid.error_code == "agent.cv.workflow_unavailable"
