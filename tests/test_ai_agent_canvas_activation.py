"""Active Canvas target selection preserves CV authorship without executing it."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QCheckBox, QScrollArea

from ai_agent.adapters.cv_assignment import CVAssignmentActions
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.chat.task_grant import DelegatedTaskGrant
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.cv.history.manager import HistoryState
from screen_selector.cv.panel.automatic_compute import CVAutomaticCompute
from screen_selector.cv.panel.context_adapters import MainPanelHistoryPort
from screen_selector.selector.application.deferred_cv_binding import DeferredCVBindingController
from screen_selector.selector.application.selection_coordinator import SelectionCoordinator
from screen_selector.selector.application.canvas.interaction.session import CanvasInteractionSession, CanvasGestureKind
from screen_selector.selector.application.canvas.workspace.active_view_binding import CanvasActiveViewBinding
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.cv_panel import CVPanel
from screen_selector.selector.ui.canvas.workspace import CanvasPaneWidget, CanvasWorkspaceWidget
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_ai_agent_cv_workflow_assignment import _request as binding_request
from tests.test_cv_history_selection_sync import _panel
from tests.test_selector_canvas_selection_area_multi_selection import _mouse_press, _mouse_release
from tests.test_canvas_interaction_gestures import use_tool


commands = commands_fixture


@pytest.fixture
def activation(commands, qtbot, monkeypatch):
    canvas = commands.canvas
    image = QImage(128, 128, QImage.Format.Format_RGB888)
    image.fill(0x446688)
    canvas.set_image_source(CanvasImageSource.from_qimage(image, source_ref="activation-source"))
    for element in canvas.elements_cache.values():
        element.properties["geometry_source_revision"] = canvas.geometry_source_revision_token()
    feature = canvas.features_cache["feat_1"]
    feature.geometry = replace(feature.geometry, source_revision=canvas.geometry_source_revision_token())
    panel = _panel(qtbot, selected_id="")
    panel.current_selection_context_token = lambda: canvas.build_selection_context_token(
        canvas.selection_subject.id if canvas.selection_subject.kind.value == "element" else "")
    panel._refresh_mode_workspaces_for_context = Mock()
    panel.sync_to_selected_element = lambda identity, **kwargs: CVPanel.sync_to_selected_element(panel, identity, **kwargs)
    panel.context_ports = SimpleNamespace(history=MainPanelHistoryPort(), jobs=SimpleNamespace(is_running=False))
    panel.automatic_compute = CVAutomaticCompute(panel)
    panel.auto_compute_cost_chk = QCheckBox(panel)
    panel.auto_compute_cost_chk.setChecked(True)
    panel.apply_to_full_image_chk = QCheckBox(panel)
    panel.apply_to_full_image_chk.setChecked(True)
    panel.pipeline_editor = SimpleNamespace(draft={"type": "authored"}, refresh_runtime_previews=Mock())
    panel.method_params_editor = SimpleNamespace(params={"threshold": 71})
    owner = canvas.main_window_logic
    owner.canvas_controller = canvas
    owner.selection_manager = canvas.selection_manager
    owner.info_panel_controller = Mock()
    owner.tools_panel = None
    owner.cv_panel_widget = panel
    owner.deferred_cv_binding = DeferredCVBindingController(owner, panel)
    panel.mw = owner
    coordinator = SelectionCoordinator(owner)
    owner.selection_coordinator = coordinator
    canvas.selection_subject_changed.connect(coordinator.on_subject_selected)
    monkeypatch.setattr(coordinator, "_refresh_cv_auto_tune_ui", lambda: None)
    monkeypatch.setattr("screen_selector.cv.utils.roi.get_selected_roi",
                        lambda _panel: (np.zeros((10, 10, 3), np.uint8), QRectF(0, 0, 10, 10)))
    adapter = commands.runtime.action_router.adapters["selector_commands"]
    spec = commands.runtime.action_router.registry.get("canvas.activate_object")
    yield SimpleNamespace(canvas=canvas, panel=panel, coordinator=coordinator,
                          owner=owner, adapter=adapter, spec=spec, commands=commands)
    panel.automatic_compute.shutdown()


def _args(state, *, kind="element", identity="1"):
    return {"object_kind": kind, "subject_id": identity,
            "expected_revision": state.commands.service.capture_turn_revision().digest}


def _apply(state, args):
    preview = state.adapter.preview(ActionRequest(state.spec.kind, args), state.spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    return state.adapter.apply(ActionRequest(state.spec.kind, args, confirmed=True,
                               preview_token=preview.preview_token), state.spec)


def _attach_interaction_session(state, qtbot):
    """Use the composed session owner, with real workspace and active binding."""
    scroll = QScrollArea()
    scroll.setWidget(state.canvas.view)
    pane = CanvasPaneWidget(pane_id="primary", canvas_view=state.canvas.view,
                           scroll_area=scroll, read_only=False, label="primary")
    workspace = CanvasWorkspaceWidget(primary_pane=pane)
    qtbot.addWidget(workspace)
    state.canvas.projection_hub.register_pane("primary", state.canvas.view, visibility_owner=pane)
    binding = CanvasActiveViewBinding(canvas_controller=state.canvas, workspace=workspace,
                                     main_window=state.owner, parent=workspace)
    session = CanvasInteractionSession(canvas_controller=state.canvas, workspace=workspace,
                                       active_view_binding=binding, parent=workspace)
    state.canvas.interaction_session = session
    return session


def test_idle_composed_interaction_session_allows_activation(activation, qtbot):
    state = activation
    session = _attach_interaction_session(state, qtbot)
    assert session.gesture_lease is None and session.switch_state == "idle"
    assert not state.coordinator.draft_activation_block_reason()
    applied = _apply(state, _args(state))
    assert applied.status is ActionStatus.APPLIED, applied
    assert state.canvas.selection_subject == SelectionSubject.element("1")
    assert state.panel._history_manager.active_context.element_id == "1"
    assert session.gesture_lease is None


@pytest.mark.parametrize("kind", [CanvasGestureKind.POINTER, CanvasGestureKind.REGION_DRAFT])
def test_owned_interaction_lease_blocks_apply_without_finalizing(activation, qtbot, kind):
    state = activation
    session = _attach_interaction_session(state, qtbot)
    args = _args(state)
    preview = state.adapter.preview(ActionRequest(state.spec.kind, args), state.spec)
    assert preview.status is ActionStatus.PREVIEW
    before = state.canvas.selection_subject
    lease = session.acquire_gesture(session.active_pane_id, kind=kind)
    assert lease is not None
    result = state.adapter.apply(ActionRequest(state.spec.kind, args, confirmed=True,
        preview_token=preview.preview_token), state.spec)
    assert result.status is ActionStatus.BLOCKED and result.error_code == "agent.canvas.busy"
    assert session.gesture_lease is lease
    assert state.canvas.selection_subject == before
    assert state.commands.history.stack.count() == 0
    assert session.finish_gesture(session.active_pane_id, kind=kind)


def test_pending_region_draft_blocks_even_without_interaction_lease(activation, qtbot):
    state = activation
    session = _attach_interaction_session(state, qtbot)
    use_tool(state.canvas, click_create=True)
    state.canvas.handle_mouse_press(_mouse_press(90, 90, Qt.KeyboardModifier.NoModifier))
    state.canvas.handle_mouse_release(_mouse_release(90, 90))
    draft = state.canvas.element_controller.region_draft
    assert draft is not None
    assert session.gesture_lease is None
    assert not state.canvas.input_binding.gesture_active
    before = state.canvas.selection_subject
    result = state.adapter.preview(ActionRequest(state.spec.kind, _args(state)), state.spec)
    assert result.status is ActionStatus.BLOCKED and result.error_code == "agent.canvas.busy"
    assert state.canvas.element_controller.region_draft is draft
    assert state.canvas.selection_subject == before
    assert state.commands.history.stack.count() == 0
    state.canvas.cancel_region_draft()


def test_selection_set_is_not_active_target_and_activation_preserves_cv_draft(activation):
    state = activation
    query = state.commands.service.query({"element_ids": ["1"]})
    token, _ = state.commands.service.prepare(query["query_ref"], "select", {})
    state.commands.service.apply(token, query["query_ref"], "select", {})
    assert tuple(subject.id for subject in state.canvas.selection_set) == ("1",)
    assert state.canvas.selection_subject != SelectionSubject.element("1")
    assert state.panel.current_selection_context_token().element_id == ""
    state.panel.automatic_compute.request()
    assert state.panel.automatic_compute.timer.isActive()
    restored = []
    state.panel._history_manager.state_restored.connect(restored.append)
    state.panel._history_manager.push(HistoryState(id="saved", selection_element_id="1",
        context_token=state.canvas.build_selection_context_token("1").to_dict(),
        pipeline_spec={"saved": "different"}))
    state.owner.deferred_cv_binding.restore = Mock(side_effect=AssertionError("Hidden restore"))
    applied = _apply(state, _args(state))
    assert applied.status is ActionStatus.APPLIED, applied
    assert applied.output_payload["draft_preserved"] and applied.output_payload["results_invalidated"]
    assert applied.output_payload["refresh_cv_required"]
    assert state.canvas.selection_subject == SelectionSubject.element("1")
    assert state.panel.current_selection_context_token().element_id == "1"
    assert state.panel._history_manager.active_context.element_id == "1"
    assert state.panel.pipeline_editor.draft == {"type": "authored"}
    assert state.panel.method_params_editor.params == {"threshold": 71}
    assert state.panel.apply_to_full_image_chk.isChecked()
    assert state.panel.last_detections is None and state.panel._last_result_frame is None
    assert not state.panel.automatic_compute.timer.isActive() and not restored
    state.owner.deferred_cv_binding.restore.assert_not_called()
    assert state.commands.history.stack.count() == 0


def test_full_image_assignment_accepts_activated_element_and_one_undo(activation):
    state = activation
    snapshot = lambda: {"revision": "a" * 64, "mode": "Text / OCR", "ui_mode": "single_method",
                        "scope": "full_image", "input_token": {"source": "fixed"}}
    actions = CVAssignmentActions(state.panel, CVPreviewTransactions(), snapshot)
    actions._capture = lambda _: binding_request(state.canvas, state.panel.current_selection_context_token(), full_image=True)
    spec = next(spec for spec in cv_workflow_specs() if spec.kind == "cv.assign_current_workflow")
    args = {"subject_id": "1", "expected_cv_revision": "a" * 64,
            "expected_canvas_revision": state.commands.service.capture_turn_revision().digest}
    blocked = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert blocked.status is ActionStatus.BLOCKED
    assert "canvas.activate_object" in blocked.message
    assert _apply(state, _args(state)).status is ActionStatus.APPLIED
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = actions.dispatch(ActionRequest(spec.kind, args, confirmed=True,
        preview_token=preview.preview_token), spec, ActionStatus.APPLIED)
    assert applied.status is ActionStatus.APPLIED, applied
    assert element_binding(state.canvas.elements_cache["1"])["full_image"] is True
    assert state.commands.history.stack.count() == 1
    assert state.commands.history.undo().ok
    assert element_binding(state.canvas.elements_cache["1"]) is None


def test_feature_activation_is_finite_and_preserves_selection_set(activation):
    state = activation
    state.canvas.set_selection_set(element_ids=["1", "2"])
    applied = _apply(state, _args(state, kind="feature", identity="feat_1"))
    assert applied.status is ActionStatus.APPLIED, applied
    assert state.canvas.selection_subject == SelectionSubject.feature("feat_1")
    assert tuple(subject.id for subject in state.canvas.selection_set) == ("1", "2")
    state.owner.info_panel_controller.update_for_new_feature_selection.assert_called_with("feat_1")


@pytest.mark.parametrize("change", ["stale", "locked", "hidden", "missing", "invalid", "run", "gesture", "geometry_draft", "annotation"])
def test_activation_revalidates_owner_before_apply(activation, change):
    state = activation
    args = _args(state)
    preview = state.adapter.preview(ActionRequest(state.spec.kind, args), state.spec)
    assert preview.status is ActionStatus.PREVIEW
    before = state.canvas.selection_subject
    if change == "stale":
        state.canvas.elements_cache["1"].name = "changed"
    elif change == "locked":
        state.canvas.locked_canvas_objects.add((before.kind.__class__.ELEMENT, "1"))
    elif change == "hidden":
        state.canvas.hidden_element_ids.add("1")
    elif change == "missing":
        del state.canvas.elements_cache["1"]
    elif change == "invalid":
        state.canvas.elements_cache["1"].x2 = 900
    elif change == "run":
        state.panel.context_ports.jobs.is_running = True
    elif change == "gesture":
        state.canvas.begin_document_gesture(None)
    elif change == "geometry_draft":
        assert state.canvas.begin_geometry_edit("2")
    else:
        state.owner.ui_manager.voice_annotation_handler = SimpleNamespace(
            is_widget_visible=lambda: True, has_active_session=lambda: True,
            force_finalize_annotation=Mock(side_effect=AssertionError("Manual annotation finalized")))
    applied = state.adapter.apply(ActionRequest(state.spec.kind, args, confirmed=True,
        preview_token=preview.preview_token), state.spec)
    assert applied.status is ActionStatus.BLOCKED, applied
    assert state.canvas.selection_subject == before
    assert state.commands.history.stack.count() == 0
    if change == "gesture":
        state.canvas.end_document_gesture()
    elif change == "geometry_draft":
        assert state.canvas._geometry_edit_manager.session is not None
        assert state.canvas.finalize_pending_geometry_edit(trigger="test_cleanup")
    assert state.adapter.apply(ActionRequest(state.spec.kind, args, confirmed=True,
        preview_token=preview.preview_token), state.spec).error_code == "agent.canvas.preview_expired"


@pytest.mark.parametrize("change", ["locked", "hidden", "missing", "source", "invalid"])
def test_unavailable_target_cannot_mint_a_preview_with_fresh_revision(activation, change):
    state = activation
    if change == "locked":
        state.canvas.locked_canvas_objects.add((SelectionSubject.element("1").kind, "1"))
    elif change == "hidden":
        state.canvas.hidden_element_ids.add("1")
    elif change == "missing":
        del state.canvas.elements_cache["1"]
    elif change == "source":
        state.canvas.elements_cache["1"].properties["geometry_source_revision"] = "another-source"
    else:
        state.canvas.elements_cache["1"].x2 = 900
    result = state.adapter.preview(ActionRequest(state.spec.kind, _args(state)), state.spec)
    assert result.status is ActionStatus.BLOCKED and not result.preview_token
    # A hidden object exists: only the missing one is reported as deleted.
    assert result.error_code == "agent.canvas." + {
        "locked": "objects_locked", "hidden": "object_hidden", "missing": "missing_subject",
        "source": "owner_rejected", "invalid": "invalid_geometry"}[change]


def test_unchanged_activation_explicitly_invalidates_results_and_does_not_run(activation):
    state = activation
    assert _apply(state, _args(state)).status is ActionStatus.APPLIED
    state.panel.last_detections = [{"current": "result"}]
    result = _apply(state, _args(state))
    assert result.status is ActionStatus.APPLIED and result.output_payload["results_invalidated"]
    assert state.panel.last_detections is None
    assert not state.panel.automatic_compute.timer.isActive()


def test_ordinary_gui_activation_keeps_existing_history_policy(activation, monkeypatch):
    state = activation
    sync = Mock(return_value=False)
    monkeypatch.setattr(state.panel, "sync_to_selected_element", sync)
    monkeypatch.setattr(state.owner.deferred_cv_binding, "has_binding", Mock(return_value=True))
    restore = Mock(return_value=True)
    monkeypatch.setattr(state.owner.deferred_cv_binding, "restore", restore)
    monkeypatch.setattr(state.owner.deferred_cv_binding, "availability_for", lambda _id: {"available": True})
    request = Mock()
    monkeypatch.setattr(state.panel.automatic_compute, "request", request)
    state.coordinator.on_element_selected_from_panel("1")
    sync.assert_called_with("1")
    restore.assert_called_with("1")
    request.assert_called()
    assert state.coordinator._draft_activation_subject is None


def test_passive_sync_exception_is_reported_and_scope_restored(activation, monkeypatch):
    state = activation
    monkeypatch.setattr(state.panel, "sync_to_selected_element", Mock(side_effect=RuntimeError("sync failed")))
    applied = _apply(state, _args(state))
    assert applied.status is ActionStatus.BLOCKED
    assert state.coordinator._draft_activation_subject is None
    assert state.coordinator._draft_activation_error is None


def test_nested_activation_scope_is_restored_and_outer_does_not_claim_success(activation):
    state = activation
    nested = []
    def activate_nested(subject):
        if subject == SelectionSubject.element("1"):
            state.coordinator.activate_object(SelectionSubject.element("2"), preserve_cv_draft=True)
            nested.append(state.coordinator._draft_activation_subject)
    state.canvas.selection_subject_changed.connect(activate_nested)
    applied = _apply(state, _args(state))
    assert applied.status is ActionStatus.BLOCKED
    assert nested == [SelectionSubject.element("1")]
    assert state.canvas.selection_subject == SelectionSubject.element("2")
    assert state.panel._history_manager.active_context.element_id == "2"
    assert state.coordinator._draft_activation_subject is None
    assert state.coordinator._draft_activation_error is None


def test_activation_native_catalog_requires_inspection_and_delegated_receipt(activation):
    state = activation
    session = state.commands.runtime.create_tool_session(state.commands.request, state.commands.context)
    dispatcher = AgentToolDispatcher(session)
    entry = next(entry for entry in dispatcher.catalog if entry["name"] == "canvas.activate_object")
    assert entry["input_schema"]["properties"]["object_kind"]["enum"] == ["element", "feature"]
    assert entry["execution"] == "prepare_for_confirmation"
    assert state.commands.runtime.action_router.registry.get("canvas.activate_object") is not None
    args = _args(state)
    assert session.invoke("canvas.activate_object", args).payload["error_code"] == "agent.canvas.object_read_required"
    output = session.invoke("canvas.inspect_objects", {}).payload["output"]
    args["expected_revision"] = output["revision"]
    execution = session.invoke("canvas.activate_object", args)
    assert execution.proposed_actions, execution.payload
    proposal = execution.proposed_actions[0]
    grant = DelegatedTaskGrant("task", "", "", frozenset(session._available_specs))
    digest = grant.require(task_id="task", project_path="", action_id="activation",
                           kind="canvas.activate_object", arguments=args)
    grant.begin_action("activation", "canvas.activate_object", digest)
    applied = state.commands.runtime.apply_action(ActionRequest("canvas.activate_object", args,
        state.commands.context, confirmed=True, preview_token=proposal["preview_token"]))
    assert applied.status is ActionStatus.APPLIED, applied
    grant.finish_action("activation", applied.status.value)
    assert grant.receipts["activation"]["status"] == "applied"
    assert applied.output_payload["subject_id"] == "1"
    dispatcher.cancel()
