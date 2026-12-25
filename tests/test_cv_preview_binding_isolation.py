"""Preserved drafts never become another object's durable recipe on refresh."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtWidgets import QCheckBox, QPushButton

from ai_agent.adapters.cv_assignment import CVAssignmentActions
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.ui.cv_panel import CVPanel
from screen_selector.selector.application.canvas.workspace.layer_controller import CanvasLayerController
from tests.test_ai_agent_canvas_activation import activation, commands
from tests.test_ai_agent_cv_workflow_assignment import _request
from test_cv_automatic_compute import AutoPanel


@pytest.mark.parametrize("deferred", [False, True], ids=["preview-admitted", "cost-deferred"])
def test_preserved_lock_preview_and_real_autosave_keep_hud_binding(
    activation, tmp_path, monkeypatch, deferred,
):
    state = activation
    canvas, panel = state.canvas, state.panel
    canvas.canvas_layer_controller = CanvasLayerController(
        canvas_view=canvas.canvas_view, canvas_controller=canvas, parent=canvas)
    hud = ScreenElement(4, 5, 35, 37, id="27", name="HUD numeric")
    canvas.graph_manager.add_element(hud)
    state.coordinator.activate_object(SelectionSubject.element("27"), preserve_cv_draft=True)
    owner = state.owner.deferred_cv_binding
    hud_spec = serialize_pipeline_spec(PipelineSpec(steps=[new_step("canny", {"threshold1": 27})]))
    lock_spec = serialize_pipeline_spec(PipelineSpec(steps=[new_step("canny", {"threshold1": 13})]))
    def request(spec):
        token = panel.current_selection_context_token()
        captured = _request(canvas, token)
        captured.mode, captured.ui_mode = "Pipeline", "pipeline_linear"
        captured.pipeline_json = json.dumps(spec)
        captured.image = np.zeros((32, 31, 3), np.uint8)
        captured.force_save, captured.live_preview, captured.automatic = False, True, True
        captured.automatic_revision = panel.automatic_compute.revision
        return captured
    owner.assign_request(request(hud_spec), element_id="27")
    manager = DataManager(canvas, auto_save_base_dir=str(tmp_path / "autosave"))
    canvas.data_manager = manager
    # Publish the source once, so the following comparison excludes legitimate
    # source-ref rebasing performed by the normal persistence owner.
    assert manager.save_auto_save_now()[0]
    expected = deepcopy(element_binding(canvas.elements_cache["27"]))
    original_lifecycle = deepcopy(canvas.elements_cache["27"].properties["cv_compute_lifecycle"])
    owner.cv_states._items.clear()  # Hydrate from the persisted HUD intent.
    original_state = deepcopy(owner.state_for("27"))
    panel.pipeline_editor.draft = deepcopy(lock_spec)
    state.coordinator.activate_object(SelectionSubject.element("27"), preserve_cv_draft=True)
    assert panel.pipeline_editor.draft == lock_spec
    panel.auto_compute_cost_chk.setChecked(deferred)
    monkeypatch.setattr("screen_selector.cv.panel.automatic_compute.request_cost_inputs",
                        lambda _request: (_ for _ in ()).throw(ValueError("unknown cost")))

    foreign_request = request(lock_spec)
    admitted = panel.automatic_compute.admit(foreign_request, automatic=True)
    owner._on_submitted(foreign_request)
    for outcome in ("error", "stale", "ready"):
        owner._on_completed(foreign_request, outcome, False)
    assert owner.cv_states.get("27") == original_state
    assert canvas.elements_cache["27"].properties["cv_compute_lifecycle"] == original_lifecycle

    assert admitted is (not deferred)
    assert (panel.automatic_compute.pending is not None) is deferred
    assert element_binding(canvas.elements_cache["27"]) == expected
    snapshot = manager.capture_auto_save_snapshot()
    path = manager.get_auto_save_filepath()
    assert manager.save_annotations_from_snapshot(snapshot, path)
    saved = json.loads(open(path, encoding="utf-8").read())
    saved_hud = next(row for row in saved["gui_elements"] if row["id"] == "27")
    assert saved_hud["properties"]["cv_compute_binding"] == expected
    assert saved_hud["properties"]["cv_compute_lifecycle"] == original_lifecycle
    assert element_binding(canvas.elements_cache["27"]) == expected
    # The reviewed explicit assignment still owns a real undoable mutation.
    actions = CVAssignmentActions(panel, CVPreviewTransactions(), lambda: {"revision": "a" * 64})
    actions._capture = lambda _snapshot: request(lock_spec)
    spec = next(item for item in cv_workflow_specs() if item.kind == "cv.assign_current_workflow")
    args = {"subject_id": "27", "expected_cv_revision": "a" * 64,
            "expected_canvas_revision": state.commands.service.capture_turn_revision().digest}
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW, preview
    count = state.commands.history.stack.count()
    applied = actions.dispatch(ActionRequest(spec.kind, args, confirmed=True,
        preview_token=preview.preview_token), spec, ActionStatus.APPLIED)
    assert applied.status is ActionStatus.APPLIED, applied
    assert element_binding(canvas.elements_cache["27"])["pipeline"] == lock_spec
    assert state.commands.history.stack.count() == count + 1
    assert state.commands.history.undo().ok
    assert element_binding(canvas.elements_cache["27"]) == expected
    manager.stop_auto_save()


@pytest.mark.parametrize("force_save,automatic,explicit_run,assigned", [
    (False, True, False, False), (True, True, False, False),
    (False, False, True, False), (True, False, False, True),
])
def test_only_authored_manual_apply_emits_assignment(
    qtbot, monkeypatch, force_save, automatic, explicit_run, assigned,
):
    panel = AutoPanel(qtbot, monkeypatch)
    events = []
    panel.automatic_compute.authored_apply.connect(events.append)
    panel.apply(force_save=force_save, automatic=automatic, explicit_run=explicit_run)
    assert bool(events) is assigned
    assert len(panel.submitted) == 1
    if assigned:
        assert events == panel.submitted


def test_main_apply_button_does_not_pass_qt_checked_as_save_intent(qtbot):
    owner = SimpleNamespace()
    for button, callback in (("apply_btn", "apply"), ("save_btn", "save"),
        ("save_to_results_btn", "save_mask_to_results"), ("save_segments_btn", "save_segments_to_results"),
        ("edit_segment_colors_btn", "edit_segment_colors"), ("add_btn", "add_elements"),
        ("reset_btn", "reset_params"), ("export_svg_btn", "export_svg"),
        ("export_png_btn", "export_png"), ("export_mask_svg_btn", "export_mask_svg"),
        ("export_mask_png_btn", "export_mask_png"), ("clear_overlay_btn", "clear_overlay")):
        widget = QPushButton()
        qtbot.addWidget(widget)
        setattr(owner, button, widget)
        setattr(owner, callback, Mock())
    owner.apply_to_full_image_chk, owner.per_segment_color_chk = QCheckBox(), QCheckBox()
    qtbot.addWidget(owner.apply_to_full_image_chk)
    qtbot.addWidget(owner.per_segment_color_chk)
    CVPanel._connect_action_signals(owner)
    owner.apply_btn.click()
    owner.apply.assert_called_once_with(force_save=True)
    owner.save.assert_not_called()


def test_presentation_apply_button_has_the_same_explicit_save_intent(qtbot):
    from tests.test_cv_panel_roles import _presentation
    panel = _presentation(qtbot)
    panel.apply = Mock()
    panel.apply_btn.click()
    panel.apply.assert_called_once_with(force_save=True)
