from types import SimpleNamespace

import pytest

from screen_selector.cv.panel.context_adapters import (
    DefaultCVPanelRecipePort,
)
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphEdgeSpec,
    GraphOutputBinding,
    GraphSpec,
    new_graph_edge,
)
from screen_selector.cv.providers import (
    build_default_temporal_provider_registry,
)
from screen_selector.cv.sequences.adapters.named_artifacts import (
    SequenceNamedArtifactAdapter,
)
from screen_selector.selector.persistence.named_graph_artifacts import (
    NAMED_GRAPH_LIBRARY_ARTIFACT_REF,
    NAMED_GRAPH_LIBRARY_PROJECT_FIELD,
    NamedGraphArtifactLibrary,
    SelectorProjectNamedGraphArtifactPort,
    load_named_graph_project_artifact,
)
from screen_selector.selector.persistence.data_manager import DataManager
from tests.test_selector_cv_metadata_persistence import _DummyCanvasController


def _temporal_graph() -> GraphSpec:
    source = build_graph_node("source_frame_stream", node_id="source")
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
        execution_family="temporal",
    )


class _ProjectOwner:
    def __init__(self, root, project_id="project-a"):
        self.current_project_id = project_id
        self.current_project_dir = str(root)
        self.current_artifact_root_rel = "project_artifacts"
        self._state = {
            "payload": {},
            "artifact_ref": "",
            "content_hash": "",
            "error": "",
        }
        self.autosave_calls = 0

    def get_current_named_graph_artifact_library_state(self):
        return dict(self._state)

    def set_current_named_graph_artifact_library_state(
        self, *, payload, artifact_ref, content_hash, error=""
    ):
        self._state = {
            "payload": payload,
            "artifact_ref": artifact_ref,
            "content_hash": content_hash,
            "error": error,
        }

    def trigger_auto_save(self):
        self.autosave_calls += 1


def test_project_owner_publishes_and_reads_exact_graph_artifact(tmp_path):
    owner = _ProjectOwner(tmp_path)
    port = SelectorProjectNamedGraphArtifactPort(owner)
    recipe = DefaultCVPanelRecipePort()
    recipe.bind_named_graph_artifact_owner(port)
    panel = SimpleNamespace(
        pipeline_editor=SimpleNamespace(get_graph_spec=_temporal_graph)
    )

    artifact = recipe.publish_graph_artifact(
        panel=panel,
        artifact_name="Motion graph",
    )

    assert artifact.spec_kind == "method_graph"
    assert artifact.execution_family == "temporal"
    assert artifact.compiled_plan_digest
    assert port.list_compiled_artifacts() == (artifact,)
    assert port.capture_compiled_artifact(artifact.artifact_ref) == artifact
    assert owner.autosave_calls == 1


def test_graph_artifact_project_ref_and_payload_are_strictly_bound(tmp_path):
    owner = _ProjectOwner(tmp_path)
    port = SelectorProjectNamedGraphArtifactPort(owner)
    recipe = DefaultCVPanelRecipePort(port)
    panel = SimpleNamespace(
        pipeline_editor=SimpleNamespace(get_graph_spec=_temporal_graph)
    )
    artifact = recipe.publish_graph_artifact(
        panel=panel,
        artifact_name="Motion graph",
    )
    state = owner.get_current_named_graph_artifact_library_state()
    project_payload = {
        "project_info": {"project_id": owner.current_project_id},
        NAMED_GRAPH_LIBRARY_PROJECT_FIELD: {
            "artifact_ref": NAMED_GRAPH_LIBRARY_ARTIFACT_REF,
            "content_hash": state["content_hash"],
            "content_digest": state["payload"]["content_digest"],
            "schema_version": state["payload"]["schema_version"],
            "artifact_count": 1,
            "revision": 1,
        },
    }
    loaded = load_named_graph_project_artifact(
        project_payload=project_payload,
        project_dir=owner.current_project_dir,
        artifact_root_rel=owner.current_artifact_root_rel,
    )
    assert loaded.error == ""
    assert loaded.library is not None
    assert loaded.library.artifacts == (artifact,)

    tampered = dict(project_payload)
    tampered[NAMED_GRAPH_LIBRARY_PROJECT_FIELD] = dict(
        project_payload[NAMED_GRAPH_LIBRARY_PROJECT_FIELD],
        content_digest="0" * 64,
    )
    failed = load_named_graph_project_artifact(
        project_payload=tampered,
        project_dir=owner.current_project_dir,
        artifact_root_rel=owner.current_artifact_root_rel,
    )
    assert failed.library is None
    assert "mismatch" in failed.error


def test_sequence_projection_lists_temporal_graph_and_rejects_frame_graph():
    recipe = DefaultCVPanelRecipePort()
    graph = recipe._compile_authored_spec(
        artifact_name="Motion graph",
        spec=_temporal_graph(),
    )
    frame = DefaultCVPanelRecipePort._compile_authored_spec(
        artifact_name="Frame graph",
        spec=GraphSpec(
            output_binding=GraphOutputBinding(result_node_id="result"),
            nodes=[
                build_graph_node("source_image", node_id="source"),
                build_graph_node("result_output", node_id="result"),
            ],
            edges=[
                new_graph_edge(
                    "source",
                    "image",
                    "result",
                    "image",
                    edge_id="edge-source-result",
                )
            ],
            execution_family="frame",
        ),
    )

    class _Owner:
        def list_compiled_artifacts(self):
            return (graph, frame)

        def capture_compiled_artifact(self, ref):
            return {graph.artifact_ref: graph, frame.artifact_ref: frame}[ref]

        def publish_compiled_artifact(self, artifact, *, overwrite=False):
            return artifact

    recipe.bind_named_graph_artifact_owner(_Owner())
    adapter = SequenceNamedArtifactAdapter(
        lambda: recipe.list_compiled_artifacts(panel=SimpleNamespace()),
        lambda ref: recipe.capture_compiled_artifact(
            panel=SimpleNamespace(),
            artifact_ref=ref,
        ),
        temporal_provider_registry=(
            build_default_temporal_provider_registry()
        ),
    )
    descriptors = adapter.descriptors()
    by_name = {item.display_name: item for item in descriptors}
    assert by_name["Motion graph"].available is True
    assert by_name["Motion graph"].output_kinds == (
        "motion_metric",
        "motion_regions",
    )
    assert tuple(
        schema.output_kind
        for schema in by_name["Motion graph"].output_schemas
    ) == ("motion_metric", "motion_regions")
    assert by_name["Frame graph"].available is False
    with pytest.raises(RuntimeError):
        adapter.resolve("missing")


def test_data_manager_save_load_preserves_named_graph_library(tmp_path):
    manager = DataManager(_DummyCanvasController())
    recipe = DefaultCVPanelRecipePort()
    artifact = recipe._compile_authored_spec(
        artifact_name="Motion graph",
        spec=_temporal_graph(),
    )
    library = NamedGraphArtifactLibrary(
        project_id=manager.current_project_id,
        artifacts=(artifact,),
    )
    manager.set_current_named_graph_artifact_library_state(
        payload=library.to_dict(),
        artifact_ref="",
        content_hash="",
    )
    project_path = tmp_path / "named_graph_project.json"
    assert manager.save_annotations(
        str(project_path),
        project_name="Named Graph Project",
    )

    loaded_manager = DataManager(_DummyCanvasController())
    loaded_manager.load_annotations(str(project_path))
    loaded = (
        loaded_manager
        .get_current_named_graph_artifact_library_state()
    )
    assert loaded["payload"]["artifacts"][0]["artifact_ref"] == (
        artifact.artifact_ref
    )
