"""Local Agent/owner -> saved program mechanisms, without a model substitute.

Synthetic PNGs qualify state, source and execution contracts. They do not
qualify native-model authoring, real-video accuracy or Code-agent handoff.
"""

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.adapters.cv_sequence_images import decode_sequence_images
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.presentation_pipeline_editor import PresentationPipelineEditor
from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository
from screen_selector.cv.pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace
from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
from screen_selector.cv.sequences.adapters.cv_panel_authoring import SequenceCVAuthoringAdapter
from screen_selector.cv.sequences.adapters.agent_context import SequenceAgentContextAdapter
from screen_selector.cv.sequences.adapters.execution import SequenceExecutionAdapter
from screen_selector.cv.sequences.adapters.named_artifacts import SequenceNamedArtifactAdapter
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace
from screen_selector.cv.temporal.service import TemporalRunService
from screen_selector.selector.persistence.named_graph_artifacts import SelectorProjectNamedGraphArtifactPort
from tests.test_ai_agent_cv_sequence import _apply, _owners, _ImageSettings, runtime_spec
from tests.test_ai_agent_cv_sequence_replay import _FileSource, _read, _terminal
from tests.test_cv_named_graph_project_artifacts import _ProjectOwner


@pytest.fixture
def owners(qtbot, tmp_path):
    store = TemporalRunStoreService(tmp_path / "runs")
    panel, workspace, video, source = _owners(
        qtbot, source=_FileSource(tmp_path / "images"),
        run_service=TemporalRunService(store), query=store.query_service(),
    )
    owned = SimpleNamespace(adapter=CVAgentAdapter(panel), panel=panel,
        workspace=workspace, video=video, source=source, store=store)
    try:
        yield owned
    finally:
        video.shutdown()


def _publish(owned, qtbot):
    run = _apply(owned.adapter, "run").output_payload
    qtbot.waitUntil(lambda: not owned.video.controller.is_running, timeout=15000)
    result = _read(owned.adapter, "run_status", run["job_id"])
    assert result.status is ActionStatus.APPLIED, result.message
    status = result.output_payload
    assert status["state"] == "completed", status
    started = _apply(owned.adapter, "prepare_replay_program", job_id=run["job_id"]).output_payload
    prepared = _terminal(qtbot, owned, started["job_id"])
    assert prepared["state"] == "completed", prepared
    assert prepared["working_copy_ready"]
    replay = owned.adapter.sequence.replay
    record = replay._controller.status(replay._jobs[started["job_id"]]["owner_job"])
    return run, record


def _execute(program, destination):
    # Deliberately start a new interpreter, independent of the fixture's Qt app.
    code = ("import runpy,sys; from PySide6.QtCore import QCoreApplication; "
            "assert QCoreApplication.instance() is None; path=sys.argv[1]; "
            "sys.argv=sys.argv[1:]; runpy.run_path(path,run_name='__main__'); "
            "assert QCoreApplication.instance() is None")
    return subprocess.run([sys.executable, "-c", code, str(program),
        "--result-store", str(destination)], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, timeout=60)


def _named_workspace(owned, qtbot, port):
    """Inject the normal named-artifact ports into the existing Qt owner."""
    panel, video = owned.panel, owned.video
    artifacts = SequenceNamedArtifactAdapter(
        lambda: port.list_compiled_artifacts(panel=panel),
        lambda ref: port.capture_compiled_artifact(panel=panel, artifact_ref=ref),
        temporal_provider_registry=video.controller.provider_registry,
    )
    context = owned.workspace._context_adapter
    video.sequence_authoring_state_changed.disconnect(owned.workspace._authoring_adapter.accept_authoring_state)
    authoring = SequenceCVAuthoringAdapter(context, video.accept_sequence_authoring_handoff,
        authoring_host=video, resolve_authored_artifact=artifacts.resolve)
    video.sequence_authoring_state_changed.connect(authoring.accept_authoring_state)
    workspace = SequenceWorkspace(context_adapter=context,
        view_model=SequenceWorkspaceViewModel(
            lambda: (*video.controller.provider_registry.descriptors(), *artifacts.descriptors()),
            SequenceResultQueryAdapter(owned.store.query_service()), defer_presentation_queries=True),
        authoring_adapter=authoring, execution_adapter=SequenceExecutionAdapter(
            submit=video.controller.start_sequence_request,
            cancel=lambda: video.controller.cancel_owned("sequence_workspace"),
            is_running=lambda: video.controller.is_running,
            can_cancel_active=lambda: video.controller.active_owner_id == "sequence_workspace"))
    qtbot.addWidget(workspace)
    workspace.playhead_requested.connect(owned.source.go_to_frame)
    panel.mw.sequence_workspace = owned.workspace = workspace
    panel.mw.sequence_agent_context_adapter = SequenceAgentContextAdapter(lambda: workspace.snapshot)
    workspace.command_snapshot()


def test_agent_editable_linear_draft_publication_and_program_keep_exact_plan(owners, qtbot, tmp_path):
    panel = owners.panel
    panel.pipeline_editor = PresentationPipelineEditor(panel, owners.video)
    qtbot.addWidget(panel.pipeline_editor)
    panel.pipeline_artifact_repository = NamedPipelineRepository(tmp_path / "named-pipelines")
    port = DefaultCVPanelRecipePort()
    _named_workspace(owners, qtbot, port)
    adapter = owners.adapter
    _apply(adapter, "select_frame", frame_index=3)
    _apply(adapter, "select_method", provider_id="screph.opencv.optical_flow_farneback.v1")
    owners.workspace.command_snapshot()
    sequence_context = panel.mw.sequence_agent_context_adapter.build_snapshot().to_dict()
    assert sequence_context["status"] == "ready", sequence_context["issue_codes"]
    spec = runtime_spec("cv.create_pipeline_draft")
    request = ActionRequest(spec.kind, {"steps": ["preprocess_grayscale", "canny"]},
         context=AgentContextSnapshot(source="cv", competence="cv",
         metadata={"sequence_context": sequence_context}))
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    editable = panel.pipeline_editor.get_spec()
    assert editable.metadata["agent_draft"]
    # The finite Agent pipeline draft accepts step identities. Human editing
    # of its parameters goes through the existing guarded editor owner.
    editable.steps[-1].params.update(threshold1=37, threshold2=91)
    panel.pipeline_editor.import_spec(editable)
    editable = panel.pipeline_editor.get_spec()
    assert editable.steps[-1].params["threshold1"] == 37
    published = port.publish_linear_artifact(panel=panel, artifact_name="Agent edges")
    _apply(adapter, "select_range", start_frame=2, end_frame=5, anchor_frame=2)
    _apply(adapter, "select_method", provider_id=published.artifact_ref)
    run, record = _publish(owners, qtbot)
    assert run["compiled_plan_digest"] == published.compiled_plan_digest
    # A later editable draft changes neither the named artifact nor the recipe.
    edited = panel.pipeline_editor.get_spec()
    edited.steps[-1].params["threshold1"] = 199
    panel.pipeline_editor.import_spec(edited)
    destination = tmp_path / "pipeline-program-results"
    result = _execute(record["working_copy"]["paths"]["program.py"], destination)
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = json.loads(result.stdout.strip().splitlines()[-1])
    assert receipt["status"] == "completed" and receipt["compiled_plan_digest"] == published.compiled_plan_digest
    query = TemporalRunStoreService(destination).query_service()
    rows = query.query_run_observations(receipt["run_id"])
    assert tuple(row.source_frame_ref.source_frame_ordinal for row in rows) == (2, 3, 4, 5)
    assert all(row.output_kind == "frame_pipeline_result" and row.payload["status"] == "ok" for row in rows)
    assert all(row.payload["trace_steps"] == 2 for row in rows)
    assert all(row.payload["metrics"]["compiled_plan_digest"] == published.compiled_plan_digest for row in rows)
    provenance = query.get_run_provenance(receipt["run_id"])["frame_pipeline"]
    assert provenance["compiled_plan"]["operations"][-1]["canonical_params"]["threshold1"] == 37


def test_agent_editable_temporal_graph_program_restarts_background_model(owners, qtbot, tmp_path):
    panel = owners.panel
    settings = _ImageSettings()
    settings.values = dict(settings.values)
    panel.mw.settings_manager = settings
    panel.pipeline_artifact_repository = NamedPipelineRepository(tmp_path / "linear-library")
    panel.pipeline_editor = CVMethodFlowWorkspace(panel, owners.video)
    qtbot.addWidget(panel.pipeline_editor)
    project_owner = _ProjectOwner(tmp_path / "graph-project")
    port = DefaultCVPanelRecipePort(SelectorProjectNamedGraphArtifactPort(project_owner))
    _named_workspace(owners, qtbot, port)
    adapter = owners.adapter
    _apply(adapter, "select_frame", frame_index=3)
    _apply(adapter, "select_method", provider_id="screph.opencv.optical_flow_farneback.v1")
    owners.workspace.command_snapshot()
    context = panel.mw.sequence_agent_context_adapter.build_snapshot().to_dict()
    assert context["status"] == "ready", context["issue_codes"]
    spec = runtime_spec("cv.create_graph_draft")
    request = ActionRequest(spec.kind, {"execution_family": "temporal", "auto_connect": True,
        "nodes": ["source_frame_stream", {"node_type": "temporal_motion_detector",
            "params": {"history": 3, "minimum_area": 1}}]},
        context=AgentContextSnapshot(source="cv", competence="cv", metadata={"sequence_context": context}))
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.APPLIED, result
    editable = panel.pipeline_editor.get_graph_spec()
    assert editable.execution_family == "temporal" and len(editable.edges) == 1
    assert editable.metadata["agent_draft"]
    motion = next(node for node in editable.nodes if node.node_type == "temporal_motion_detector")
    assert motion.params["history"] == 3
    published = port.publish_graph_artifact(panel=panel, artifact_name="Agent motion")
    assert project_owner.autosave_calls == 1
    _apply(adapter, "select_range", start_frame=2, end_frame=5, anchor_frame=2)
    _apply(adapter, "select_method", provider_id=published.artifact_ref)
    run, record = _publish(owners, qtbot)
    assert run["compiled_plan_digest"] == published.compiled_plan_digest
    ids, outputs = [], []
    for iteration in range(2):
        destination = tmp_path / f"graph-results-{iteration}"
        result = _execute(record["working_copy"]["paths"]["program.py"], destination)
        assert result.returncode == 0, result.stdout + result.stderr
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        assert receipt["status"] == "completed"
        assert receipt["compiled_plan_digest"] == published.compiled_plan_digest
        query = TemporalRunStoreService(destination).query_service()
        rows = query.query_run_observations(receipt["run_id"])
        assert len(rows) == 8
        metrics = [row for row in rows if row.output_kind == "motion_metric"]
        assert tuple(row.source_frame_ref.source_frame_ordinal for row in metrics) == (2, 3, 4, 5)
        # First input is foreground after every fresh MOG2 initialization.
        assert metrics[0].payload["motion_ratio"] == 1.0
        assert metrics[-1].payload["motion_ratio"] < 1.0
        assert all(row.payload["temporal_node_id"] == motion.id for row in rows)
        provenance = query.get_run_provenance(receipt["run_id"])
        compiled_motion = next(node for node in provenance["compiled_graph"]["nodes"] if node["node_id"] == motion.id)
        assert compiled_motion["params"]["history"] == 3
        # Timings are real measured values; compare only semantic outputs.
        outputs.append([(row.source_frame_ref, row.output_kind,
            {key: value for key, value in row.payload.items() if key != "node_latency_ms"}) for row in rows])
        ids.append(receipt["run_id"])
    assert outputs[0] == outputs[1]
    assert len({run["runtime_run_id"], *ids}) == 3


@pytest.mark.parametrize("scenario", ["tracker", "flow_reverse_stride"])
def test_agent_program_fresh_state_and_editable_result_logic(owners, qtbot, tmp_path, scenario):
    adapter = owners.adapter
    if scenario == "tracker":
        _apply(adapter, "select_range", start_frame=0, end_frame=3, anchor_frame=0)
        _apply(adapter, "select_method", provider_id="screph.opencv.tracker_mil.v1")
        images = adapter.sequence.accept_images(decode_sequence_images(adapter.sequence.prepare_images()))
        _apply(adapter, "configure", seed_image_id=images[0].image_id,
               seed_bbox=[8, 8, 12, 10])
        expected_frames = (0, 1, 2, 3)
    else:
        _apply(adapter, "select_range", start_frame=1, end_frame=7, anchor_frame=7)
        _apply(adapter, "select_method", provider_id="screph.opencv.optical_flow_farneback.v1")
        _apply(adapter, "configure", direction="backward", stride=2,
               patch={"magnitude_threshold": 0.1, "grid_step": 4})
        expected_frames = (7, 5, 3, 1)
    run, record = _publish(owners, qtbot)
    archive = record["receipt"]
    working = record["working_copy"]["paths"]
    program = Path(working["program.py"])
    immutable = Path(archive["manifest_path"]).read_bytes()
    # An actual user extension consumes the public receipt and produces a
    # program-owned decision artifact; editing is more than appending a comment.
    program.write_bytes(program.read_bytes() + b'\nimport json\n'
        b'Path(args.result_store, "decision.json").write_text(json.dumps({\n'
        b'    "run_id": receipt.run_id, "decision": "ready" if receipt.status == "completed" else "stop",\n'
        b'    "visited": receipt.coverage["visited_count"],\n'
        b'}), encoding="utf-8")\n')
    original = owners.store.query_service().query_run_observations(run["runtime_run_id"])
    # Delete the mutable source entirely: only the verified frozen closure is used.
    for path in owners.source.media.resolved_frame_paths:
        Path(path).unlink()
    receipts = []
    for iteration in range(2):
        destination = tmp_path / f"executed-{iteration}"
        result = _execute(program, destination)
        assert result.returncode == 0, result.stdout + result.stderr
        receipt = json.loads(result.stdout.strip().splitlines()[-1])
        assert receipt["status"] == "completed"
        assert receipt["coverage"]["visited_count"] == receipt["coverage"]["requested_count"] == 4
        rows = TemporalRunStoreService(destination).query_service().query_run_observations(receipt["run_id"])
        assert tuple(row.source_frame_ref.source_frame_ordinal for row in rows) == expected_frames
        assert [row.source_frame_ref for row in rows] == [row.source_frame_ref for row in original]
        assert receipt["source_catalog_digest"] == archive["source_catalog_digest"]
        assert receipt["compiled_plan_digest"] == archive["compiled_plan_digest"]
        assert json.loads((destination / "decision.json").read_text()) == {
            "run_id": receipt["run_id"], "decision": "ready", "visited": 4,
        }
        if scenario == "tracker":
            assert rows[0].payload["bbox"] == [8.0, 8.0, 12.0, 10.0]
            assert rows[0].payload["keyframe"] is True
            assert all(row.payload["track_id"] == "track_1" for row in rows)
            assert all(row.output_kind == "track_observation" for row in rows)
            assert all(row.payload["coordinate_space"] == "source_image_px" for row in rows)
            # OpenCV MIL updates are stochastic; exact later boxes are not a
            # reproducibility contract or an accuracy claim for these pixels.
        else:
            assert rows[0].payload["warmup"] is True and rows[0].empty
            assert all(row.payload["warmup"] is False for row in rows[1:])
            assert any(row.payload["max_magnitude"] > 0 for row in rows[1:])
            assert all(row.payload["units"]["max_magnitude"] == "px/frame" for row in rows)
            assert [dict(row.payload) for row in rows] == [dict(row.payload) for row in original]
        receipts.append(receipt)
    assert len({run["runtime_run_id"], *(receipt["run_id"] for receipt in receipts)}) == 3
    assert receipts[0]["input_snapshot_hash"] == receipts[1]["input_snapshot_hash"]
    assert Path(archive["manifest_path"]).read_bytes() == immutable


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_emitted_program_rejects_damaged_working_source_before_results(owners, qtbot, tmp_path, damage):
    _apply(owners.adapter, "select_frame", frame_index=1)
    _apply(owners.adapter, "select_method", provider_id="screph.opencv.optical_flow_farneback.v1")
    _run, record = _publish(owners, qtbot)
    working = record["working_copy"]["paths"]
    manifest = json.loads(Path(working["recipe/manifest.json"]).read_bytes())
    member = manifest["input_snapshot"]["source_catalog"]["assets"][0]["members"][0]
    path = Path(working["recipe/" + member["artifact_ref"]])
    if damage == "missing":
        path.unlink()
    else:
        path.write_bytes(b"corrupt frozen PNG")
    destination = tmp_path / "rejected-results"
    result = _execute(working["program.py"], destination)
    assert result.returncode != 0
    if damage == "missing":
        assert "FileNotFoundError" in result.stderr
    else:
        assert "FrozenSourceError" in result.stderr and "replay_source_" in result.stderr
    assert not destination.exists()
