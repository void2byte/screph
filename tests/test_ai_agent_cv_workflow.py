"""Agent CV runs must use the panel's accepted publication, not worker completion."""

from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.history import AgentHistoryStore
from ai_agent.runtime import AIAgentRuntime
from screen_selector.cv.panel.roles import CVPanelRole
from tests.settings_test_double import MutableSettingsTestDouble


class _Signal:
    def __init__(self):
        self.handlers = []

    def connect(self, handler):
        self.handlers.append(handler)

    def disconnect(self, handler):
        self.handlers.remove(handler)

    def emit(self, *args):
        for handler in tuple(self.handlers):
            handler(*args)


class _Combo:
    def __init__(self, values):
        self.values = values
        self.index = 0

    def currentData(self, *_args):
        return self.values[self.index]

    def count(self):
        return len(self.values)

    def itemData(self, index, *_args):
        return self.values[index]

    def blockSignals(self, _blocked):
        return False

    def setCurrentIndex(self, index):
        self.index = index


def _panel():
    source_token = {"source_revision": 1, "material_revision": 1}
    input_snapshot = SimpleNamespace(
        image=np.zeros((10, 20, 3), dtype=np.uint8), rect=(0, 0, 20, 10),
        canonical_source_ref="source-A", source_revision=1, material_revision=1,
        roi_input_token_payload=lambda: dict(source_token),
    )
    jobs = SimpleNamespace(completed=_Signal(), active_request=None, is_running=False,
                           submit=lambda *_: True, cancel=lambda *_: True)
    panel = SimpleNamespace(
        execution_context=SimpleNamespace(role=CVPanelRole.MAIN_ROI),
        current_selection_context_token=lambda: SimpleNamespace(stable_key="context-A"),
        context_ports=SimpleNamespace(
            input=SimpleNamespace(capture_selected_roi=lambda _: input_snapshot), jobs=jobs),
        mode_box=_Combo(["single_method", "pipeline_linear", "pipeline_graph"]),
        single_method_box=_Combo(["text_ocr", "Edges"]),
        method_params_editor=SimpleNamespace(get_params=lambda: {"lang": "eng"},
                                             set_mode=lambda _: None),
        roi_source_router=SimpleNamespace(descriptor=SimpleNamespace(
            available=True, token=SimpleNamespace(to_dict=lambda: dict(source_token)))),
        _last_execution_recipe_hash="",
        _last_result_frame=None,
    )

    def apply(*, force_save, show_warning_dialogs, explicit_run, initiator):
        assert force_save is False and show_warning_dialogs is False and explicit_run is True
        assert initiator == "agent"
        jobs.active_request = SimpleNamespace(
            run_id=uuid4().hex,
            mode="text_ocr", ui_mode="single_method", roi_rect=(0, 0, 20, 10),
            roi_input_token=lambda: dict(source_token), execution_recipe_hash="recipe-A",
            execution_recipe=lambda: SimpleNamespace(lineage=SimpleNamespace(source_revision=1)),
        )
        jobs.is_running = True

    panel.apply = apply
    return panel, jobs, source_token


def _spec(kind):
    return next(spec for spec in cv_workflow_specs() if spec.kind == kind)


def _start(adapter):
    inspected = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    assert inspected.status is ActionStatus.APPLIED
    args = {"expected_revision": inspected.output_payload["revision"]}
    preview = adapter.preview(ActionRequest("cv.run_current", args), _spec("cv.run_current"))
    assert preview.status is ActionStatus.PREVIEW
    started = adapter.apply(ActionRequest("cv.run_current", args, confirmed=True,
                                          preview_token=preview.preview_token), _spec("cv.run_current"))
    assert started.status is ActionStatus.APPLIED
    return started.output_payload["job_id"]


def test_cv_run_requires_owner_publication_and_bounds_evidence():
    panel, jobs, _source = _panel()
    adapter = CVAgentAdapter(panel)
    job_id = _start(adapter)
    assert adapter.apply(ActionRequest("cv.run_status", {"job_id": job_id}),
                         _spec("cv.run_status")).output_payload["state"] == "running"
    unavailable = adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}),
                                _spec("cv.read_run_result"))
    assert unavailable.error_code == "agent.cv.result_not_published"

    frame = SimpleNamespace(
        normalized_status=lambda: "ok", issue_data=lambda: [], text="x" * 700,
        detections=[{"score": 0.9, "path": "private.png"}] * 30,
        elements=[], contours=[], metrics={"count": 30},
    )
    panel._last_result_frame = object()
    panel._last_execution_recipe_hash = "recipe-A"
    jobs.completed.emit(jobs.active_request,
                        SimpleNamespace(request=SimpleNamespace(job_id="runtime-id"),
                                        value=SimpleNamespace(frame=frame)),
                        SimpleNamespace(accepted=True, reason="published"))
    status = adapter.apply(ActionRequest("cv.run_status", {"job_id": job_id}), _spec("cv.run_status"))
    assert status.output_payload["state"] == "completed"
    result = adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}),
                           _spec("cv.read_run_result"))
    assert result.status is ActionStatus.APPLIED
    assert len(result.output_payload["text"]) == 500
    assert len(result.output_payload["detections"]) == 16
    assert "path" not in result.output_payload["detections"][0]
    assert result.output_payload["recipe_hash"] == "recipe-A"


def test_cv_run_rejects_stale_preview_and_unpublished_worker_result():
    panel, jobs, source = _panel()
    adapter = CVAgentAdapter(panel)
    inspected = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    old_revision = inspected.output_payload["revision"]
    source["source_revision"] = 2
    stale = adapter.preview(ActionRequest("cv.run_current", {"expected_revision": old_revision}),
                            _spec("cv.run_current"))
    assert stale.error_code == "agent.cv.workflow_stale"
    source["source_revision"] = 1
    job_id = _start(adapter)
    jobs.completed.emit(jobs.active_request,
                        SimpleNamespace(request=SimpleNamespace(job_id="runtime-id"),
                                        value=SimpleNamespace(frame=SimpleNamespace(normalized_status=lambda: "ok"))),
                        SimpleNamespace(accepted=False, reason="source_changed"))
    status = adapter.apply(ActionRequest("cv.run_status", {"job_id": job_id}), _spec("cv.run_status"))
    assert status.output_payload["state"] == "failed"
    assert status.output_payload["publication_reason"] == "source_changed"


def test_cv_task_stop_cancels_only_its_active_owner_job():
    panel, jobs, _source = _panel()
    cancelled = []
    jobs.cancel = lambda reason: cancelled.append(reason) or True
    adapter = CVAgentAdapter(panel)
    job_id = _start(adapter)
    assert len(jobs.completed.handlers) == 1
    other_request = object()
    jobs.active_request = other_request
    assert not adapter.cancel_owned_run(job_id)
    assert not cancelled and len(jobs.completed.handlers) == 1
    jobs.active_request = adapter.workflow._runs[job_id].request
    assert adapter.cancel_owned_run(job_id)
    assert len(cancelled) == 1 and not jobs.completed.handlers
    assert adapter.workflow._runs[job_id].state == "cancelled"
    assert not adapter.cancel_owned_run(job_id)


def test_agent_reads_any_recent_run_of_this_project_by_its_number():
    from screen_selector.cv.async_ops.run_journal import CVRunJournal
    from tests.test_cv_apply_jobs import _request
    from tests.test_cv_run_journal import _window

    panel, jobs, source = _panel()
    adapter = CVAgentAdapter(panel)

    def inspect(**arguments):
        spec = _spec("cv.inspect_runs")
        Draft202012Validator(spec.input_schema).validate(arguments)
        return adapter.apply(ActionRequest("cv.inspect_runs", arguments), spec)

    assert not _spec("cv.inspect_runs").permission_required
    assert inspect().error_code == "agent.cv.run_history_unavailable"
    jobs.runs, panel.mw = CVRunJournal(), _window()
    owner = SimpleNamespace(mw=panel.mw, current_selection_context_token=lambda: SimpleNamespace(element_id="7"))
    failed, running = _request(), _request()
    jobs.runs.begin(owner, failed)
    jobs.runs.fail(failed, "launch_failed", "no thread")
    jobs.runs.begin(owner, running)
    # Reading history does not need the source of the run to be still selected.
    source["source_revision"] = 5

    rows = inspect(element_id="7").output_payload["runs"]
    assert [(row["run_id"], row["outcome"]) for row in rows] == [
        (running.run_id, "running"), (failed.run_id, "error")]
    assert "recipe" not in rows[0] and len(inspect(limit=1).output_payload["runs"]) == 1
    run = inspect(run_id=failed.run_id).output_payload["run"]
    assert run["error"] == {"kind": "launch_failed", "message": "no thread"}
    assert run["recipe"]["recipe_hash"] == failed.execution_recipe_hash
    assert inspect(run_id="0" * 32).error_code == "agent.cv.run_unknown"

    panel.mw.canvas_controller._project_generation += 1
    assert inspect().output_payload["runs"] == []
    assert inspect(run_id=failed.run_id).error_code == "agent.cv.run_unknown"


def test_agent_job_number_is_the_number_of_the_owner_run():
    panel, jobs, _source = _panel()
    assert _start(CVAgentAdapter(panel)) == jobs.active_request.run_id


def test_cv_model_schemas_only_admit_supported_bounded_structural_edits():
    schemas = cv_workflow_input_schemas()
    assert set(("cv.create_pipeline_draft", "cv.patch_pipeline_spec",
                "cv.create_graph_draft", "cv.patch_graph_spec")) <= set(schemas)
    for schema in schemas.values():
        Draft202012Validator.check_schema(schema)
    pipeline = Draft202012Validator(schemas["cv.create_pipeline_draft"])
    assert pipeline.is_valid({"steps": ["text_ocr", "contours_detect"]})
    assert not pipeline.is_valid({"steps": [{"type": "text_ocr", "code": "print(1)"}]})
    patch = Draft202012Validator(schemas["cv.patch_pipeline_spec"])
    assert patch.is_valid({"operations": [{"op": "replace_all", "steps": ["text_ocr"]}]})
    assert not patch.is_valid({"operations": [{"op": "delete_project"}]})


def test_cv_method_selection_uses_panel_mode_owner_and_reverts(monkeypatch):
    from screen_selector.cv.panel import mode as panel_mode

    monkeypatch.setattr(panel_mode, "update_visible_groups_for_mode", lambda _: None)
    panel, _jobs, _source = _panel()
    adapter = CVAgentAdapter(panel)
    monkeypatch.setattr(adapter.workflow, "_method_catalog", lambda: {
        "methods": [{"method_key": "text_ocr"}, {"method_key": "Edges"}],
        "pipeline_modes": ["pipeline_linear", "pipeline_graph"],
    })
    inspected = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    args = {"method_key": "Edges", "expected_revision": inspected.output_payload["revision"]}
    preview = adapter.preview(ActionRequest("cv.select_method", args), _spec("cv.select_method"))
    assert preview.status is ActionStatus.PREVIEW
    assert panel.single_method_box.currentData() == "text_ocr"
    applied = adapter.apply(ActionRequest("cv.select_method", args, confirmed=True,
                                          preview_token=preview.preview_token), _spec("cv.select_method"))
    assert applied.status is ActionStatus.APPLIED
    assert panel.single_method_box.currentData() == "Edges"
    reverted = adapter.revert(applied.output_payload["revert_token"])
    assert reverted.status is ActionStatus.APPLIED
    assert panel.single_method_box.currentData() == "text_ocr"


def test_cv_method_selection_reports_parameters_kept_from_previous_use(monkeypatch):
    from screen_selector.cv.panel import mode as panel_mode

    monkeypatch.setattr(panel_mode, "update_visible_groups_for_mode", lambda _: None)
    panel, _jobs, _source = _panel()
    panel.method_params_editor.params_differing_from_defaults = lambda: {
        "center_x": (40.0, -1), "template_path": ("C:/private/reference.png", "")}
    adapter = CVAgentAdapter(panel)
    monkeypatch.setattr(adapter.workflow, "_method_catalog", lambda: {
        "methods": [{"method_key": "text_ocr"}, {"method_key": "Edges"}], "pipeline_modes": []})
    inspected = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow"))
    args = {"method_key": "Edges", "expected_revision": inspected.output_payload["revision"]}
    preview = adapter.preview(ActionRequest("cv.select_method", args), _spec("cv.select_method"))
    applied = adapter.apply(ActionRequest("cv.select_method", args, confirmed=True,
                                          preview_token=preview.preview_token), _spec("cv.select_method"))

    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["params_kept_from_previous_use"] == [
        {"name": "center_x", "value": 40.0, "default": -1}, {"name": "template_path"}]
    assert "center_x, template_path" in applied.message
    assert "C:/private" not in str(applied.output_payload) + applied.message


def test_method_editor_lists_parameters_that_are_not_at_their_defaults():
    from screen_selector.cv.methods.core.params_editor import MethodParamsEditor

    editor = SimpleNamespace(_defaults={"center_x": -1, "ring": 0.8}, _params={"center_x": 40.0, "ring": 0.8, "extra": 1})
    assert MethodParamsEditor.params_differing_from_defaults(editor) == {"center_x": (40.0, -1)}


def test_cv_tool_projection_omits_artifact_paths_and_runtime_text():
    panel, _jobs, _source = _panel()
    adapter = CVAgentAdapter(panel)
    artifacts = adapter.tool_output("cv.explain_result_artifacts", {
        "outputs": {"has_mask": True}, "metrics_keys": ["count"],
        "runtime_artifacts": [{"preview": "C:/private/source.png"}],
        "metrics_preview": {"path": "C:/private/source.png"},
    })
    assert "C:/private" not in str(artifacts)
    trace = adapter.tool_output("cv.summarize_runtime_trace", {
        "runtime_trace_summary": {"trace_len": 2, "runtime_text": "C:/private/source.png",
                                  "metrics": {"path": "C:/private/source.png"}},
    })
    assert trace["runtime_trace_summary"]["trace_len"] == 2
    assert "C:/private" not in str(trace)


class _Settings(MutableSettingsTestDouble):
    def __init__(self, enabled=True):
        self.values = {"ai_agent.enabled": enabled}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None and value is not None else value


def _recipe_panel(ui_mode, operation, enabled=True):
    """The panel with one operation: alone, as a step, as a node or inside a nested graph."""
    from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec, GraphSpec
    from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec

    panel, jobs, _source = _panel()
    pipeline = PipelineSpec(steps=[StepSpec(id="ask", type=operation, enabled=enabled)])
    node, mode = GraphNodeSpec("ask", operation, "Ask", enabled=enabled), ui_mode
    if ui_mode == "nested":
        body = {"nodes": [{"id": "ask", "node_type": operation, "enabled": enabled}]}
        node, mode = GraphNodeSpec("group", "graph_subgraph", "Group",
                                   params={"definition": {"graph": body}}), "pipeline_graph"
    graph = GraphSpec(nodes=[node])
    panel.mode_box = _Combo([mode])
    panel.single_method_box = _Combo([operation])
    panel.pipeline_editor = SimpleNamespace(get_runtime_mode_key=lambda: mode, get_spec=lambda: pipeline,
                                            get_graph_spec=lambda: graph)
    return panel, jobs


@pytest.mark.parametrize("ui_mode,operation", [
    ("single_method", "AIRequest"), ("single_method", "custom-method:ai_request:" + "a" * 24),
    ("pipeline_linear", "ai_request"), ("pipeline_graph", "ai_request"), ("nested", "ai_request"),
])
def test_a_run_with_an_ai_request_needs_the_switch_of_screphs_agent(tmp_path, ui_mode, operation):
    """A connected agent brings its own model, but this step calls the one which Screph calls itself."""
    settings = _Settings(enabled=False)
    runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", mirror_project_history=False))
    panel, jobs = _recipe_panel(ui_mode, operation)
    panel.mw = SimpleNamespace(settings_manager=settings)
    runtime.attach("cv", panel)
    connected = AgentContextSnapshot(source="cv", competence="cv", connected_agent=True)

    def run(step, **confirmation):
        state = runtime.apply_action(ActionRequest("cv.inspect_workflow", context=connected)).output_payload
        assert state["calls_screph_model"] is True
        return step(ActionRequest("cv.run_current", {"expected_revision": state["revision"]},
                                  context=connected, **confirmation))

    refused = run(runtime.preview_action)
    assert (refused.status, refused.error_code) == (ActionStatus.BLOCKED, "agent.disabled")
    assert "«Агенты»" in refused.message and "Screph's own agent" in refused.output_payload["message"]
    settings.set_setting("ai_agent.enabled", True)
    prepared = run(runtime.preview_action)
    assert prepared.status is ActionStatus.PREVIEW, prepared
    settings.set_setting("ai_agent.enabled", False)  # The person switches it off before the confirmation.
    late = run(runtime.apply_action, confirmed=True, preview_token=prepared.preview_token)
    assert late.error_code == "agent.disabled" and jobs.active_request is None


@pytest.mark.parametrize("ui_mode,operation,enabled", [
    ("single_method", "text_ocr", True), ("single_method", "PythonCode", True),
    ("pipeline_linear", "ai_request", False), ("pipeline_graph", "ai_request", False), ("nested", "ai_request", False),
])
def test_a_run_without_an_ai_request_does_not_need_the_switch(ui_mode, operation, enabled):
    panel, _jobs = _recipe_panel(ui_mode, operation, enabled)
    panel.mw = SimpleNamespace(settings_manager=_Settings(enabled=False))
    adapter = CVAgentAdapter(panel)
    state = adapter.apply(ActionRequest("cv.inspect_workflow"), _spec("cv.inspect_workflow")).output_payload
    assert state["calls_screph_model"] is False
    prepared = adapter.preview(ActionRequest("cv.run_current", {"expected_revision": state["revision"]}),
                               _spec("cv.run_current"))
    assert prepared.status is ActionStatus.PREVIEW, prepared


def test_cv_workflow_tools_are_model_callable_in_cv_session(qtbot):
    settings = _Settings()
    runtime = AIAgentRuntime(settings_manager=settings)
    panel, _jobs, _source = _panel()
    runtime.attach("cv", panel)
    session = runtime.create_tool_session(
        AgentChatRequest("cv-tool-turn", "cv-tool-session", "Inspect the current CV workflow."),
        AgentContextSnapshot(source="cv", competence="cv"),
    )
    assert session is not None
    catalog = {item["name"]: item for item in session.catalog}
    for kind in ("cv.inspect_workflow", "cv.select_method", "cv.run_current",
                 "cv.create_pipeline_draft", "cv.patch_pipeline_spec",
                 "cv.create_graph_draft", "cv.patch_graph_spec"):
        assert kind in catalog
        Draft202012Validator.check_schema(catalog[kind]["input_schema"])

    inspected = session.invoke("cv.inspect_workflow", {})
    assert inspected.payload["status"] == "applied"
    revision = inspected.payload["output"]["revision"]
    run = session.invoke("cv.run_current", {"expected_revision": revision})
    assert run.payload["status"] == "preview"
    assert len(run.proposed_actions) == 1
    assert run.proposed_actions[0]["kind"] == "cv.run_current"


def test_finished_run_receipt_keeps_no_pixels_and_no_listener():
    """A receipt outlives its run; the request image and the frame do not."""
    import gc
    import weakref

    class _Request(SimpleNamespace):
        def record(self):
            return SimpleNamespace(execution_recipe_hash=self.execution_recipe_hash,
                                   roi_rect=self.roi_rect, execution_recipe=self.execution_recipe)

    panel, jobs, source_token = _panel()
    plain_apply = panel.apply

    def apply(**kwargs):
        plain_apply(**kwargs)
        jobs.active_request = _Request(**vars(jobs.active_request),
                                       image=np.zeros((10, 20, 3), dtype=np.uint8))

    panel.apply = apply
    adapter = CVAgentAdapter(panel)
    job_id = _start(adapter)
    run = adapter.workflow._runs[job_id]
    live_request = weakref.ref(jobs.active_request)
    assert run.request is live_request()

    class _Frame(SimpleNamespace):
        pass

    frame = _Frame(normalized_status=lambda: "ok", issue_data=lambda: [], text="",
                   detections=[], elements=[], contours=[], metrics={})
    panel._last_result_frame = frame
    panel._last_execution_recipe_hash = "recipe-A"
    jobs.completed.emit(jobs.active_request,
                        SimpleNamespace(request=SimpleNamespace(job_id="runtime-id"),
                                        value=SimpleNamespace(frame=frame)),
                        SimpleNamespace(accepted=True, reason="published"))
    assert run.state == "completed" and run.frame_owner is frame
    assert not jobs.completed.handlers and run.completion_listener is None
    assert not hasattr(run.request, "image") and run.request.execution_recipe_hash == "recipe-A"
    assert adapter.apply(ActionRequest("cv.read_run_result", {"job_id": job_id}),
                         _spec("cv.read_run_result")).status is ActionStatus.APPLIED

    jobs.active_request = None
    gc.collect()
    assert live_request() is None

    # The panel replaces its result frame: the receipt must not keep the old one.
    frame_ref = weakref.ref(frame)
    panel._last_result_frame = None
    del frame
    gc.collect()
    assert frame_ref() is None and run.frame_owner is None
