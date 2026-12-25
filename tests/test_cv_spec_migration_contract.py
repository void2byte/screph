from copy import deepcopy

import pytest

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GRAPH_JSON_ROLE,
    GRAPH_SCHEMA_VERSION,
    GraphOutputBinding,
    GraphSpec,
    GraphSpecDecodeError,
    advance_graph_spec_revision,
    deserialize_graph_spec,
    deserialize_graph_spec_strict,
    deserialize_graph_spec_with_report,
    graph_spec_change_flags,
    graph_spec_semantic_digest,
    serialize_graph_spec,
)
from screen_selector.cv.pipeline.method_graph_ui.history import MethodFlowHistory
from screen_selector.cv.pipeline.method_graph_ui.compiler import compile_graph_spec
from screen_selector.cv.pipeline.models import (
    PIPELINE_JSON_ROLE,
    PIPELINE_SCHEMA_VERSION,
    PipelineSpec,
    PipelineSpecDecodeError,
    StepSpec,
    deserialize_pipeline_spec,
    deserialize_pipeline_spec_strict,
    deserialize_pipeline_spec_with_report,
    pipeline_spec_semantic_digest,
    serialize_pipeline_spec,
)
from screen_selector.cv.pipeline.spec_identity import (
    CVCatalogBindingState,
    CVSpecRevision,
)


def test_current_specs_decode_without_migration_diagnostics() -> None:
    pipeline_result = deserialize_pipeline_spec_with_report(
        serialize_pipeline_spec(PipelineSpec())
    )
    graph_result = deserialize_graph_spec_with_report(
        serialize_graph_spec(GraphSpec())
    )

    assert pipeline_result.migration_report.status == "current"
    assert pipeline_result.migration_report.diagnostics == ()
    assert graph_result.migration_report.status == "current"
    assert graph_result.migration_report.diagnostics == ()


def test_tolerant_pipeline_migration_assigns_deterministic_ids_and_report() -> None:
    legacy = {
        "steps": [
            {"type": "canny", "params": {}},
            {"id": "same", "type": "preprocess_gamma", "params": {}},
            {"id": "same", "type": "preprocess_grayscale", "params": {}},
        ]
    }

    first = deserialize_pipeline_spec_with_report(legacy)
    second = deserialize_pipeline_spec(legacy)

    assert [step.id for step in first.spec.steps] == [
        "legacy-step-1",
        "same",
        "same-2",
    ]
    assert [step.id for step in second.steps] == [
        "legacy-step-1",
        "same",
        "same-2",
    ]
    assert first.migration_report.migrated is True
    assert {
        diagnostic.code for diagnostic in first.migration_report.diagnostics
    } >= {
        "schema_migrated",
        "missing_json_role",
        "missing_spec_id",
        "missing_spec_kind",
        "missing_revision",
        "missing_cv_mode",
        "missing_step_id",
        "duplicate_step_id",
    }


def test_pipeline_serialization_does_not_generate_random_missing_ids() -> None:
    authored = PipelineSpec(
        steps=[
            StepSpec(id="", type="canny"),
            StepSpec(id="", type="preprocess_gamma"),
        ]
    )

    first = serialize_pipeline_spec(authored)
    second = serialize_pipeline_spec(authored)

    assert [step["id"] for step in first["steps"]] == ["step-1", "step-2"]
    assert [step["id"] for step in second["steps"]] == ["step-1", "step-2"]
    assert [step.id for step in authored.steps] == ["", ""]


def test_tolerant_graph_migration_assigns_deterministic_ids_and_report() -> None:
    legacy = {
        "nodes": [
            {"node_type": "source_image"},
            {"id": "same", "node_type": "preprocess_gamma"},
            {"id": "same", "node_type": "result_output"},
        ],
        "edges": [],
    }

    first = deserialize_graph_spec_with_report(legacy)
    second = deserialize_graph_spec(legacy)

    assert [node.id for node in first.spec.nodes] == [
        "legacy-node-1",
        "same",
        "same-2",
    ]
    assert [node.id for node in second.nodes] == [
        "legacy-node-1",
        "same",
        "same-2",
    ]
    assert first.migration_report.migrated is True
    assert {
        diagnostic.code for diagnostic in first.migration_report.diagnostics
    } >= {
        "schema_migrated",
        "missing_spec_id",
        "missing_spec_kind",
        "missing_revision",
        "missing_cv_mode",
        "missing_execution_family",
        "missing_output_binding",
        "missing_json_role",
        "missing_node_id",
        "duplicate_node_id",
    }


@pytest.mark.parametrize(
    ("legacy", "load_with_report", "serialize"),
    (
        (
            {"steps": [{"type": "canny", "params": {}}]},
            deserialize_pipeline_spec_with_report,
            serialize_pipeline_spec,
        ),
        (
            {
                "nodes": [
                    {"node_type": "source_image"},
                    {"node_type": "result_output"},
                ],
                "edges": [],
            },
            deserialize_graph_spec_with_report,
            serialize_graph_spec,
        ),
    ),
)
def test_migration_report_survives_canonical_write_read(
    legacy,
    load_with_report,
    serialize,
) -> None:
    migrated = load_with_report(legacy)

    restored = load_with_report(serialize(migrated.spec))

    assert restored.migration_report.to_dict() == (
        migrated.migration_report.to_dict()
    )


def test_strict_readers_require_schema_and_explicit_unique_ids() -> None:
    with pytest.raises(
        PipelineSpecDecodeError,
        match="schema_version_semver is required",
    ):
        deserialize_pipeline_spec_strict(
            {
                "json_role": PIPELINE_JSON_ROLE,
                "cv_mode": "general",
                "steps": [],
            }
        )
    missing_pipeline_id = serialize_pipeline_spec(PipelineSpec())
    missing_pipeline_id["steps"] = [
        {
            "type": "canny",
            "enabled": True,
            "params": {},
        }
    ]
    with pytest.raises(PipelineSpecDecodeError, match="missing id"):
        deserialize_pipeline_spec_strict(missing_pipeline_id)
    duplicate_pipeline_id = serialize_pipeline_spec(PipelineSpec())
    duplicate_pipeline_id["steps"] = [
        {
            "id": "same",
            "type": "canny",
            "enabled": True,
            "params": {},
        },
        {
            "id": "same",
            "type": "preprocess_gamma",
            "enabled": True,
            "params": {},
        },
    ]
    with pytest.raises(PipelineSpecDecodeError, match="Duplicate"):
        deserialize_pipeline_spec_strict(duplicate_pipeline_id)

    with pytest.raises(
        GraphSpecDecodeError,
        match="schema_version_semver is required",
    ):
        deserialize_graph_spec_strict(
            {"json_role": GRAPH_JSON_ROLE, "nodes": [], "edges": []}
        )
    missing_graph_id = serialize_graph_spec(GraphSpec())
    missing_graph_id["nodes"] = [
        {
            "node_type": "source_image",
            "title": "Source",
            "role": "source",
            "enabled": True,
            "params": {},
            "inputs": [],
            "outputs": [],
            "position": [0.0, 0.0],
            "metadata": {},
        }
    ]
    with pytest.raises(GraphSpecDecodeError, match="missing id"):
        deserialize_graph_spec_strict(missing_graph_id)


def test_authoring_identity_is_stable_and_round_trips() -> None:
    pipeline = PipelineSpec(
        revision=CVSpecRevision(semantic=4, layout=0),
    )
    graph = GraphSpec(
        revision=CVSpecRevision(semantic=7, layout=3),
    )

    pipeline_first = serialize_pipeline_spec(pipeline)
    pipeline_second = serialize_pipeline_spec(pipeline)
    graph_first = serialize_graph_spec(graph)
    graph_second = serialize_graph_spec(graph)

    assert pipeline_first["spec_id"] == pipeline.spec_id
    assert pipeline_second["spec_id"] == pipeline.spec_id
    assert pipeline_first["spec_kind"] == "linear_pipeline"
    assert pipeline_first["revision"] == {"semantic": 4, "layout": 0}
    assert deserialize_pipeline_spec_strict(pipeline_first).revision == (
        pipeline.revision
    )

    assert graph_first["spec_id"] == graph.spec_id
    assert graph_second["spec_id"] == graph.spec_id
    assert graph_first["spec_kind"] == "method_graph"
    assert graph_first["revision"] == {"semantic": 7, "layout": 3}
    assert deserialize_graph_spec_strict(graph_first).revision == graph.revision


def test_legacy_authoring_identity_is_content_derived_and_diagnostic() -> None:
    pipeline_payload = {"steps": []}
    graph_payload = {"nodes": [], "edges": []}

    pipeline_first = deserialize_pipeline_spec_with_report(pipeline_payload)
    pipeline_second = deserialize_pipeline_spec(pipeline_payload)
    graph_first = deserialize_graph_spec_with_report(graph_payload)
    graph_second = deserialize_graph_spec(graph_payload)

    assert pipeline_first.spec.spec_id == pipeline_second.spec_id
    assert pipeline_first.spec.spec_id.startswith("legacy-pipeline-")
    assert graph_first.spec.spec_id == graph_second.spec_id
    assert graph_first.spec.spec_id.startswith("legacy-graph-")
    assert {
        item.code for item in pipeline_first.migration_report.diagnostics
    } >= {"missing_spec_id", "missing_spec_kind", "missing_revision"}
    assert {
        item.code for item in graph_first.migration_report.diagnostics
    } >= {"missing_spec_id", "missing_spec_kind", "missing_revision"}


@pytest.mark.parametrize(
    ("payload", "reader", "wrong_kind"),
    [
        (
            lambda: serialize_pipeline_spec(PipelineSpec()),
            deserialize_pipeline_spec,
            "method_graph",
        ),
        (
            lambda: serialize_graph_spec(GraphSpec()),
            deserialize_graph_spec,
            "linear_pipeline",
        ),
    ],
)
def test_readers_fail_closed_on_explicit_spec_kind_mismatch(
    payload,
    reader,
    wrong_kind: str,
) -> None:
    data = payload()
    data["spec_kind"] = wrong_kind

    with pytest.raises((PipelineSpecDecodeError, GraphSpecDecodeError), match="kind"):
        reader(data)


def test_current_graph_serializer_does_not_infer_output_binding() -> None:
    graph = GraphSpec(
        nodes=[
            build_graph_node("result_output", node_id="r1"),
            build_graph_node("result_output", node_id="r2"),
        ],
        output_binding=None,
    )

    payload = serialize_graph_spec(graph)

    assert graph.output_binding is None
    assert payload["output_binding"] == {
        "result_node_id": "",
        "preview_node_id": "",
    }


def test_graph_revision_separates_semantic_and_layout_mutations() -> None:
    graph = GraphSpec(
        nodes=[
            build_graph_node("preprocess_gamma", node_id="gamma"),
            build_graph_node("result_output", node_id="result"),
        ],
        output_binding=GraphOutputBinding(result_node_id="result"),
    )
    original_digest = graph_spec_semantic_digest(graph)

    layout_edit = deepcopy(graph)
    layout_edit.nodes[0].position = (120.0, 80.0)
    assert graph_spec_change_flags(graph, layout_edit) == (False, True)
    assert graph_spec_semantic_digest(layout_edit) == original_digest

    history = MethodFlowHistory()
    history.reset(graph)
    assert history.record(layout_edit, message="move") is True
    assert layout_edit.revision == CVSpecRevision(semantic=0, layout=1)

    semantic_edit = deepcopy(layout_edit)
    semantic_edit.nodes[0].params["gamma"] = 0.75
    assert graph_spec_change_flags(layout_edit, semantic_edit) == (True, False)
    assert history.record(semantic_edit, message="params") is True
    assert semantic_edit.revision == CVSpecRevision(semantic=1, layout=1)

    plan = compile_graph_spec(semantic_edit)
    assert plan.authoring_spec_id == semantic_edit.spec_id
    assert plan.authoring_semantic_revision == 1
    assert plan.authoring_semantic_digest == graph_spec_semantic_digest(
        semantic_edit
    )
    assert plan.catalog_binding.state is CVCatalogBindingState.UNRESOLVED
    assert plan.catalog_binding.identity == ""


def test_method_flow_history_records_typed_transaction_metadata() -> None:
    graph = GraphSpec(
        nodes=[build_graph_node("preprocess_gamma", node_id="gamma")]
    )
    history = MethodFlowHistory()
    history.reset(
        graph,
        message="loaded",
        origin="persistence",
        operation="load_draft",
    )

    initial = history.entries()[0].transaction
    assert initial.origin == "persistence"
    assert initial.operation == "load_draft"
    assert initial.change_kind == "none"
    assert initial.base_revision == graph.revision
    assert initial.result_revision == graph.revision

    layout_edit = deepcopy(graph)
    layout_edit.nodes[0].position = (40.0, 80.0)
    assert history.record(
        layout_edit,
        message="move",
        origin="ui",
        operation="move_nodes",
        transaction_id="tx-layout",
    )

    layout_transaction = history.entries()[-1].transaction
    assert layout_transaction.transaction_id == "tx-layout"
    assert layout_transaction.origin == "ui"
    assert layout_transaction.operation == "move_nodes"
    assert layout_transaction.change_kind == "layout"
    assert layout_transaction.semantic_changed is False
    assert layout_transaction.layout_changed is True
    assert layout_transaction.base_revision == CVSpecRevision()
    assert layout_transaction.result_revision == CVSpecRevision(layout=1)
    assert (
        layout_transaction.base_semantic_digest
        == layout_transaction.result_semantic_digest
    )
    assert layout_transaction.to_dict()["change_kind"] == "layout"

    semantic_edit = deepcopy(layout_edit)
    semantic_edit.nodes[0].params["gamma"] = 0.75
    assert history.record(
        semantic_edit,
        message="params",
        origin="assistant",
        operation="patch_node_params",
    )

    semantic_transaction = history.entries()[-1].transaction
    assert semantic_transaction.origin == "assistant"
    assert semantic_transaction.operation == "patch_node_params"
    assert semantic_transaction.change_kind == "semantic"
    assert semantic_transaction.base_revision == CVSpecRevision(layout=1)
    assert semantic_transaction.result_revision == CVSpecRevision(
        semantic=1,
        layout=1,
    )
    assert (
        semantic_transaction.base_semantic_digest
        != semantic_transaction.result_semantic_digest
    )


def test_method_flow_history_rejects_unversioned_prepared_transition() -> None:
    graph = GraphSpec(
        nodes=[build_graph_node("preprocess_gamma", node_id="gamma")]
    )
    history = MethodFlowHistory()
    history.reset(graph)
    unversioned = deepcopy(graph)
    unversioned.nodes[0].position = (20.0, 40.0)

    with pytest.raises(
        ValueError,
        match="did not advance the layout revision",
    ):
        history.record(
            unversioned,
            message="prepared layout",
            advance_revision=False,
        )


def test_method_flow_history_records_identity_replacement_without_cross_bump() -> None:
    current = GraphSpec(
        revision=CVSpecRevision(semantic=5, layout=4),
        nodes=[build_graph_node("preprocess_gamma", node_id="gamma")],
    )
    replacement = GraphSpec(
        nodes=[build_graph_node("preprocess_gamma", node_id="gamma")]
    )
    history = MethodFlowHistory()
    history.reset(current)

    assert history.record(
        replacement,
        message="replace draft",
        origin="assistant",
        operation="cv.create_graph_draft",
        advance_revision=False,
    )

    transaction = history.entries()[-1].transaction
    assert transaction.identity_changed is True
    assert transaction.change_kind == "identity_replacement"
    assert transaction.base_spec_id == current.spec_id
    assert transaction.result_spec_id == replacement.spec_id
    assert transaction.base_revision == CVSpecRevision(
        semantic=5,
        layout=4,
    )
    assert transaction.result_revision == CVSpecRevision()
    assert replacement.revision == CVSpecRevision()


def test_history_restore_advances_revision_instead_of_rewinding() -> None:
    current = GraphSpec(
        revision=CVSpecRevision(semantic=5, layout=4),
        nodes=[build_graph_node("preprocess_gamma", node_id="gamma")],
    )
    older_snapshot = deepcopy(current)
    older_snapshot.revision = CVSpecRevision(semantic=1, layout=1)
    older_snapshot.nodes[0].params["gamma"] = 0.5

    assert advance_graph_spec_revision(current, older_snapshot) == (True, False)
    assert older_snapshot.revision == CVSpecRevision(semantic=6, layout=4)

    history = MethodFlowHistory()
    history.reset(current)
    stale_authored = deepcopy(older_snapshot)
    stale_authored.revision = CVSpecRevision(semantic=1, layout=1)
    stale_authored.nodes[0].params["gamma"] = 0.25
    assert history.record(stale_authored, message="stale edit") is True
    assert stale_authored.revision == CVSpecRevision(semantic=6, layout=4)


def test_history_cursor_sync_preserves_restored_high_water_base_revision() -> None:
    initial = GraphSpec(
        revision=CVSpecRevision(semantic=5, layout=4),
        nodes=[build_graph_node("preprocess_gamma", node_id="gamma")],
    )
    history = MethodFlowHistory()
    history.reset(initial)
    edited = deepcopy(initial)
    edited.nodes[0].params["gamma"] = 0.75
    assert history.record(edited, message="edit")
    assert edited.revision == CVSpecRevision(semantic=6, layout=4)

    restored = history.undo()
    assert restored is not None
    assert advance_graph_spec_revision(edited, restored) == (True, False)
    assert restored.revision == CVSpecRevision(semantic=7, layout=4)
    history.synchronize_current_snapshot(restored)

    next_edit = deepcopy(restored)
    next_edit.nodes[0].params["gamma"] = 0.5
    assert history.record(next_edit, message="edit after undo")
    transaction = history.entries()[-1].transaction
    assert transaction.base_revision == CVSpecRevision(
        semantic=7,
        layout=4,
    )
    assert transaction.result_revision == CVSpecRevision(
        semantic=8,
        layout=4,
    )


def test_format_version_is_not_execution_semantics() -> None:
    pipeline = PipelineSpec()
    pipeline_other_format = deepcopy(pipeline)
    pipeline_other_format.version += 1
    assert pipeline_spec_semantic_digest(pipeline) == (
        pipeline_spec_semantic_digest(pipeline_other_format)
    )

    graph = GraphSpec()
    graph_other_format = deepcopy(graph)
    graph_other_format.version += 1
    assert graph_spec_change_flags(graph, graph_other_format) == (False, False)


def test_linear_arbitrary_spatial_metadata_is_not_execution_semantics() -> None:
    baseline = PipelineSpec(cv_mode="industrial")
    calibrated = deepcopy(baseline)
    calibrated.metadata["spatial_contract"] = {
        "units": "mm",
        "mm_per_pixel": 0.1,
    }

    assert pipeline_spec_semantic_digest(baseline) == (
        pipeline_spec_semantic_digest(calibrated)
    )


def test_graph_legacy_metadata_mode_and_family_migrate_to_typed_fields() -> None:
    result = deserialize_graph_spec_with_report(
        {
            "version": 1,
            "nodes": [],
            "edges": [],
            "metadata": {
                "cv_mode": "industrial",
                "execution_family": "temporal",
                "graph_id": "legacy",
            },
        }
    )

    assert result.spec.cv_mode.value == "industrial"
    assert result.spec.execution_family == "temporal"
    assert result.spec.metadata["graph_id"] == "legacy"
    assert "cv_mode" not in result.spec.metadata
    assert "execution_family" not in result.spec.metadata
    assert {
        diagnostic.code for diagnostic in result.migration_report.diagnostics
    } >= {
        "legacy_metadata_cv_mode",
        "legacy_metadata_execution_family",
    }
    payload = serialize_graph_spec(result.spec)
    assert payload["cv_mode"] == "industrial"
    assert payload["execution_family"] == "temporal"
    assert "cv_mode" not in payload["metadata"]
    assert "execution_family" not in payload["metadata"]


def test_graph_output_binding_round_trips_and_legacy_payload_infers_it() -> None:
    graph = GraphSpec(
        nodes=[
            build_graph_node("source_image", node_id="source"),
            build_graph_node("result_output", node_id="result"),
            build_graph_node("preview_output", node_id="preview"),
        ],
        output_binding=GraphOutputBinding(
            result_node_id="result",
            preview_node_id="preview",
        ),
    )

    payload = serialize_graph_spec(graph)
    restored = deserialize_graph_spec_strict(payload)

    assert payload["output_binding"] == {
        "result_node_id": "result",
        "preview_node_id": "preview",
    }
    assert restored.output_binding == graph.output_binding

    payload.pop("output_binding")
    payload["schema_version_semver"] = "0.2.0"
    migrated = deserialize_graph_spec_with_report(payload)
    assert migrated.spec.output_binding == graph.output_binding
    assert "missing_output_binding" in {
        diagnostic.code
        for diagnostic in migrated.migration_report.diagnostics
    }


def test_tolerant_readers_reject_malformed_current_schema() -> None:
    pipeline_payload = serialize_pipeline_spec(PipelineSpec())
    pipeline_payload.pop("spec_id")
    with pytest.raises(PipelineSpecDecodeError, match="spec_id"):
        deserialize_pipeline_spec_with_report(pipeline_payload)

    graph_payload = serialize_graph_spec(GraphSpec())
    graph_payload.pop("output_binding")
    with pytest.raises(GraphSpecDecodeError, match="output_binding"):
        deserialize_graph_spec_with_report(graph_payload)


def test_tolerant_pipeline_reader_rejects_foreign_contract() -> None:
    payload = serialize_pipeline_spec(PipelineSpec())
    payload["json_role"] = "foreign_pipeline"
    with pytest.raises(PipelineSpecDecodeError, match="json_role"):
        deserialize_pipeline_spec_with_report(payload)

    payload = serialize_pipeline_spec(PipelineSpec())
    payload["producer"] = "Foreign"
    with pytest.raises(PipelineSpecDecodeError, match="producer"):
        deserialize_pipeline_spec_with_report(payload)


def test_tolerant_readers_reject_unknown_numeric_legacy_versions() -> None:
    with pytest.raises(PipelineSpecDecodeError, match="legacy format version"):
        deserialize_pipeline_spec_with_report(
            {"version": 999, "steps": []}
        )
    with pytest.raises(GraphSpecDecodeError, match="legacy format version"):
        deserialize_graph_spec_with_report(
            {"version": 999, "nodes": [], "edges": []}
        )


def test_tolerant_graph_reader_migrates_supported_0_1_schema() -> None:
    payload = serialize_graph_spec(
        GraphSpec(
            nodes=[
                build_graph_node("source_image", node_id="source"),
                build_graph_node("result_output", node_id="result"),
            ]
        )
    )
    payload["schema_version_semver"] = "0.1.0"
    payload["metadata"].update(
        {
            "cv_mode": payload.pop("cv_mode"),
            "execution_family": payload.pop("execution_family"),
        }
    )
    payload.pop("output_binding")

    migrated = deserialize_graph_spec_with_report(payload)

    assert migrated.migration_report.schema_version_from == "0.1.0"
    assert migrated.migration_report.schema_version_to == GRAPH_SCHEMA_VERSION
    assert {
        diagnostic.code
        for diagnostic in migrated.migration_report.diagnostics
    } >= {
        "schema_migrated",
        "legacy_metadata_cv_mode",
        "legacy_metadata_execution_family",
        "missing_output_binding",
    }
    assert (
        serialize_graph_spec(migrated.spec)["schema_version_semver"]
        == GRAPH_SCHEMA_VERSION
    )
    with pytest.raises(GraphSpecDecodeError, match="unsupported"):
        deserialize_graph_spec_strict(payload)


@pytest.mark.parametrize(
    ("field_name", "invalid_value"),
    [
        ("cv_mode", "unknown-domain"),
        ("execution_family", "batch"),
    ],
)
def test_graph_readers_reject_unknown_typed_mode_or_family(
    field_name: str,
    invalid_value: str,
) -> None:
    payload = serialize_graph_spec(GraphSpec())
    payload[field_name] = invalid_value

    with pytest.raises(GraphSpecDecodeError, match="Unknown"):
        deserialize_graph_spec(payload)
    with pytest.raises(GraphSpecDecodeError, match="Unknown"):
        deserialize_graph_spec_strict(payload)


@pytest.mark.parametrize(
    ("reader", "payload", "error_type"),
    [
        (
            deserialize_pipeline_spec,
            {
                "json_role": PIPELINE_JSON_ROLE,
                "schema_version_semver": "9.0.0",
                "cv_mode": "general",
                "steps": [],
            },
            PipelineSpecDecodeError,
        ),
        (
            deserialize_graph_spec,
            {
                "json_role": GRAPH_JSON_ROLE,
                "schema_version_semver": "9.0.0",
                "nodes": [],
                "edges": [],
            },
            GraphSpecDecodeError,
        ),
    ],
)
def test_tolerant_readers_fail_closed_for_future_schema(
    reader,
    payload,
    error_type,
) -> None:
    with pytest.raises(error_type, match="unsupported"):
        reader(payload)


def test_strict_readers_reject_unknown_fields_and_legacy_params() -> None:
    pipeline_payload = serialize_pipeline_spec(
        PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
    )
    pipeline_payload["unexpected"] = True
    with pytest.raises(PipelineSpecDecodeError, match="unknown fields"):
        deserialize_pipeline_spec_strict(pipeline_payload)

    pipeline_payload = serialize_pipeline_spec(
        PipelineSpec(steps=[StepSpec(id="edges", type="canny")])
    )
    pipeline_payload["steps"][0]["params"]["simple_cut"] = True
    with pytest.raises(PipelineSpecDecodeError, match="legacy params"):
        deserialize_pipeline_spec_strict(pipeline_payload)

    graph_payload = serialize_graph_spec(
        GraphSpec(nodes=[build_graph_node("source_image", node_id="source")])
    )
    graph_payload["nodes"][0]["unexpected"] = True
    with pytest.raises(GraphSpecDecodeError, match="unknown fields"):
        deserialize_graph_spec_strict(graph_payload)
