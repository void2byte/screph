"""Agent CV intent is durable through the Selector owner and one undo entry."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from ai_agent.adapters.cv_assignment import CVAssignmentActions
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.cv.panel.context_adapters import MainPanelInputPort
from screen_selector.selector.application.canvas.presentations.controller import CanvasPresentationController
from screen_selector.selector.application.canvas.presentations.roi_source_router import CanvasRoiSourceRouter
from screen_selector.selector.application.deferred_cv_binding import DeferredCVBindingController
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.ui.canvas.adapters.source_navigation import _present_verified_binding
from tests.test_ai_agent_element_commands import commands as commands_fixture
from tests.test_ai_agent_canvas_frames import frame_owner as frame_owner_fixture
from test_cv_automatic_compute import AutoPanel
from tests.test_selector_active_presentation_roi import _Workspace


commands = commands_fixture
frame_owner = frame_owner_fixture


def _request(canvas, token, *, full_image=False):
    source = canvas.image_source
    return SimpleNamespace(
        mode="Text / OCR", ui_mode="single_method", cv_app_mode="general",
        params_json='{"language":"eng"}', pipeline_json="{}", method_flow_json="{}",
        is_full_image=full_image, context_revision=token.stable_key,
        roi_input_token=lambda: {"presentation_kind": "source",
                                 "canonical_source_sha256": "sha256:" + source.context.source_image_sha256.removeprefix("sha256:")},
        execution_recipe=lambda: SimpleNamespace(lineage=SimpleNamespace(
            canonical_source_ref=source.source_ref)),
    )


def _drawn_on_the_shown_image(canvas, identity):
    canvas.elements_cache[identity].properties["geometry_source_revision"] = canvas.geometry_source_revision_token()


def _actions(commands, qtbot, monkeypatch):
    canvas = commands.canvas
    subject_id = next(iter(canvas.elements_cache))
    _drawn_on_the_shown_image(canvas, subject_id)
    token = canvas.build_selection_context_token(subject_id)
    panel = AutoPanel(qtbot, monkeypatch, mode="Text / OCR")
    panel.current_selection_context_token = lambda: token
    owner = SimpleNamespace(
        canvas_controller=canvas,
        selection_manager=SimpleNamespace(get_element_by_id=canvas.elements_cache.get),
    )
    panel.mw = owner
    owner.deferred_cv_binding = DeferredCVBindingController(owner, panel)
    snapshot = lambda: {"revision": "a" * 64, "mode": "Text / OCR",
                        "ui_mode": "single_method", "scope": "selected_roi",
                        "input_token": {"source": "fixed"}}
    actions = CVAssignmentActions(panel, CVPreviewTransactions(), snapshot)
    actions._capture = lambda _snapshot: _request(canvas, token)
    spec = next(s for s in cv_workflow_specs() if s.kind == "cv.assign_current_workflow")
    args = {"subject_id": subject_id, "expected_cv_revision": "a" * 64,
            "expected_canvas_revision": commands.service.capture_turn_revision().digest}
    return actions, spec, args, canvas


def test_agent_assigns_cv_workflow_with_one_canvas_undo(commands, frame_owner, qtbot, monkeypatch):
    actions, spec, args, canvas = _actions(commands, qtbot, monkeypatch)
    gone = actions.dispatch(ActionRequest(spec.kind, {**args, "subject_id": "gone"}), spec, ActionStatus.PREVIEW)
    assert gone.error_code == "agent.canvas.missing_subject" and "gone" in gone.output_payload["reason"]
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW, preview.message
    assert element_binding(canvas.elements_cache[args["subject_id"]]) is None
    applied = actions.dispatch(ActionRequest(spec.kind, args, confirmed=True,
                                             preview_token=preview.preview_token),
                               spec, ActionStatus.APPLIED)
    assert applied.status is ActionStatus.APPLIED, applied
    assert commands.history.stack.count() == 1
    stored = element_binding(canvas.elements_cache[args["subject_id"]])
    assert stored["mode"] == "Text / OCR"
    assert stored["params"] == {"language": "eng"}
    assert actions.panel.mw.deferred_cv_binding.state_for(args["subject_id"]).state == "assigned"
    assert commands.history.undo().ok
    assert element_binding(canvas.elements_cache[args["subject_id"]]) is None
    assert actions.panel.mw.deferred_cv_binding.state_for(args["subject_id"]) is None
    assert commands.history.redo().ok
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == stored
    assert actions.panel.mw.deferred_cv_binding.state_for(args["subject_id"]).state.value == "assigned"


def test_agent_assignment_blocks_stale_canvas_after_preview(commands, frame_owner, qtbot, monkeypatch):
    actions, spec, args, canvas = _actions(commands, qtbot, monkeypatch)
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW, preview.message
    canvas.elements_cache[args["subject_id"]].name = "Changed"
    applied = actions.dispatch(ActionRequest(spec.kind, args, confirmed=True,
                                             preview_token=preview.preview_token),
                               spec, ActionStatus.APPLIED)
    assert applied.status is ActionStatus.BLOCKED
    assert commands.history.stack.count() == 0


def _capturing_actions(commands, frame_owner, qtbot, monkeypatch, *, memory_source=False):
    """Capture the real Source presentation and compile the real apply request."""
    canvas = commands.canvas
    if memory_source:
        frame_owner.source = CanvasImageSource.from_qimage(frame_owner.source.image)
        canvas.set_image_source(frame_owner.source)
    subject_id = next(iter(canvas.elements_cache))
    _drawn_on_the_shown_image(canvas, subject_id)
    panel = AutoPanel(qtbot, monkeypatch, mode="Edges")
    panel.current_selection_context_token = lambda: canvas.build_selection_context_token(subject_id)
    owner = SimpleNamespace(
        canvas_controller=canvas,
        selection_manager=SimpleNamespace(get_element_by_id=canvas.elements_cache.get),
        settings_manager=panel.context_ports.settings.parameter_store,
    )
    panel.mw = owner
    owner.deferred_cv_binding = DeferredCVBindingController(owner, panel)
    workspace = _Workspace()
    workspace.set_single_layout()
    presentations = CanvasPresentationController(canvas_controller=canvas, workspace=workspace)
    router = CanvasRoiSourceRouter(main_window=owner, workspace=workspace,
                                  presentation_controller=presentations)
    # Assign the router without bind_panel's automatic-recalculation notifications.
    # Capturing pixels still executes the production presentation/input path.
    panel.roi_source_router = router
    panel.context_ports.input = MainPanelInputPort(owner, panel.execution_context)
    def snapshot():
        pixels = panel.context_ports.input.capture_full_image(panel)
        assert pixels is not None, panel.last_roi_error
        return {"revision": "b" * 64, "mode": "Edges", "ui_mode": "single_method",
                "scope": "full_image", "input_token": pixels.roi_input_token_payload()}
    actions = CVAssignmentActions(panel, CVPreviewTransactions(), snapshot)
    # Keep QObject owners alive for the complete dispatch.
    actions.source_owners = (workspace, presentations, router)
    spec = next(s for s in cv_workflow_specs() if s.kind == "cv.assign_current_workflow")
    args = {"subject_id": subject_id, "expected_cv_revision": "b" * 64,
            "expected_canvas_revision": commands.service.capture_turn_revision().digest}
    return actions, spec, args, canvas


def _assert_no_assignment(commands, actions, args, before_properties):
    assert commands.canvas.elements_cache[args["subject_id"]].properties == before_properties
    assert element_binding(commands.canvas.elements_cache[args["subject_id"]]) is None
    assert commands.history.stack.count() == 0
    assert not actions.previews._preview_transactions
    assert not actions.panel.mw.deferred_cv_binding.cv_states._items
    assert not actions.panel.submitted


def test_processing_can_be_assigned_on_an_image_which_is_not_saved_yet(commands, frame_owner, qtbot, monkeypatch):
    actions, spec, args, canvas = _capturing_actions(
        commands, frame_owner, qtbot, monkeypatch, memory_source=True)
    assert not actions.panel.current_selection_context_token().source_ref
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW, preview.message
    captured = actions._capture(actions.snapshot())
    owner = actions.panel.mw.deferred_cv_binding
    binding = owner.assign_request(captured, element_id=args["subject_id"])
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == binding


def test_processing_set_up_on_a_processed_view_is_refused(commands, frame_owner, qtbot, monkeypatch):
    actions, _spec, args, canvas = _capturing_actions(commands, frame_owner, qtbot, monkeypatch)
    captured = actions._capture(actions.snapshot())
    token = {**captured.roi_input_token(), "presentation_kind": "processed_raster", "presentation_id": "edges"}
    captured = replace(captured, input_token_json=json.dumps(token))
    before = dict(canvas.elements_cache[args["subject_id"]].properties or {})
    with pytest.raises(ValueError, match="обработанное изображение"):
        actions.panel.mw.deferred_cv_binding.assign_request(captured, element_id=args["subject_id"])
    _assert_no_assignment(commands, actions, args, before)


def test_another_shown_frame_is_rejected_before_preview(commands, frame_owner, qtbot, monkeypatch):
    actions, spec, args, canvas = _capturing_actions(commands, frame_owner, qtbot, monkeypatch)
    element = canvas.elements_cache[args["subject_id"]]
    element.properties = {**(element.properties or {}), "geometry_source_revision": "0" * 64}
    args["expected_canvas_revision"] = commands.service.capture_turn_revision().digest
    captured = actions._capture(actions.snapshot())
    assert captured.execution_recipe().lineage.canonical_source_ref == canvas.image_source.source_ref
    before = dict(element.properties)
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.BLOCKED
    assert "другой кадр" in preview.message
    assert not preview.preview_token and not preview.preview_payload
    _assert_no_assignment(commands, actions, args, before)


def test_owner_revalidates_the_shown_frame_before_assignment(commands, frame_owner, qtbot, monkeypatch):
    actions, _spec, args, canvas = _capturing_actions(commands, frame_owner, qtbot, monkeypatch)
    owner = actions.panel.mw.deferred_cv_binding
    captured = actions._capture(actions.snapshot())
    assert owner.validate_assignment(captured, element_id=args["subject_id"])
    element = canvas.elements_cache[args["subject_id"]]
    element.properties = {**(element.properties or {}), "geometry_source_revision": "0" * 64}
    before = dict(element.properties)
    with pytest.raises(ValueError, match="другой кадр"):
        owner.assign_request(captured, element_id=args["subject_id"])
    _assert_no_assignment(commands, actions, args, before)


@pytest.mark.parametrize("authored", ["saved", "timeline"])
def test_processing_stays_with_a_saved_frame_which_canvas_has_gone_to(
    commands, frame_owner, qtbot, monkeypatch, authored,
):
    """Going to a saved object shows its frame by the saved file; Capture knows the same frame by the timeline."""
    actions, spec, args, canvas = _capturing_actions(commands, frame_owner, qtbot, monkeypatch)
    asset, saved = "asset@revision", "artifacts/base_screenshot.png"
    timeline = {"timeline_id": "timeline", "timeline_revision": 1, "frame_index": 0,
                "source_ref": asset, "frame_ref": f"{asset}:0"}
    context = replace(canvas.image_source.context, source_image_ref="", metadata={"preview_timeline_context": timeline})
    canvas.set_image_source(replace(canvas.image_source, context=context, source_ref=asset, frame_ref=f"{asset}:0"))
    subject = args["subject_id"]
    assert canvas.build_selection_context_token(subject).source_ref == asset

    digest = "ab" * 32
    # The region itself is older than the save, or is drawn on the frame opened from the timeline.
    name, pixels = (saved, digest) if authored == "saved" else (asset, context.source_image_sha256)
    canvas.elements_cache[subject].properties.update(
        geometry_source_ref=name, geometry_source_frame_ref=f"{asset}:0", geometry_source_sha256=pixels)
    _present_verified_binding(canvas, canvas.image_source, (saved, f"{asset}:0", digest))
    token = canvas.build_selection_context_token(subject)
    assert (token.source_ref, token.frame_ref, token.timeline_id) == (saved, f"{asset}:0", "timeline")

    args["expected_canvas_revision"] = commands.service.capture_turn_revision().digest
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW, preview.message
    owner = actions.panel.mw.deferred_cv_binding
    assert owner.remember(actions._capture(actions.snapshot()))  # and the person's own «Apply»
    assert element_binding(canvas.elements_cache[subject])
