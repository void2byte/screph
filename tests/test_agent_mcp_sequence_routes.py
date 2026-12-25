"""Local Sequence tool routes with real editors, compilation, stores and OpenCV.

Synthetic pixels qualify owner state and publication, never native-model
authoring, ML accuracy, Desktop interaction or hardware execution.
"""
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.history import AgentHistoryStore
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.execution_context import CVExecutionContextToken, CVPanelExecutionContext
from screen_selector.cv.panel.presentation_pipeline_editor import PresentationPipelineEditor
from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository
from screen_selector.cv.pipeline.compiler import compile_pipeline_spec
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, pipeline_spec_semantic_digest
from tests.test_ai_agent_cv_sequence import _ImageSettings
from tests.test_ai_agent_cv_sequence_experiments import _experiment_owners
from tests.test_ai_agent_cv_workflow import _Combo


@pytest.fixture
def sequence(qtbot, tmp_path):
    _adapter, workspace, video, source, project = _experiment_owners(qtbot, tmp_path)
    panel = _adapter.cv
    runtime = AIAgentRuntime(settings_manager=_ImageSettings(), history_store=AgentHistoryStore(
        history_path=tmp_path / "agent-history.jsonl", mirror_project_history=False))
    runtime.attach("cv", panel)
    request = AgentChatRequest("sequence-route-turn", "sequence-route-task", "Inspect and review local sequence changes.")
    session = runtime.create_tool_session(request, AgentContextSnapshot(source="cv", competence="cv"))
    owned = SimpleNamespace(runtime=runtime, session=session, panel=panel, workspace=workspace,
                            video=video, source=source, project=project)
    try:
        yield owned
    finally:
        session.cancel()
        video.shutdown()


def read(owned, kind, **arguments):
    result = owned.session.invoke(kind, arguments)
    assert result.payload["status"] == "applied", result.payload
    assert not result.proposed_actions
    return result.payload["output"]


def propose(owned, kind, **arguments):
    current = read(owned, "cv.sequence.inspect")
    arguments.setdefault("expected_revision", current["revision"])
    result = owned.session.invoke(kind, arguments)
    assert result.payload["status"] == "preview", result.payload
    proposal, = result.proposed_actions
    return ActionRequest(kind, proposal["input_payload"], context=owned.session.context,
        confirmed=True, request_id=proposal["action_id"], preview_token=proposal["preview_token"])


def apply(owned, kind, **arguments):
    action = propose(owned, kind, **arguments)
    result = owned.runtime.apply_action(action)
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def editable_linear_owner(owned, qtbot, tmp_path):
    panel = owned.panel
    # A genuine editable widget and named repository are bound to the existing
    # Sequence owner. The input seam returns a typed snapshot of its local pixels.
    panel.pipeline_editor = PresentationPipelineEditor(panel, owned.video)
    qtbot.addWidget(panel.pipeline_editor)
    panel.pipeline_editor.import_spec(PipelineSpec(steps=[new_step("canny")]))
    panel.pipeline_artifact_repository = NamedPipelineRepository(tmp_path / "named")
    port = DefaultCVPanelRecipePort()
    token = CVExecutionContextToken("sequence-route-cv", owned.source.revision, 4, 0)
    panel.execution_context = CVPanelExecutionContext.main_roi(owner_id=token.owner_id, context_token=token)
    panel.mode_box = _Combo(["pipeline_linear"])
    panel.single_method_box = _Combo(["Edges"])
    panel.method_params_editor = SimpleNamespace(get_params=lambda: {})
    def capture(_panel):
        pixels = owned.source.frames[owned.source.current]
        height, width = pixels.shape[:2]
        return CVPanelInputSnapshot(image=pixels, rect=(0, 0, width, height),
            canonical_source_ref="fixture-asset", source_revision=owned.source.revision,
            context_revision=4, material_revision=1)
    panel.context_ports = SimpleNamespace(recipe=port, input=SimpleNamespace(
        capture_selected_roi=capture, capture_full_image=capture))
    return port, panel.pipeline_artifact_repository


def test_sequence_publish_recipe_confirms_real_compiled_artifact_and_rejects_replay(sequence, qtbot, tmp_path):
    port, repository = editable_linear_owner(sequence, qtbot, tmp_path)
    workflow = read(sequence, "cv.inspect_workflow")
    action = propose(sequence, "cv.sequence.publish_recipe", recipe_kind="linear_pipeline",
        name="Qualified edges", expected_workflow_revision=workflow["revision"])
    assert not repository.manifest_path.exists() and port.list_compiled_artifacts(panel=sequence.panel) == ()
    denied = sequence.runtime.apply_action(replace(action, confirmed=False))
    assert denied.status is ActionStatus.BLOCKED and denied.requires_confirmation
    assert not repository.manifest_path.exists()
    published = sequence.runtime.apply_action(action)
    assert published.status is ActionStatus.APPLIED, published
    artifact = published.output_payload["artifact"]
    captured = port.capture_compiled_artifact(panel=sequence.panel, artifact_ref=artifact["artifact_ref"])
    assert captured.to_dict() == artifact
    assert captured.artifact_digest == sha256(captured.spec_json.encode("utf-8")).hexdigest()
    stored = repository.load("Qualified edges")
    assert captured.semantic_digest == pipeline_spec_semantic_digest(stored)
    assert captured.compiled_plan_digest == compile_pipeline_spec(stored).plan_digest
    assert len(port.list_compiled_artifacts(panel=sequence.panel)) == 1
    before = repository.manifest_path.read_bytes()
    repeated = sequence.runtime.apply_action(action)
    assert repeated.status is ActionStatus.BLOCKED
    assert repository.manifest_path.read_bytes() == before
    assert repository.list_names() == ("Qualified edges",)
    assert not sequence.video.controller.is_running


def test_sequence_publish_recipe_rejects_edit_after_preview_without_publication(sequence, qtbot, tmp_path):
    port, repository = editable_linear_owner(sequence, qtbot, tmp_path)
    workflow = read(sequence, "cv.inspect_workflow")
    action = propose(sequence, "cv.sequence.publish_recipe", recipe_kind="linear_pipeline",
        name="Stale edges", expected_workflow_revision=workflow["revision"])
    edited = sequence.panel.pipeline_editor.get_spec()
    edited.steps[0].params["threshold1"] = 73
    sequence.panel.pipeline_editor.import_spec(edited)
    rejected = sequence.runtime.apply_action(action)
    assert rejected.status is ActionStatus.BLOCKED, rejected
    assert rejected.error_code == "agent.sequence.authored_recipe_stale"
    assert not repository.manifest_path.exists() and port.list_compiled_artifacts(panel=sequence.panel) == ()
    assert not sequence.video.controller.is_running


def test_sequence_routes_read_actual_methods_comparison_library_and_confirm_clear(sequence, qtbot, tmp_path):
    catalog = read(sequence, "cv.sequence.list_methods")
    actual = sequence.video.controller.provider_registry.descriptors()
    assert {row["provider_id"] for row in catalog["methods"]} == {row.provider_id for row in actual[:32]}
    assert any(row["method_id"] == "estimate_optical_flow" and row["available"] for row in catalog["methods"])
    runs = []
    for _ in range(2):
        launched = apply(sequence, "cv.sequence.run")
        qtbot.waitUntil(lambda: not sequence.video.controller.is_running, timeout=15000)
        status = read(sequence, "cv.sequence.run_status", job_id=launched["job_id"])
        assert status["state"] == "completed", status
        runs.append(launched["runtime_run_id"])
    apply(sequence, "cv.sequence.select_run", runtime_run_id=runs[0])
    apply(sequence, "cv.sequence.pin_baseline")
    apply(sequence, "cv.sequence.select_run", runtime_run_id=runs[1])
    compared = read(sequence, "cv.sequence.read_comparison")
    assert compared["save_ready"] and compared["classification"] == "exploratory"
    assert compared["baseline"]["run_id"] == runs[0]
    assert compared["selected_input"]["reference"]["timeline_frame_index"] == 1
    assert compared["selected_input"]["target"]["timeline_frame_index"] == 2
    saved = apply(sequence, "cv.sequence.save_experiment")
    assert saved["artifact_written"] and saved["qualification_status"] == "not_evaluated"
    library = read(sequence, "cv.sequence.read_experiments", limit=1)
    experiment, = library["experiments"]
    assert experiment["baseline_run_id"] == runs[0] and experiment["candidate_run_id"] == runs[1]
    assert experiment["classification"] == "exploratory"
    assert tuple(tmp_path.glob("project_artifacts/**/*.json"))
    action = propose(sequence, "cv.sequence.clear_baseline")
    assert sequence.workspace.snapshot.baseline_ref.run_id == runs[0]
    cleared = sequence.runtime.apply_action(action)
    assert cleared.status is ActionStatus.APPLIED and sequence.workspace.snapshot.baseline_ref is None
    assert read(sequence, "cv.sequence.inspect")["baseline"] is None
    assert sequence.workspace.snapshot.selected_run_id == runs[1]
