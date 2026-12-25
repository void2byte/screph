from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.capture.application.temporal_reader import (
    TemporalInputEntry,
    TemporalInputSnapshot,
)
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.panel.context_adapters import (
    DefaultCVPanelRecipePort,
)
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.video_workspace import (
    VideoCvWorkspace,
    VideoCvWorkspaceController,
)
from screen_selector.cv.pipeline.artifact_repository import (
    NamedPipelineRepository,
)
from screen_selector.cv.pipeline.method_graph_ui.catalog import (
    build_graph_node,
)
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphEdgeSpec,
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.models import (
    PipelineSpec,
    new_step,
    serialize_pipeline_spec,
)
from screen_selector.cv.providers import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.sequences.adapters.cv_panel_authoring import (
    PreparedSequenceCVAuthoring,
    SequenceCVAuthoringAdapter,
)
from screen_selector.cv.sequences.adapters.capture_source import CaptureSequenceContextAdapter
from screen_selector.cv.sequences.adapters.execution import (
    SequenceExecutionAdapter,
)
from screen_selector.cv.sequences.adapters.named_artifacts import (
    SequenceNamedArtifactAdapter,
)
from screen_selector.cv.sequences.authoring_recipe import (
    build_sequence_authoring_state,
)
from screen_selector.cv.sequences.contracts import (
    SequenceAuthoringRequest,
    SequenceContext,
    SequenceInputPattern,
    SequenceScope,
)
from screen_selector.cv.sequences.profile_projection import (
    project_temporal_providers,
)
from screen_selector.cv.temporal import TemporalProjectBinding
from screen_selector.shared.selection_context import SelectionContextToken


def _linear_spec() -> PipelineSpec:
    return PipelineSpec(steps=[new_step("canny")])


def _temporal_graph() -> GraphSpec:
    source = build_graph_node(
        "source_frame_stream",
        node_id="source",
    )
    motion = build_graph_node(
        "temporal_motion_detector",
        node_id="motion",
    )
    return GraphSpec(
        nodes=[source, motion],
        edges=[
            GraphEdgeSpec(
                "edge-source-motion",
                "source",
                "frames",
                "motion",
                "frames",
            )
        ],
        metadata={"graph_id": "named-motion"},
        execution_family="temporal",
    )


def _frame_graph() -> GraphSpec:
    return GraphSpec(
        output_binding=GraphOutputBinding(result_node_id="result"),
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node(
                "preprocess_gamma",
                node_id="gamma",
                params={"gamma": 0.7},
            ),
            build_graph_node("result_output", node_id="result"),
        ],
        edges=[
            new_graph_edge(
                "source",
                "image",
                "gamma",
                "image",
                edge_id="edge-source-gamma",
            ),
            new_graph_edge(
                "gamma",
                "image",
                "result",
                "image",
                edge_id="edge-gamma-result",
            ),
        ],
        cv_mode="general",
        execution_family="frame",
    )


def _input_snapshot() -> TemporalInputSnapshot:
    return TemporalInputSnapshot(
        "snapshot-a",
        tuple(
            TemporalInputEntry(
                index,
                SourceFrameRef(
                    "asset-a",
                    "revision-a",
                    source_frame_ordinal=index,
                ),
            )
            for index in range(3)
        ),
        "timeline-a",
        2,
    )


def _context() -> SequenceContext:
    return SequenceContext(
        project_ref="project-a",
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_frame_count=3,
        scope=SequenceScope(0, 2, 1),
        source_snapshot_ref="snapshot-a",
        context_revision=1,
    )


def _artifact_adapter(repository, port, panel):
    return SequenceNamedArtifactAdapter(
        lambda: port.list_compiled_artifacts(panel=panel),
        lambda artifact_ref: port.capture_compiled_artifact(
            panel=panel,
            artifact_ref=artifact_ref,
        ),
        temporal_provider_registry=(
            build_default_temporal_provider_registry()
        ),
    )


def test_named_linear_recipe_and_sequence_capture_share_exact_artifact_and_plan(
    tmp_path,
):
    repository = NamedPipelineRepository(tmp_path / "named-cv")
    spec = _linear_spec()
    repository.save("Edges", spec)
    panel = SimpleNamespace(pipeline_artifact_repository=repository)
    port = DefaultCVPanelRecipePort()
    artifact = port.list_compiled_artifacts(panel=panel)[0]

    compiled = port.capture_compiled_artifact(
        panel=panel,
        artifact_ref=artifact.artifact_ref,
    )
    recipe = port.capture(
        panel=panel,
        input_snapshot=CVPanelInputSnapshot(
            image=np.zeros((8, 10, 3), dtype=np.uint8),
            rect=(0.0, 0.0, 10.0, 8.0),
            canonical_source_ref="source-a",
            source_revision=1,
            context_revision=2,
        ),
        mode="Pipeline",
        ui_mode="pipeline_linear",
        params={},
        pipeline_json=json.dumps(serialize_pipeline_spec(spec)),
        method_flow_json="",
        settings_snapshot={},
        recipe_id="normal-cv:edges",
        presentation=False,
    )

    identity = recipe.execution_settings["authored_artifact"]
    assert compiled.compiled_plan_digest
    assert identity["artifact_ref"] == compiled.artifact_ref
    assert identity["artifact_digest"] == compiled.artifact_digest
    assert identity["compiled_plan_digest"] == (
        compiled.compiled_plan_digest
    )
    assert recipe.execution_settings["compiled_plan_digest"] == (
        compiled.compiled_plan_digest
    )


def test_named_temporal_artifact_observes_refreshed_registry_and_rollback():
    compiled = DefaultCVPanelRecipePort()._compile_authored_spec(
        artifact_name="Motion graph", spec=_temporal_graph(),
    )
    registry = build_default_temporal_provider_registry()
    adapter = SequenceNamedArtifactAdapter(
        lambda: (compiled,), lambda _ref: compiled,
        temporal_provider_registry=registry,
    )
    original = adapter.descriptors()[0]
    assert original.available
    assert original.output_schemas
    adapter.bind_provider_registry(SimpleNamespace(descriptors=lambda: ()))
    unavailable = adapter.descriptors()[0]
    assert not unavailable.available
    assert unavailable.authored_artifact_ref == original.authored_artifact_ref
    adapter.bind_provider_registry(registry)
    restored = adapter.descriptors()[0]
    assert restored.available
    assert restored.output_schemas == original.output_schemas
    assert restored.compiled_plan_digest == original.compiled_plan_digest


def test_named_sequence_catalog_checks_headless_support_before_run(tmp_path):
    repository = NamedPipelineRepository(tmp_path / "named-cv")
    repository.save("Edges", _linear_spec())
    repository.save("Unqualified clustering", PipelineSpec(steps=[new_step("kmeans_mask")]))
    panel = SimpleNamespace(pipeline_artifact_repository=repository)
    adapter = _artifact_adapter(repository, DefaultCVPanelRecipePort(), panel)
    rows = adapter.descriptors()
    supported = next(row for row in rows if row.available)
    blocked = next(row for row in rows if not row.available)
    assert supported.compiled_plan_digest
    assert blocked.capability.ready is False
    assert "kmeans_mask" in blocked.unavailable_reason
    assert "not headless-compatible" in blocked.unavailable_reason
    with pytest.raises(ValueError, match="not headless-compatible"):
        adapter.resolve(blocked.authored_artifact_ref)


def test_frame_graph_compiles_but_is_not_claimed_by_the_linear_named_owner(
    tmp_path,
):
    repository = NamedPipelineRepository(tmp_path / "named-cv")
    graph = _frame_graph()
    panel = SimpleNamespace(pipeline_artifact_repository=repository)
    port = DefaultCVPanelRecipePort()
    compiled = port._compile_authored_spec(
        artifact_name="Gamma graph",
        spec=graph,
    )
    recipe = port.capture(
        panel=panel,
        input_snapshot=CVPanelInputSnapshot(
            image=np.zeros((8, 10, 3), dtype=np.uint8),
            rect=(0.0, 0.0, 10.0, 8.0),
            canonical_source_ref="source-a",
            source_revision=1,
            context_revision=2,
        ),
        mode="Pipeline",
        ui_mode="pipeline_graph",
        params={},
        pipeline_json="",
        method_flow_json=json.dumps(serialize_graph_spec(graph)),
        settings_snapshot={},
        recipe_id="normal-cv:gamma-graph",
        presentation=False,
    )
    assert "authored_artifact" not in recipe.execution_settings
    assert recipe.execution_settings["compiled_plan_digest"] == (
        compiled.compiled_plan_digest
    )
    assert port.list_compiled_artifacts(panel=panel) == ()


def test_sequence_authoring_carries_owner_snapshot_and_rejects_foreign_artifact(
    tmp_path,
):
    repository = NamedPipelineRepository(tmp_path / "named-cv")
    repository.save("Edges", _linear_spec())
    alternate = _linear_spec()
    alternate.steps[0].params["threshold1"] = 77
    repository.save("Edges alternate", alternate)
    panel = SimpleNamespace(pipeline_artifact_repository=repository)
    port = DefaultCVPanelRecipePort()
    artifacts = _artifact_adapter(repository, port, panel)
    cards = project_temporal_providers(artifacts.descriptors())
    method = next(
        item for item in cards if item.method_id == "named_linear_pipeline"
    )
    assert len(method.output_schemas) == 1
    assert (
        method.output_schemas[0].output_kind
        == "frame_pipeline_result"
    )
    assert (
        method.output_schemas[0].preferred_presentation.value
        == "table"
    )
    activated = []
    initial_context = _context()
    source = CaptureSequenceContextAdapter(
        project_ref=lambda: initial_context.project_ref,
        project_revision=lambda: initial_context.project_revision,
        timeline_state=lambda: {"timeline_id": initial_context.timeline_id,
            "timeline_revision": initial_context.timeline_revision, "source_generation": 0},
        frame_count=lambda: initial_context.source_frame_count,
        current_frame=lambda: initial_context.scope.anchor_frame,
        freeze_range=lambda _start, _end: _input_snapshot(),
    )
    context = source.read_context(initial_context.scope)
    authoring = SequenceCVAuthoringAdapter(
        source,
        activated.append,
        resolve_authored_artifact=artifacts.resolve,
    )

    request = authoring.open_in_cv(context, method)
    handoff = activated[0]
    compiled = handoff.authored_artifact
    assert compiled is not None
    assert request.authored_artifact_ref == compiled.artifact_ref
    assert request.provider_id == compiled.artifact_ref

    state = build_sequence_authoring_state(
        request,
        handoff.input_snapshot,
        authoring_revision=1,
        parameter_revision=0,
        params={},
        capability_plan={"ready": True, "issue_codes": ()},
        input_snapshot_digest=handoff.input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
        compiled_plan_digest=compiled.compiled_plan_digest,
        execution_definition=compiled.to_execution_definition(),
    )
    authoring.accept_authoring_state(state)
    execution = authoring.prepare_execution_request(
        SequenceExecutionAdapter(
            request_id_factory=lambda: "named-artifact-run"
        ),
        context=context,
        method=method,
    )

    assert execution.provider_id == compiled.artifact_ref
    assert execution.compiled_plan_digest == compiled.compiled_plan_digest
    assert execution.execution_definition["artifact_ref"] == (
        compiled.artifact_ref
    )

    foreign = next(
        artifacts.resolve(item.authored_artifact_ref)
        for item in cards
        if item.provider_id != method.provider_id
    )
    foreign_state = build_sequence_authoring_state(
        request,
        handoff.input_snapshot,
        authoring_revision=2,
        parameter_revision=0,
        params={},
        capability_plan={"ready": True, "issue_codes": ()},
        input_snapshot_digest=handoff.input_snapshot_digest,
        execution_scope="offline_range",
        gap_policy="reset",
        direction="forward",
        stride=1,
        processing_scale=1.0,
        pre_roll_frames=0,
        post_roll_frames=0,
        live_drop_policy="reject",
        compiled_plan_digest=foreign.compiled_plan_digest,
        execution_definition=foreign.to_execution_definition(),
    )
    with pytest.raises(RuntimeError, match="Stale or foreign"):
        authoring.accept_authoring_state(foreign_state)

    changed = repository.load("Edges")
    changed.steps[0].params["threshold1"] = 99
    repository.save("Edges", changed)
    with pytest.raises(
        RuntimeError,
        match="stale or unavailable",
    ):
        authoring.open_in_cv(_context(), method)


@pytest.mark.parametrize("artifact_kind", ["linear", "temporal_graph"])
def test_video_controller_executes_only_digest_verified_named_artifact(
    tmp_path,
    artifact_kind,
):
    repository = NamedPipelineRepository(tmp_path / "named-cv")
    if artifact_kind == "linear":
        repository.save("Edges", _linear_spec())
        panel = SimpleNamespace(pipeline_artifact_repository=repository)
        compiled = DefaultCVPanelRecipePort().list_compiled_artifacts(
            panel=panel
        )[0]
    else:
        compiled = DefaultCVPanelRecipePort()._compile_authored_spec(
            artifact_name="Motion graph",
            spec=_temporal_graph(),
        )
    snapshot = _input_snapshot()
    reader = SimpleNamespace(implementation_id="fake.reader")
    source_service = SimpleNamespace(
        create_reader=lambda _snapshot: reader,
        verification_snapshot=lambda _snapshot: {"verified": True},
    )
    from screen_selector.capture.application.frozen_source_catalog import ReplaySourceUnsupported

    def unreplayable(*args, **kwargs):
        raise ReplaySourceUnsupported("replay_source_unverified")

    source_service.freeze_replay_sources = unreplayable
    captured = {}
    run_service = SimpleNamespace(
        execute=lambda **kwargs: captured.update(kwargs) or "outcome",
        store_root=tmp_path / "run-store",
    )
    controller = VideoCvWorkspaceController(
        source_service,
        run_service,
        build_default_temporal_provider_registry(),
    )
    request = {
        "run_id": f"run-{artifact_kind}",
        "start_frame": 0,
        "end_frame": 2,
        "provider_id": compiled.artifact_ref,
        "params": {},
        "scope": "offline_range",
        "gap_policy": "reset",
        "parameter_revision": 0,
        "direction": "forward",
        "stride": 1,
        "processing_scale": 1.0,
        "pre_roll_frames": 0,
        "post_roll_frames": 0,
        "input_snapshot": snapshot,
        "compiled_plan_digest": compiled.compiled_plan_digest,
        "execution_definition": compiled.to_execution_definition(),
    }

    assert controller.execute_request(request) == "outcome"
    assert captured["processor"].processor_id == compiled.artifact_ref
    assert captured["run_spec"].compiled_plan_digest == (
        compiled.compiled_plan_digest
    )
    assert captured["run_spec"].execution_definition["artifact_ref"] == (
        compiled.artifact_ref
    )

    request["compiled_plan_digest"] = "0" * 64
    with pytest.raises(
        ValueError,
        match="compiled-plan identity mismatch",
    ):
        controller.execute_request(request)


def test_video_authoring_host_hydrates_named_graph_and_publishes_exact_plan(
    qtbot,
):
    compiled = DefaultCVPanelRecipePort()._compile_authored_spec(
        artifact_name="Motion graph",
        spec=_temporal_graph(),
    )
    hydrated = []
    selected_modes = []
    editor = SimpleNamespace(
        graph_host=SimpleNamespace(
            hydrate_graph_spec=lambda spec, **_kwargs: hydrated.append(spec)
        ),
        select_runtime_mode=selected_modes.append,
    )
    binding = TemporalProjectBinding("project-a", 4)

    class _Capture:
        def get_frame_count(self):
            return 3

        def get_project_timeline_state(self):
            return {
                "timeline_id": "timeline-a",
                "timeline_revision": 2,
            }

        def go_to_frame(self, _frame_index):
            return None

    panel = SimpleNamespace(
        current_selection_context_token=lambda: SelectionContextToken(
            source_ref="video:test",
            frame_ref="frame:0",
        ),
        pipeline_editor=editor,
        mw=SimpleNamespace(
            capture_temporal_source_service=object(),
            temporal_run_service=object(),
            temporal_provider_registry=(
                build_default_temporal_provider_registry()
            ),
            temporal_project_context_provider=lambda: binding,
            screen_capture_widget=_Capture(),
        ),
    )
    workspace = VideoCvWorkspace(panel)
    qtbot.addWidget(workspace)
    request = SequenceAuthoringRequest(
        request_revision=1,
        context_digest="context-a",
        project_ref="project-a",
        project_revision=4,
        timeline_id="timeline-a",
        timeline_revision=2,
        source_snapshot_ref="snapshot-a",
        scope=SequenceScope(0, 2, 1),
        representative_frame=1,
        provider_id=compiled.artifact_ref,
        method_id="named_temporal_method_flow",
        input_pattern=SequenceInputPattern.STATEFUL_STREAM,
        summary={},
        authored_artifact_ref=compiled.artifact_ref,
    )
    states = []
    workspace.sequence_authoring_state_changed.connect(states.append)

    workspace.accept_sequence_authoring_handoff(
        PreparedSequenceCVAuthoring(
            request,
            _input_snapshot(),
            authored_artifact=compiled,
        )
    )

    assert hydrated[0].spec_id == compiled.spec_id
    assert selected_modes == ["pipeline_graph"]
    assert workspace.provider_box.currentData() == compiled.artifact_ref
    assert states[-1].ready is True
    assert states[-1].compiled_plan_digest == compiled.compiled_plan_digest
    assert states[-1].execution_definition["artifact_ref"] == (
        compiled.artifact_ref
    )
