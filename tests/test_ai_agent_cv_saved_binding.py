"""Saved binding restoration uses the owner, preserves trust and never executes."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QLabel

from ai_agent.adapters.cv_saved_binding import (CVSavedBindingActions, _digest, panel_configuration)
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.cv.deferred_binding import PROPERTY_KEY, binding_recipe_hash, element_binding
from screen_selector.cv.history.integration import capture_history_state, init_history
from screen_selector.cv.panel.constants import populate_algo_mode_box, populate_single_method_box
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec
from screen_selector.cv.programmable.contracts import default_params, publish_source
from screen_selector.selector.application.deferred_cv_binding import DeferredCVBindingController
from screen_selector.selector.application.element_commands import ElementCommandService
from tests.test_ai_agent_element_commands import commands as commands_fixture
from test_cv_automatic_compute import AutoPanel

commands = commands_fixture


class Workspace:
    def __init__(self):
        self.spec = PipelineSpec(steps=[new_step("canny")])
        self.graph = GraphSpec()
        self.runtime = "pipeline_linear"
        self.graph_host = SimpleNamespace(hydrate_graph_spec=self.hydrate_graph)

    def get_spec(self):
        return deepcopy(self.spec)

    def get_graph_spec(self):
        return deepcopy(self.graph)

    def hydrate_graph(self, specification, **_kwargs):
        self.graph = deepcopy(specification)

    def get_runtime_mode_key(self):
        return self.runtime

    def hydrate_spec(self, spec, **_kwargs):
        self.spec = deepcopy(spec)

    def select_runtime_mode(self, runtime):
        self.runtime = runtime


@pytest.fixture
def saved(commands, qtbot, monkeypatch):
    canvas = commands.canvas
    subject_id = next(iter(canvas.elements_cache))
    context = canvas.build_selection_context_token(subject_id)
    panel = AutoPanel(qtbot, monkeypatch)
    panel.current_selection_context_token = lambda: context
    panel.mode_box, panel.single_method_box = QComboBox(panel), QComboBox(panel)
    populate_algo_mode_box(panel, panel.mode_box, "no_processing")
    populate_single_method_box(panel, panel.single_method_box, "Edges",
                              method_entries=(("general", "Edges", "Edges"),))
    panel.pipeline_editor = Workspace()
    parameters = {"threshold": 7}
    panel.method_params_editor = SimpleNamespace(set_mode=lambda _: None,
        get_params=lambda: deepcopy(parameters), update_params=lambda values: (parameters.clear(), parameters.update(values)))
    panel.preview, panel.metrics_label = QLabel(panel), QLabel(panel)
    panel._format_metrics_label = lambda _mode: "history"
    panel.last_mask = panel.last_contours = panel.last_roi = panel.last_roi_rect = None
    panel.last_metrics = {}
    panel.mw = SimpleNamespace(canvas_controller=canvas,
        selection_manager=SimpleNamespace(get_element_by_id=canvas.elements_cache.get),
        selection_coordinator=SimpleNamespace(draft_activation_block_reason=lambda: ""))
    panel.roi_source_router = SimpleNamespace(refresh=lambda: SimpleNamespace(available=True,
        token=SimpleNamespace(canonical_source_sha256="sha256:" + "a" * 64,
                              canonical_source_ref="source.png", derived=False)))
    monkeypatch.setattr("screen_selector.selector.application.deferred_cv_binding.cv_app_mode_for_panel",
                        lambda *_args, **_kwargs: "general")
    monkeypatch.setattr("screen_selector.cv.utils.roi.get_selected_roi", lambda _: (None, None))
    params = publish_source(default_params("python_code"), "def process(inputs):\n    return inputs\n")
    params["trusted_code"] = True
    spec = PipelineSpec(steps=[new_step("python_code", params)])
    binding = {"format": "screph.cv-compute-binding.v2", "mode": "Pipeline", "ui_mode": "pipeline_linear",
        "cv_mode": "general", "params": {}, "pipeline": serialize_pipeline_spec(spec), "graph": {},
        "full_image": True}
    canvas.elements_cache[subject_id].properties[PROPERTY_KEY] = binding
    owner = DeferredCVBindingController(panel.mw, panel)
    panel.mw.deferred_cv_binding = owner
    init_history(panel)
    def snapshot():
        return {"revision": _digest(panel_configuration(panel))}
    actions = CVSavedBindingActions(panel, CVPreviewTransactions(), snapshot)
    args = {"subject_id": subject_id, "expected_canvas_revision": commands.service.capture_turn_revision().digest,
            "expected_cv_revision": snapshot()["revision"], "expected_binding_digest": binding_recipe_hash(binding)}
    return actions, panel, args, binding, canvas


def spec(kind):
    return next(row for row in cv_workflow_specs() if row.kind == kind)


def actions_revision(canvas):
    return ElementCommandService(canvas).capture_turn_revision().digest


def preview(actions, args):
    kind = "cv.restore_bound_workflow"
    return actions.dispatch(ActionRequest(kind, args), spec(kind), ActionStatus.PREVIEW)


def apply(actions, args, prepared):
    kind = "cv.restore_bound_workflow"
    return actions.dispatch(ActionRequest(kind, args, confirmed=True, preview_token=prepared.preview_token),
                            spec(kind), ActionStatus.APPLIED)


def test_inspect_saved_binding_is_independent_of_default_panel_and_omits_source(saved):
    actions, panel, args, binding, _ = saved
    kind = "cv.inspect_bound_workflow"
    result = actions.dispatch(ActionRequest(kind, {key: args[key] for key in ("subject_id", "expected_canvas_revision")}),
                              spec(kind), ActionStatus.PREVIEW)
    assert result.status is ActionStatus.APPLIED, result.message
    assert result.output_payload["binding_digest"] == binding_recipe_hash(binding)
    assert result.output_payload["code_blocks"][0]["trusted_code"] is True
    assert "source" not in result.output_payload["saved_recipe"]["pipeline"]["steps"][0]["params"]
    assert panel_configuration(panel)["mode"] != "Pipeline"
    assert not panel.submitted and panel._history_manager.size == 0


def test_restore_owner_preserves_exact_binding_code_and_undo_redo(saved):
    actions, panel, args, binding, canvas = saved
    before = panel_configuration(panel)
    prepared = preview(actions, args)
    assert prepared.status is ActionStatus.PREVIEW, prepared.message
    assert panel_configuration(panel) == before
    result = apply(actions, args, prepared)
    assert result.status is ActionStatus.APPLIED, result.message
    after = panel_configuration(panel)
    assert after["pipeline"] == binding["pipeline"]
    assert after["full_image"] is True
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == binding
    assert not panel.submitted and panel._history_manager.size == 2
    panel._history_manager.undo()
    assert panel_configuration(panel) == before
    panel._history_manager.redo()
    assert panel_configuration(panel) == after
    assert not panel.submitted


def test_mid_hydration_failure_restores_draft_and_preserves_redo(saved, monkeypatch):
    actions, panel, args, binding, canvas = saved
    manager = panel._history_manager
    manager.push(capture_history_state(panel))
    manager.push(capture_history_state(panel))
    manager.undo()
    history = list(manager.get_history()), manager.current_index
    before = panel_configuration(panel)
    args["expected_cv_revision"] = actions.snapshot()["revision"]
    prepared = preview(actions, args)
    hydrate = panel.pipeline_editor.hydrate_spec
    count = [0]
    def fail_once(specification, **kwargs):
        hydrate(specification, **kwargs)
        count[0] += 1
        if count[0] == 1:
            raise RuntimeError("injected after hydration")
    monkeypatch.setattr(panel.pipeline_editor, "hydrate_spec", fail_once)
    result = apply(actions, args, prepared)
    assert result.error_code == "agent.cv.saved_binding_restore_failed", result.message
    assert result.output_payload["draft_restored"] is True
    assert panel_configuration(panel) == before
    assert (manager.get_history(), manager.current_index) == history
    assert manager.can_redo()
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == binding
    assert not panel.submitted


@pytest.mark.parametrize("key", ["expected_binding_digest", "expected_cv_revision", "expected_canvas_revision"])
def test_restore_rejects_stale_authorities_before_mutation(saved, key):
    actions, panel, args, _, _ = saved
    before = panel_configuration(panel)
    args[key] = "0" * 64
    assert preview(actions, args).status is ActionStatus.BLOCKED
    assert panel_configuration(panel) == before and not panel.submitted


def test_restore_needs_the_recipe_and_not_the_image_it_was_set_up_on(saved):
    actions, panel, args, binding, canvas = saved
    canvas.elements_cache[args["subject_id"]].properties["geometry_source_revision"] = "a" * 64
    args["expected_canvas_revision"] = actions_revision(canvas)
    prepared = preview(actions, args)
    panel.roi_source_router.refresh = lambda: SimpleNamespace(available=True,
        token=SimpleNamespace(canonical_source_sha256="wrong", canonical_source_ref="source.png", derived=False))
    result = apply(actions, args, prepared)
    assert result.status is ActionStatus.APPLIED, result.message
    assert panel_configuration(panel)["pipeline"] == binding["pipeline"]
    # Calculating is another matter: it reads the pixels which are shown.
    availability = panel.mw.deferred_cv_binding.availability_for(args["subject_id"])
    assert not availability["available"] and "другой кадр" in availability["reason"]
    assert not panel.submitted


def test_restore_requires_active_subject_and_does_not_create_trust(saved):
    actions, panel, args, binding, _ = saved
    panel.current_selection_context_token = lambda: SimpleNamespace(element_id="other", stable_key="other", frame_ref="")
    result = preview(actions, args)
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.saved_binding_unavailable"
    assert "canvas.activate_object" in result.message
    assert binding["pipeline"]["steps"][0]["params"]["trusted_code"] is True


def test_restore_preserves_untrusted_code_without_authorizing_it(saved, commands):
    actions, panel, args, binding, _ = saved
    binding["pipeline"]["steps"][0]["params"]["trusted_code"] = False
    args["expected_binding_digest"] = binding_recipe_hash(binding)
    args["expected_canvas_revision"] = commands.service.capture_turn_revision().digest
    result = apply(actions, args, preview(actions, args))
    assert result.status is ActionStatus.APPLIED, result.message
    assert panel_configuration(panel)["pipeline"]["steps"][0]["params"]["trusted_code"] is False
    assert result.output_payload["code_blocks"][0]["trusted_code"] is False
    assert not panel.submitted


def test_binding_change_during_restore_is_rejected_and_rolled_back(saved, monkeypatch):
    actions, panel, args, _binding, canvas = saved
    before = panel_configuration(panel)
    prepared = preview(actions, args)
    restore = panel.mw.deferred_cv_binding.restore
    def swap_binding(subject):
        restored = restore(subject)
        canvas.elements_cache[subject].properties[PROPERTY_KEY]["full_image"] = False
        return restored
    monkeypatch.setattr(panel.mw.deferred_cv_binding, "restore", swap_binding)
    result = apply(actions, args, prepared)
    assert result.error_code == "agent.cv.saved_binding_restore_failed"
    assert panel_configuration(panel) == before
    assert panel._history_manager.size == 0 and not panel.submitted


def test_saved_restore_is_registered_in_existing_task_and_preview_scope():
    from ai_agent.adapters.cv_transactions import CV_PREVIEW_TRANSACTION_ACTIONS
    from ai_agent.action_registry import build_default_action_registry
    assert "cv.restore_bound_workflow" in CV_PREVIEW_TRANSACTION_ACTIONS
    assert build_default_action_registry().get("cv.restore_bound_workflow").input_schema
    assert "cv.set_bound_template_threshold" in CV_PREVIEW_TRANSACTION_ACTIONS
    assert build_default_action_registry().get("cv.set_bound_template_threshold").input_schema


def test_detached_draft_capture_uses_current_editor_and_never_switches_parameters(saved):
    actions, panel, _args, binding, _ = saved
    from json import dumps
    panel._last_applied_pipeline_json = dumps(binding["pipeline"])
    calls = []
    panel.method_params_editor.set_mode = calls.append
    before = panel_configuration(panel)
    state = capture_history_state(panel, exact_draft=True)
    assert state.pipeline_spec == before["pipeline"]
    assert not calls
    assert panel_configuration(panel) == before
    assert panel._history_manager.size == 0


def test_tool_session_requires_current_turn_canvas_cv_and_saved_binding_reads(saved, qtbot):
    from ai_agent import AIAgentRuntime, AgentContextSnapshot
    from ai_agent.chat.contracts import AgentChatRequest
    from tests.settings_test_double import MutableSettingsTestDouble
    class Settings(MutableSettingsTestDouble):
        values = {"ai_agent.enabled": True}
        def get_setting(self, key, default=None, expected_type=None):
            value = self.values.get(key, default)
            return expected_type(value) if expected_type is not None and value is not None else value
    actions, panel, args, _, canvas = saved
    runtime = AIAgentRuntime(settings_manager=Settings())
    runtime.attach("cv", panel)
    runtime.attach("selector_canvas", canvas)
    adapter = runtime.action_router.adapters["cv"]
    adapter.workflow._snapshot = actions.snapshot
    adapter.workflow.assignment.saved_bindings.snapshot = actions.snapshot
    session = runtime.create_tool_session(AgentChatRequest("bound-turn", "bound-session", "Restore the saved recipe."),
        AgentContextSnapshot(source="cv", competence="cv"))
    assert session.invoke("cv.restore_bound_workflow", args).payload["error_code"] == "agent.canvas.object_read_required"
    session.invoke("agent.use_competence", {"competence": "canvas"})
    inspected = session.invoke("canvas.inspect_objects", {})
    assert inspected.payload["status"] == "applied", inspected.payload
    session.invoke("agent.use_competence", {"competence": "cv"})
    assert session.invoke("cv.restore_bound_workflow", args).payload["error_code"] == "agent.cv.workflow_read_required"
    session.invoke("cv.inspect_workflow", {})
    assert session.invoke("cv.restore_bound_workflow", args).payload["error_code"] == "agent.cv.binding_read_required"
    result = session.invoke("cv.inspect_bound_workflow", {key: args[key] for key in ("subject_id", "expected_canvas_revision")})
    assert result.payload["status"] == "applied"
    prepared = session.invoke("cv.restore_bound_workflow", args)
    assert prepared.payload["status"] == "preview", prepared.payload
    assert len(prepared.proposed_actions) == 1
    assert not panel.submitted


def test_threshold_edit_changes_nothing_but_the_threshold(saved, commands):
    actions, panel, args, binding, canvas = saved
    from screen_selector.cv.reference_assets import PREFIX
    name = "cv.set_bound_template_threshold"
    binding.update(mode="Template-Match", ui_mode="single_method", pipeline={},
                   params={"threshold": .95, "template_path": PREFIX + "f" * 64, "method": "ccorr_normed"})
    original = deepcopy(binding)
    args.update(threshold=.94, expected_binding_digest=binding_recipe_hash(binding),
                expected_canvas_revision=commands.service.capture_turn_revision().digest)
    before = panel_configuration(panel)
    proposal = actions.dispatch(ActionRequest(name, args), spec(name), ActionStatus.PREVIEW)
    assert proposal.status is ActionStatus.PREVIEW, proposal.message
    assert proposal.preview_payload["previous_threshold"] == .95
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == original
    result = actions.dispatch(ActionRequest(name, args, confirmed=True, preview_token=proposal.preview_token),
                              spec(name), ActionStatus.APPLIED)
    assert result.status is ActionStatus.APPLIED, result.message
    expected = deepcopy(original)
    expected["params"]["threshold"] = .94
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == expected
    assert panel_configuration(panel) == before and not panel.submitted
    assert preview(actions, args).status is ActionStatus.BLOCKED


def test_threshold_edit_rejects_another_method(saved):
    actions, _, args, binding, canvas = saved
    kind = "cv.set_bound_template_threshold"
    result = actions.dispatch(ActionRequest(kind, {**args, "threshold": .94}), spec(kind), ActionStatus.PREVIEW)
    assert result.status is ActionStatus.BLOCKED
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == binding


@pytest.mark.parametrize("value", [-0.01, 1.01, True, None, "0.91", float("nan")])
def test_threshold_edit_rejects_bad_scores(saved, value):
    actions, panel, args, binding, canvas = saved
    from screen_selector.cv.reference_assets import PREFIX
    binding.update(mode="Template-Match", ui_mode="single_method", pipeline={},
                   params={"threshold": .78, "template_path": PREFIX + "f" * 64})
    with pytest.raises(ValueError):
        panel.mw.deferred_cv_binding.preview_template_threshold(args["subject_id"], binding, value)
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == binding


def test_threshold_edit_has_no_effect_after_the_saved_reference_changes(saved, commands):
    from screen_selector.cv.reference_assets import PREFIX
    actions, _, args, binding, canvas = saved
    kind = "cv.set_bound_template_threshold"
    binding.update(mode="Template-Match", ui_mode="single_method", pipeline={},
                   params={"threshold": .81, "template_path": PREFIX + "a" * 64})
    args.update(threshold=.85, expected_binding_digest=binding_recipe_hash(binding),
                expected_canvas_revision=commands.service.capture_turn_revision().digest)
    offered = actions.dispatch(ActionRequest(kind, args), spec(kind), ActionStatus.PREVIEW)
    assert offered.status is ActionStatus.PREVIEW
    binding["params"]["template_path"] = PREFIX + "b" * 64
    blocked = actions.dispatch(ActionRequest(kind, args, confirmed=True, preview_token=offered.preview_token),
                               spec(kind), ActionStatus.APPLIED)
    assert blocked.status is ActionStatus.BLOCKED
    assert element_binding(canvas.elements_cache[args["subject_id"]]) == binding
    assert not actions.previews._preview_transactions
