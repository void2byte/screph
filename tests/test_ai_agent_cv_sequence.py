"""Bounded Agent commands over real Sequence/CV owners, without a provider."""

from dataclasses import replace
import json
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.adapters.cv import CVAgentAdapter, _build_graph_draft_spec
from ai_agent.adapters.cv_sequence_images import decode_sequence_images, prepare_sequence_images, require_current_sequence_image
from ai_agent.adapters.cv_sequence_schemas import SEQUENCE_MUTATIONS, sequence_specs
from ai_agent.adapters.cv_workflow_schemas import cv_workflow_input_schemas
from ai_agent.chat.contracts import AgentAttachmentContext, AgentChatRequest
from ai_agent.chat.transient_images import AgentImageError
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.application.temporal_reader import CapturedFrameTemporalReader, TemporalInputEntry, TemporalInputSnapshot
from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.panel.video_workspace import VideoCvWorkspace
from screen_selector.cv.providers import build_default_temporal_provider_registry
from screen_selector.cv.sequences.adapters.agent_context import SequenceAgentContextAdapter
from screen_selector.cv.sequences.adapters.capture_source import CaptureSequenceContextAdapter
from screen_selector.cv.sequences.adapters.cv_panel_authoring import SequenceCVAuthoringAdapter
from screen_selector.cv.sequences.adapters.execution import SequenceExecutionAdapter
from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
from screen_selector.cv.sequences.application.view_model import SequenceWorkspaceViewModel
from screen_selector.cv.sequences.contracts import SequenceContext, SequenceScope
from screen_selector.cv.sequences.ui.workspace import SequenceWorkspace
from screen_selector.cv.temporal import TemporalProjectBinding
from screen_selector.shared.selection_context import SelectionContextToken
from tests.settings_test_double import MutableSettingsTestDouble


class _ImageSettings(MutableSettingsTestDouble):
    values = {"ai_agent.enabled": True,
              "ai_agent.context.allow_images": True, "ai_agent.context.default_payload_mode": "text_with_images"}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None and value is not None else value


class _Reader:
    implementation_id = "fixture.approved_samples.v1"

    def __init__(self, source):
        self.source, self.closed = source, []

    def open(self, spec):
        self.entries = iter(spec.input_snapshot.entries)

    def read_next(self):
        entry = next(self.entries)
        return SimpleNamespace(has_image=True, source_frame_ref=entry.source_frame_ref,
                               timeline_placement=entry.timeline_placement,
                               image=self.source.pixels, color_space="RGB")

    def close(self, reason):
        self.closed.append(reason)


class _Source:
    revision = 2
    current = 0

    def __init__(self, size=(40, 60)):
        self.pixels = np.full((*size, 3), 123, dtype=np.uint8)
        self.readers = []

    def freeze_range(self, start, end):
        return TemporalInputSnapshot("fixture-input", tuple(
            TemporalInputEntry(seq, SourceFrameRef("fixture-asset", "fixture-v1", source_frame_ordinal=index))
            for seq, index in enumerate(range(start, end + 1))), "timeline-a", self.revision)

    def create_reader(self, _snapshot):
        reader = _Reader(self)
        self.readers.append(reader)
        return reader

    def freeze_replay_sources(self, *args, **kwargs):
        from screen_selector.capture.application.frozen_source_catalog import ReplaySourceUnsupported
        raise ReplaySourceUnsupported("replay_source_captured_session_unsupported")

    def get_frame_count(self):
        return 8

    def get_project_timeline_state(self):
        return {"timeline_id": "timeline-a", "timeline_revision": self.revision, "current_frame": self.current, "frame_count": 8}

    def revision_snapshot(self):
        return {"timeline_id": "timeline-a", "timeline_revision": self.revision, "source_generation": 0}

    def go_to_frame(self, index):
        self.current = index


def _context(scope=SequenceScope(0, 7, 0)):
    return SequenceContext("project-a", 4, "timeline-a", 2, 8, scope, "fixture-input")


def _owners(qtbot, *, source=None, run_service=None, query=None):
    source = source or _Source()
    registry = build_default_temporal_provider_registry()
    panel = SimpleNamespace(
        current_selection_context_token=lambda: SelectionContextToken(source_ref="fixture-asset", frame_ref="frame:0"),
        pipeline_editor=SimpleNamespace(),
        mw=SimpleNamespace(capture_temporal_source_service=source, temporal_run_service=run_service or object(),
                           temporal_provider_registry=registry,
                           temporal_project_context_provider=lambda: TemporalProjectBinding("project-a", 4),
                           screen_capture_widget=source),
    )
    video = panel.video_cv_workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(video)
    context = CaptureSequenceContextAdapter(project_ref=lambda: "project-a", project_revision=lambda: 4,
        timeline_state=source.revision_snapshot, frame_count=source.get_frame_count,
        current_frame=lambda: source.current, freeze_range=source.freeze_range)
    model = SequenceWorkspaceViewModel(registry.descriptors,
        SequenceResultQueryAdapter(query) if query else SimpleNamespace(list_context_runs=lambda _ctx: ((), ())),
        defer_presentation_queries=True)
    authoring = SequenceCVAuthoringAdapter(context, video.accept_sequence_authoring_handoff, authoring_host=video)
    video.sequence_authoring_state_changed.connect(authoring.accept_authoring_state)
    workspace = panel.mw.sequence_workspace = SequenceWorkspace(context_adapter=context, view_model=model,
        authoring_adapter=authoring, execution_adapter=SequenceExecutionAdapter(
            submit=video.controller.start_sequence_request, cancel=lambda: video.controller.cancel_owned("sequence_workspace"),
            is_running=lambda: video.controller.is_running,
            can_cancel_active=lambda: video.controller.active_owner_id == "sequence_workspace"))
    qtbot.addWidget(workspace)
    workspace.playhead_requested.connect(source.go_to_frame)
    workspace.refresh_from_host()
    panel.mw.sequence_agent_context_adapter = SequenceAgentContextAdapter(lambda: workspace.snapshot)
    if query:
        panel.temporal_run_query_service = query
    return panel, workspace, video, source


class _ExecutionSource(_Source):
    """Synthetic local pixels decoded through the real Capture reader contract."""
    def __init__(self):
        super().__init__()
        self.read_gate = None
        random = np.random.default_rng(21)
        texture = random.integers(60, 255, (10, 12, 3), dtype=np.uint8)
        self.frames = []
        for index in range(8):
            image = np.zeros_like(self.pixels)
            image[8:18, 8 + index:20 + index] = texture
            self.frames.append(image)

    def freeze_range(self, start, end):
        snapshot = super().freeze_range(start, end)
        return replace(snapshot, entries=tuple(replace(entry, timeline_placement=TimelinePlacement(
            "timeline-a", self.revision, "fixture-clip", entry.source_frame_ref.source_frame_ordinal,
            entry.source_frame_ref)) for entry in snapshot.entries))

    def create_reader(self, _snapshot):
        def get_pixels(index, space):
            if self.read_gate is not None:
                entered, release = self.read_gate
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("fixture decode did not drain")
            return self.frames[index] if space == "rgb" else self.frames[index][:, :, ::-1]
        reader = CapturedFrameTemporalReader(get_pixels)
        self.readers.append(reader)
        return reader

    def verification_snapshot(self, _snapshot):
        return {"assets": {"fixture-asset": {"verification_level": "captured_session_identity"}}}


def _spec(name):
    return next(spec for spec in sequence_specs() if spec.kind == "cv.sequence." + name)


def _apply(adapter, name, **arguments):
    if name != "cancel":
        arguments.setdefault("expected_revision", adapter.sequence.snapshot()[1]["revision"])
    spec = _spec(name)
    request = ActionRequest(spec.kind, arguments)
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED, applied
    return applied


def test_sample_delivery_is_bounded_exact_and_closed():
    source = _Source((1200, 1600))
    prepared = prepare_sequence_images(_context(), source)
    images = decode_sequence_images(prepared)
    assert [image.source["frame_index"] for image in images] == [0, 3, 7]
    assert all((image.width, image.height) == (1024, 768) for image in images)
    assert all(image.source["source_size"] == (1600, 1200) for image in images)
    assert source.readers[-1].closed == ["completed"]
    assert images[0].rgba[:4] == bytes((123, 123, 123, 255))
    require_current_sequence_image(images[0], _context(), source)
    # Pixel approval survives local range changes: exact source identity, not
    # the execution interval, governs an already approved sample's consent.
    require_current_sequence_image(images[-1], _context(SequenceScope(0, 3, 0)), source)
    source.revision += 1
    with pytest.raises(AgentImageError):
        require_current_sequence_image(images[0], _context(), source)


def test_cancelled_or_invalid_decode_closes_the_reader():
    source = _Source()
    prepared = prepare_sequence_images(_context(), source)
    cancelled = Event()
    cancelled.set()
    with pytest.raises(AgentImageError, match="cancelled"):
        decode_sequence_images(prepared, cancelled)
    assert source.readers[-1].closed == ["failed"]
    source.pixels = np.zeros((4, 4), dtype=np.uint8)
    with pytest.raises(AgentImageError, match="pixels_invalid"):
        decode_sequence_images(prepare_sequence_images(_context(), source))
    assert source.readers[-1].closed == ["failed"]


def test_sequence_navigation_stale_preview_and_reversible_owner_state(qtbot):
    panel, workspace, _video, source = _owners(qtbot)
    adapter = CVAgentAdapter(panel)
    result = _apply(adapter, "select_frame", frame_index=2)
    assert source.current == workspace.snapshot.context.scope.anchor_frame == 2
    undo = adapter.revert(result.output_payload["revert_token"])
    assert undo.status is ActionStatus.APPLIED and source.current == 0
    redo = adapter.revert(undo.output_payload["revert_token"])
    assert redo.status is ActionStatus.APPLIED and source.current == 2
    args = {"frame_index": 3, "expected_revision": adapter.sequence.snapshot()[1]["revision"]}
    request = ActionRequest("cv.sequence.select_frame", args)
    preview = adapter.preview(request, _spec("select_frame"))
    workspace.navigate_frame(4)
    stale = adapter.apply(replace(request, preview_token=preview.preview_token, confirmed=True), _spec("select_frame"))
    assert stale.error_code == "agent.sequence.context_stale"
    assert source.current == 4


def test_approved_seed_uses_source_coordinates_and_first_input(qtbot):
    panel, workspace, video, source = _owners(qtbot)
    adapter = CVAgentAdapter(panel)
    _apply(adapter, "select_method", provider_id="screph.opencv.tracker_mil.v1")
    images = adapter.sequence.accept_images(decode_sequence_images(adapter.sequence.prepare_images()))
    result = _apply(adapter, "configure", seed_image_id=images[0].image_id, seed_bbox=[4, 5, 12, 10])
    assert video.sequence_configuration()["params"]["seed_bbox"] == [4, 5, 12, 10]
    assert video.sequence_authoring_state.ready
    undo = adapter.revert(result.output_payload["revert_token"])
    assert undo.status is ActionStatus.APPLIED and "seed_bbox" not in video.sequence_configuration()["params"]
    assert adapter.revert(undo.output_payload["revert_token"]).status is ActionStatus.APPLIED
    bad = adapter.preview(ActionRequest("cv.sequence.configure", {
        "expected_revision": adapter.sequence.snapshot()[1]["revision"], "seed_image_id": images[-1].image_id,
        "seed_bbox": [4, 5, 12, 10]}), _spec("configure"))
    # Preview is side-effect free; owner validation also runs before apply.
    if bad.status is ActionStatus.PREVIEW:
        bad = adapter.apply(ActionRequest("cv.sequence.configure", {
            "expected_revision": adapter.sequence.snapshot()[1]["revision"], "seed_image_id": images[-1].image_id,
            "seed_bbox": [4, 5, 12, 10]}, confirmed=True, preview_token=bad.preview_token), _spec("configure"))
    assert bad.status is ActionStatus.BLOCKED
    assert video.sequence_configuration()["params"]["seed_bbox"] == [4, 5, 12, 10]
    workspace.select_timeline_range(1, 7, 1)
    workspace.select_method("screph.opencv.tracker_mil.v1")
    assert not video.sequence_authoring_state.ready
    assert "sequence_seed_source_frame_changed" in video.sequence_authoring_state.issue_codes


def test_tools_require_turn_read_and_exact_sequence_consent(qtbot):
    panel, _workspace, _video, _source = _owners(qtbot)
    runtime = AIAgentRuntime(settings_manager=_ImageSettings())
    runtime.attach("cv", panel)
    images = runtime.accept_sequence_frames(decode_sequence_images(runtime.prepare_sequence_frames()))
    request = AgentChatRequest("sequence-turn", "sequence-session", "Inspect and track the selected local sequence.",
        transient_images=images, attachment_context=AgentAttachmentContext(
            mode="text_with_images", allow_images=True, artifact_consent_granted=True,
            image_refs=tuple(image.reference() for image in images)))
    session = runtime.create_tool_session(request, AgentContextSnapshot(source="cv", competence="cv"))
    assert "canvas.inspect_crop" not in {tool["name"] for tool in session.catalog}
    before = session.invoke("cv.sequence.select_frame", {"frame_index": 2, "expected_revision": "0" * 64})
    assert before.payload["error_code"] == "agent.sequence.read_required"
    inspected = session.invoke("cv.sequence.inspect", {})
    assert inspected.payload["status"] == "applied", inspected
    result = session.invoke("cv.sequence.inspect_frame", {"image_id": images[0].image_id})
    assert result.images == (images[0],)
    denied = session.invoke("cv.sequence.inspect_frame", {"image_id": "another-turn"})
    assert denied.payload["error_code"] == "agent.image_not_from_this_turn"
    forged = images[0].reference()
    forged["source"]["frame_index"] = 7
    denied_request = replace(request, attachment_context=replace(request.attachment_context, image_refs=(forged,)))
    denied_session = runtime.create_tool_session(denied_request, AgentContextSnapshot(source="cv", competence="cv"))
    assert "cv.sequence.inspect_frame" not in {tool["name"] for tool in denied_session.catalog}
    session.cancel()
    denied_session.cancel()


def test_approved_midpoint_can_seed_new_execution_range_in_same_turn(qtbot):
    panel, workspace, video, source = _owners(qtbot)
    runtime = AIAgentRuntime(settings_manager=_ImageSettings())
    runtime.attach("cv", panel)
    images = runtime.accept_sequence_frames(decode_sequence_images(runtime.prepare_sequence_frames()))
    request = AgentChatRequest("range-turn", "range-session", "Choose an approved initial frame and track locally.",
        transient_images=images, attachment_context=AgentAttachmentContext(mode="text_with_images", allow_images=True,
            artifact_consent_granted=True, image_refs=tuple(image.reference() for image in images)))
    session = runtime.create_tool_session(request, AgentContextSnapshot(source="cv", competence="cv"))

    def command(kind, **arguments):
        read = session.invoke("cv.sequence.inspect", {})
        arguments["expected_revision"] = read.payload["output"]["revision"]
        prepared = session.invoke(kind, arguments)
        assert prepared.payload["status"] == "preview", prepared
        proposal = prepared.proposed_actions[0]
        result = runtime.apply_action(ActionRequest(kind, arguments, context=session.context,
            request_id=proposal["action_id"], preview_token=proposal["preview_token"], confirmed=True))
        assert result.status is ActionStatus.APPLIED, result

    try:
        command("cv.sequence.select_range", start_frame=3, end_frame=7, anchor_frame=3)
        session.validate_images()  # Approval includes frame 0 outside the newly selected local interval.
        command("cv.sequence.select_method", provider_id="screph.opencv.tracker_mil.v1")
        command("cv.sequence.configure", seed_image_id=images[1].image_id, seed_bbox=[4, 5, 12, 10])
        assert video.sequence_authoring_state.ready and workspace.snapshot.context.scope.start_frame == 3
        assert session.invoke("cv.sequence.inspect_frame", {"image_id": images[1].image_id}).images == (images[1],)
        nodes = ["source_frame_stream", {"node_type": "temporal_tracker", "seed_image_id": images[1].image_id,
            "params": {"provider_id": "screph.opencv.tracker_mil.v1", "seed_bbox": [4, 5, 12, 10]}}]
        adapter = runtime.action_router.adapters["cv"]
        metadata = adapter.sequence.graph_seed_metadata({"execution_family": "temporal", "nodes": nodes})
        graph, _nodes, _edges, _warnings, error = _build_graph_draft_spec(nodes, auto_connect=True, cv_mode="general",
            execution_family="temporal", spec=runtime_spec("cv.create_graph_draft"), adapter_key="cv", node_metadata=metadata)
        assert error is None
        from screen_selector.cv.panel.sequence_parameters import validate_graph_seed_bindings
        validate_graph_seed_bindings(graph, source.freeze_range(3, 7), adapter.sequence.snapshot()[1]["source_identity"],
                                    "forward", require_provenance=True)
        denied = session.invoke("cv.sequence.inspect_frame", {"image_id": "unseen-frame-6"})
        assert denied.payload["error_code"] == "agent.image_not_from_this_turn"
        source.revision += 1
        with pytest.raises(AgentImageError):
            session.validate_images()
    finally:
        session.cancel()


def test_temporal_graph_draft_is_explicit_editable_and_seed_bound(qtbot):
    panel, _workspace, _video, _source = _owners(qtbot)
    adapter = CVAgentAdapter(panel)
    images = adapter.sequence.accept_images(decode_sequence_images(adapter.sequence.prepare_images()))
    args = {"execution_family": "temporal", "auto_connect": True, "nodes": ["source_frame_stream",
        {"node_type": "temporal_tracker", "seed_image_id": images[0].image_id,
         "params": {"provider_id": "screph.opencv.tracker_mil.v1", "seed_bbox": [4, 5, 12, 10], "track_id": "car"}}]}
    Draft202012Validator(cv_workflow_input_schemas()["cv.create_graph_draft"]).validate(args)
    metadata = adapter.sequence.graph_seed_metadata(args)
    result = _build_graph_draft_spec(args["nodes"], auto_connect=True, cv_mode="general", execution_family="temporal",
                                     spec=runtime_spec("cv.create_graph_draft"), adapter_key="cv", node_metadata=metadata)
    graph, _nodes, _edges, _warnings, error = result
    assert error is None and graph.execution_family == "temporal" and len(graph.edges) == 1
    assert graph.nodes[1].metadata["sequence_seed"]["source_frame_ref"] == images[0].reference()["source"]["source_frame_ref"]
    from screen_selector.cv.panel.sequence_parameters import validate_graph_seed_bindings
    validate_graph_seed_bindings(graph, adapter.sequence.prepare_images().snapshot,
                                adapter.sequence.snapshot()[1]["source_identity"], "forward", require_provenance=True)
    graph.nodes[1].params["seed_bbox"][0] += 1
    with pytest.raises(ValueError, match="source_frame_changed"):
        validate_graph_seed_bindings(graph, adapter.sequence.prepare_images().snapshot,
                                    adapter.sequence.snapshot()[1]["source_identity"], "forward", require_provenance=True)


def runtime_spec(kind):
    from ai_agent.action_registry import build_default_action_registry
    return build_default_action_registry().get(kind)


def test_sequence_tool_schemas_and_task_authority_are_finite():
    for spec in sequence_specs():
        Draft202012Validator.check_schema(spec.input_schema)
        assert spec.input_schema["additionalProperties"] is False
        assert spec.permission_required == (spec.kind in SEQUENCE_MUTATIONS)
    assert not any(key in json.dumps(spec.input_schema) for spec in sequence_specs() for key in ("file_path", "script", "eval"))


def test_local_sequence_execution_publishes_typed_history_and_fresh_replay(qtbot, tmp_path):
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.temporal.service import TemporalRunService
    store = TemporalRunStoreService(tmp_path / "temporal")
    query = store.query_service()
    panel, workspace, video, source = _owners(qtbot, source=_ExecutionSource(),
        run_service=TemporalRunService(store), query=query)
    adapter = CVAgentAdapter(panel)
    _apply(adapter, "select_method", provider_id="screph.opencv.tracker_mil.v1")
    images = adapter.sequence.accept_images(decode_sequence_images(adapter.sequence.prepare_images()))
    _apply(adapter, "configure", seed_image_id=images[0].image_id, seed_bbox=[8, 8, 12, 10])
    results = []
    release = Event()
    try:
        for _ in range(2):
            started = _apply(adapter, "run").output_payload
            qtbot.waitUntil(lambda: not video.controller.is_running, timeout=15000)
            status = adapter.apply(ActionRequest("cv.sequence.run_status", {"job_id": started["job_id"]}), _spec("run_status"))
            assert status.status is ActionStatus.APPLIED, status
            assert status.output_payload["state"] == "completed", status.output_payload
            assert status.output_payload["visited_count"] == status.output_payload["requested_count"] == 8
            history = adapter.apply(ActionRequest("cv.sequence.read_observations", {
                "job_id": started["job_id"], "start_frame": 0, "end_frame": 7}), _spec("read_observations"))
            assert history.status is ActionStatus.APPLIED, history
            rows = history.output_payload["observations"]
            assert [row["frame_index"] for row in rows] == list(range(8))
            assert [row["source_frame_ref"]["source_frame_ordinal"] for row in rows] == list(range(8))
            assert all(row["geometry"]["contract"]["image_size_px"] == {"width": 60, "height": 40} for row in rows)
            assert rows[0]["geometry"]["bbox"] == [8, 8, 12, 10]  # Fresh initialization, never prior-run state.
            results.append((started, rows))
        assert results[0][0]["runtime_run_id"] != results[1][0]["runtime_run_id"]
        assert results[0][0]["recipe_digest"] == results[1][0]["recipe_digest"]
        assert not adapter.cancel_owned_sequence_run("another-owner")
        too_wide = adapter.apply(ActionRequest("cv.sequence.read_observations", {
            "job_id": results[-1][0]["job_id"], "start_frame": 0, "end_frame": 64}), _spec("read_observations"))
        assert too_wide.status is ActionStatus.BLOCKED and "budget" in too_wide.error_code
        entered = Event()
        source.read_gate = (entered, release)
        stopping = _apply(adapter, "run").output_payload
        qtbot.waitUntil(entered.is_set, timeout=5000)
        receipt = _apply(adapter, "cancel", job_id=stopping["job_id"])
        assert receipt.output_payload["cancellation_requested"] is True
        release.set()
        qtbot.waitUntil(lambda: not video.controller.is_running, timeout=10000)
        stopped = adapter.apply(ActionRequest("cv.sequence.run_status", {"job_id": stopping["job_id"]}), _spec("run_status"))
        assert stopped.output_payload["state"] == "cancelled" and source.current == 0
        source.revision += 1
        stale = adapter.apply(ActionRequest("cv.sequence.run_status", {"job_id": results[-1][0]["job_id"]}), _spec("run_status"))
        assert stale.output_payload["state"] == "stale"
    finally:
        release.set()
        video.controller.shutdown()


def test_sequence_run_rejects_stale_authoring_and_can_bind_current_range(qtbot):
    from screen_selector.cv.sequences.contracts import SequenceAuthoringStateSnapshot

    panel, workspace, video, _source = _owners(qtbot, source=_ExecutionSource())
    adapter = CVAgentAdapter(panel)
    _apply(adapter, "select_range", start_frame=0, end_frame=2, anchor_frame=0)
    _apply(adapter, "select_method", provider_id="screph.opencv.tracker_mil.v1")
    images = adapter.sequence.accept_images(decode_sequence_images(adapter.sequence.prepare_images()))
    _apply(adapter, "configure", seed_image_id=images[0].image_id, seed_bbox=[8, 8, 12, 10])
    state = workspace._authoring_adapter.current_authoring_state
    assert isinstance(state, SequenceAuthoringStateSnapshot) and state.ready
    _apply(adapter, "select_range", start_frame=0, end_frame=7, anchor_frame=0)

    request = ActionRequest("cv.sequence.run", {
        "expected_revision": adapter.sequence.snapshot()[1]["revision"],
    })
    rejected = adapter.preview(request, _spec("run"))
    assert rejected.status is ActionStatus.BLOCKED
    assert "sequence_authored_recipe_not_ready" in rejected.message
    assert "sequence_authoring_context_stale" in rejected.message
    assert not video.controller.is_running
    assert workspace._authoring_adapter.current_authoring_state is state

    # Rebinding through the same owner commands restores exact execution.
    _apply(adapter, "select_method", provider_id="screph.opencv.tracker_mil.v1")
    _apply(adapter, "configure", seed_image_id=images[0].image_id, seed_bbox=[8, 8, 12, 10])
    prepared = workspace.prepare_execution()
    assert prepared.scope.start_frame == 0 and prepared.scope.end_frame == 7
    assert len(prepared.input_snapshot.entries) == 8
    assert prepared.params["seed_bbox"] == [8, 8, 12, 10]
    assert prepared.recipe_digest == video.sequence_authoring_state.recipe_digest


def test_linear_publication_compiles_before_repository_mutation(tmp_path):
    from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
    from screen_selector.cv.pipeline.artifact_repository import NamedPipelineRepository
    from screen_selector.cv.pipeline.models import PipelineSpec, new_step
    repository = NamedPipelineRepository(tmp_path / "named")
    valid = PipelineSpec(steps=[new_step("canny")])
    panel = SimpleNamespace(pipeline_artifact_repository=repository,
                            pipeline_editor=SimpleNamespace(get_spec=lambda: valid))
    port = DefaultCVPanelRecipePort()
    published = port.publish_linear_artifact(panel=panel, artifact_name="Edges")
    assert published.spec_kind == "linear_pipeline" and published.compiled_plan_digest
    assert port.capture_compiled_artifact(panel=panel, artifact_ref=published.artifact_ref) == published
    before = repository.manifest_path.read_bytes()
    panel.pipeline_editor.get_spec = lambda: PipelineSpec(steps=[])
    with pytest.raises(ValueError, match="not compilable"):
        port.publish_linear_artifact(panel=panel, artifact_name="Empty")
    assert repository.manifest_path.read_bytes() == before and repository.list_names() == ("Edges",)
    empty_repository = NamedPipelineRepository(tmp_path / "invalid-only")
    panel.pipeline_artifact_repository = empty_repository
    with pytest.raises(ValueError, match="not compilable"):
        port.publish_linear_artifact(panel=panel, artifact_name="Empty")
    assert not empty_repository.manifest_path.exists()


def test_parameter_widget_failure_rolls_back_owner_configuration(qtbot, monkeypatch):
    panel, _workspace, video, _source = _owners(qtbot)
    adapter = CVAgentAdapter(panel)
    _apply(adapter, "select_method", provider_id="screph.opencv.motion_mog2.v1")
    before = video.sequence_configuration()
    state = video.sequence_authoring_state
    widget = video.sequence_parameter_widget("var_threshold")
    original = widget.set_value

    def fail_new_value(value):
        if value == 9.0:
            raise RuntimeError("fixture control failure")
        original(value)

    monkeypatch.setattr(widget, "set_value", fail_new_value)
    with pytest.raises(RuntimeError, match="fixture control failure"):
        video.configure_sequence(patch={"history": 77, "var_threshold": 9.0}, stride=2)
    assert video.sequence_configuration() == before and video.sequence_authoring_state == state
