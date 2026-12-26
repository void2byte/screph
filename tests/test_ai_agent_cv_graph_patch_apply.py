from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from ai_agent import (
    AIAgentRuntime,
    ActionRequest,
    AgentContextSnapshot,
)
from ai_agent.contracts import ActionStatus

from tests.agent_test_doubles import (
    NoopAgentHistoryStore,
    apply_previewed_action,
)
from tests.settings_test_double import MutableSettingsTestDouble


class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None) -> None:
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _GraphDraftPipelineEditor:
    def __init__(self) -> None:
        self._graph_spec = self._build_graph_spec()
        self._authority_generation = 0
        self.mutation_operations = []

    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
        from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            GraphOutputBinding,
            GraphSpec,
        )

        source = build_graph_node("source_image")
        sink = build_graph_node("result_output")
        spec = GraphSpec(
            nodes=[source, sink],
            edges=[],
            output_binding=GraphOutputBinding(result_node_id=sink.id),
        )
        connect_graph_nodes(
            spec,
            source_node_id=source.id,
            source_port_key="image",
            target_node_id=sink.id,
            target_port_key="image",
        )
        return spec

    def get_graph_spec(self):
        return self._graph_spec

    def set_graph_spec(self, spec):
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            GraphOutputBinding,
            GraphSpec,
        )

        self._graph_spec = spec or GraphSpec()

    def get_graph_authority_generation(self):
        return self._authority_generation

    def apply_graph_spec_transition(
        self,
        spec,
        *,
        expected_spec_id,
        expected_revision,
        expected_semantic_digest,
        mutation_operation="",
        mutation_identity_policy="preserve",
        expected_authority_generation=None,
    ):
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            advance_graph_spec_revision,
            graph_spec_semantic_digest,
        )

        current = self._graph_spec
        revision = (
            expected_revision.to_dict()
            if hasattr(expected_revision, "to_dict")
            else dict(expected_revision)
        )
        if current.spec_id != expected_spec_id:
            raise RuntimeError("identity changed")
        if current.revision.to_dict() != revision:
            raise RuntimeError("revision changed")
        if graph_spec_semantic_digest(current) != expected_semantic_digest:
            raise RuntimeError("digest changed")
        if (
            expected_authority_generation is not None
            and self._authority_generation != expected_authority_generation
        ):
            raise RuntimeError("authority generation changed")
        identity_changed = current.spec_id != spec.spec_id
        if mutation_identity_policy == "replace" and not identity_changed:
            raise RuntimeError("identity replacement required")
        if mutation_identity_policy == "preserve" and identity_changed:
            raise RuntimeError("identity preservation required")
        if not identity_changed:
            advance_graph_spec_revision(current, spec)
        self.mutation_operations.append(str(mutation_operation or ""))
        self._graph_spec = spec
        self._authority_generation += 1


class _DisconnectedGraphPipelineEditor(_GraphDraftPipelineEditor):
    def __init__(self) -> None:
        super().__init__()

    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            GraphOutputBinding,
            GraphSpec,
        )

        source = build_graph_node("source_image")
        sink = build_graph_node("result_output")
        return GraphSpec(
            nodes=[source, sink],
            edges=[],
            output_binding=GraphOutputBinding(result_node_id=sink.id),
        )

    def get_graph_spec(self):
        return self._graph_spec

    def set_graph_spec(self, spec):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        self._graph_spec = spec or GraphSpec()


class _GuardedGraphPipelineEditor(_GraphDraftPipelineEditor):
    def __init__(self) -> None:
        super().__init__()
        self.mutation_operations = []

    def apply_graph_spec_transition(
        self,
        spec,
        *,
        expected_spec_id,
        expected_revision,
        expected_semantic_digest,
        mutation_operation="",
        mutation_identity_policy="preserve",
        expected_authority_generation=None,
    ):
        from screen_selector.cv.pipeline.method_graph_ui.models import (
            advance_graph_spec_revision,
            graph_spec_semantic_digest,
        )

        current = self._graph_spec
        revision = (
            expected_revision.to_dict()
            if hasattr(expected_revision, "to_dict")
            else dict(expected_revision)
        )
        if current.spec_id != expected_spec_id:
            raise RuntimeError("identity changed")
        if current.revision.to_dict() != revision:
            raise RuntimeError("revision changed")
        if graph_spec_semantic_digest(current) != expected_semantic_digest:
            raise RuntimeError("digest changed")
        if (
            expected_authority_generation is not None
            and self._authority_generation
            != int(expected_authority_generation)
        ):
            raise RuntimeError("authority generation changed")
        identity_changed = current.spec_id != spec.spec_id
        if mutation_identity_policy == "replace" and not identity_changed:
            raise RuntimeError("identity replacement required")
        if mutation_identity_policy == "preserve" and identity_changed:
            raise RuntimeError("identity preservation required")
        self.mutation_operations.append(str(mutation_operation or ""))
        if not identity_changed:
            advance_graph_spec_revision(current, spec)
        self._graph_spec = spec
        self._authority_generation += 1


class _RepairableGraphPipelineEditor(_GraphDraftPipelineEditor):
    def __init__(self) -> None:
        super().__init__()

    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeRole
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphNodeSpec
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        return GraphSpec(
            nodes=[
                GraphNodeSpec(
                    id="node_orphan",
                    node_type="canny",
                    title="Canny",
                    role=GraphNodeRole.METHOD,
                ),
            ],
            edges=[],
        )

    def get_graph_spec(self):
        return self._graph_spec

    def set_graph_spec(self, spec):
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        self._graph_spec = spec or GraphSpec()


def _runtime_with_panel(editor) -> tuple[AIAgentRuntime, object]:
    panel = SimpleNamespace(pipeline_editor=editor)
    runtime = AIAgentRuntime(
        settings_manager=_SettingsManager(),
        history_store=NoopAgentHistoryStore(),
    )
    runtime.attach("cv", panel)
    return runtime, panel


def test_agent_catalog_lists_every_graph_and_pipeline_key():
    from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_authoring_catalog
    from screen_selector.cv.pipeline.registry import get_step_definitions_from_registry

    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    panel.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    result = runtime.apply_action(ActionRequest("cv.list_available_methods", {}))
    assert result.status is ActionStatus.APPLIED, result.message
    assert result.output_payload["graph_node_types"] == list(get_graph_node_authoring_catalog())
    assert result.output_payload["temporal_node_types"] == list(get_graph_node_authoring_catalog(execution_family="temporal"))
    assert result.output_payload["pipeline_step_types"] == list(get_step_definitions_from_registry())


def test_graph_patch_resolves_keys_and_titles_before_search_aliases():
    runtime, _ = _runtime_with_panel(_GraphDraftPipelineEditor())
    result = runtime.preview_action(ActionRequest("cv.patch_graph_spec", {"operations": [
        {"op": "add_node", "node_type": token}
        for token in ("extract_contours", "find_contours", "Gamma")
    ]}))
    assert result.status is ActionStatus.PREVIEW, result.message
    assert [op["node_type"] for op in result.preview_payload["operations_normalized"]] == [
        "extract_contours", "find_contours", "preprocess_gamma",
    ]


def test_source_and_localized_titles_beat_shared_aliases_after_language_change(qapp):
    from pathlib import Path
    from PySide6.QtCore import QTranslator
    from ai_agent.adapters.cv import _operation_type_matches, _graph_node_aliases
    from screen_selector.cv.pipeline.method_graph_ui.catalog import get_graph_node_authoring_catalog

    original = get_graph_node_authoring_catalog()["preprocess_gamma"].title
    for locale in ("ru_RU", "zh_CN"):
        translator = QTranslator()
        assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
        assert qapp.installTranslator(translator)
        try:
            title = translator.translate("CVOperationNames", "Gamma")
            assert title and title != "Gamma"
            catalog = get_graph_node_authoring_catalog()
            assert catalog["preprocess_gamma"].title == title
            for token in ("Gamma", title, "preprocess_gamma"):
                assert _operation_type_matches(token, catalog, _graph_node_aliases) == ["preprocess_gamma"]
        finally:
            qapp.removeTranslator(translator)
    assert get_graph_node_authoring_catalog()["preprocess_gamma"].title == original


def test_graph_patch_reports_ambiguous_search_alias_without_picking_a_node():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    result = runtime.preview_action(ActionRequest("cv.patch_graph_spec", {"operations": [
        {"op": "add_node", "node_type": "compare"},
    ]}))
    assert result.error_code == "agent.cv.graph_node_type_ambiguous"
    assert {"condition_mask", "condition_contours"} <= set(result.output_payload["candidate_node_types"])
    assert len(panel.pipeline_editor.get_graph_spec().nodes) == 2


@pytest.mark.parametrize("kind,branch", [("image", "preprocess_gamma"), ("mask", "canny")])
def test_graph_patch_connects_three_branches_to_one_merge_input(kind, branch):
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    panel.execution_context = SimpleNamespace(method_catalog_mode="general", method_catalog_submode="default")
    merge_type, port = f"merge_{kind}", f"{kind}s"
    description = runtime.apply_action(ActionRequest("cv.describe_operation", {
        "category": "node", "key": merge_type,
    }))
    assert description.status is ActionStatus.APPLIED, description.message
    inputs = description.output_payload["inputs"]
    assert [(p["key"], p["kind"], p["multi_input"]) for p in inputs] == [(port, kind, True)]

    def connect(source, output, target, input_key):
        return {"op": "connect", "source_node_id": source, "source_port_key": output,
                "target_node_id": target, "target_port_key": input_key}

    operations = [{"op": "add_node", "node_type": merge_type, "as": "merge"}]
    for alias in ("first", "second", "third"):
        operations.extend([
            {"op": "add_node", "node_type": branch, "as": alias},
            connect("source_image", "image", f"${alias}", "image"),
            connect(f"${alias}", kind, "$merge", port),
        ])
    operations.append(connect("$merge", kind, "result_output", kind))
    result = apply_previewed_action(
        runtime, ActionRequest("cv.patch_graph_spec", {"operations": operations}, confirmed=True),
    )
    assert result.status is ActionStatus.APPLIED, result.message
    inspected = runtime.apply_action(ActionRequest("cv.inspect_graph", {}))
    assert inspected.status is ActionStatus.APPLIED, inspected.message
    graph = inspected.output_payload
    assert graph["validation"]["compatible"], graph["validation"]["issues"]
    merge = next(node for node in graph["nodes"] if node["node_type"] == merge_type)
    assert merge["inputs"][0]["multi_input"]
    assert {edge["source_node_id"] for edge in graph["edges"]
            if edge["target_node_id"] == merge["id"] and edge["target_port_key"] == port} == {
        node["id"] for node in graph["nodes"] if node["node_type"] == branch
    }


def test_agent_can_configure_a_graph_condition_and_change_one_field():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    operations = [
        {"op": "add_node", "node_type": "threshold_mask", "as": "threshold"},
        {"op": "add_node", "node_type": "condition_mask", "as": "area",
         "params": {"threshold": 4.5, "operator": "gt"}},
        {"op": "connect", "source_node_id": "source_image", "source_port_key": "image",
         "target_node_id": "$threshold", "target_port_key": "image"},
        {"op": "connect", "source_node_id": "$threshold", "source_port_key": "mask",
         "target_node_id": "$area", "target_port_key": "mask"},
        {"op": "connect", "source_node_id": "$area", "source_port_key": "values",
         "target_node_id": "result_output", "target_port_key": "values"},
    ]
    result = apply_previewed_action(runtime, ActionRequest("cv.patch_graph_spec", {"operations": operations}))
    assert result.status is ActionStatus.APPLIED, result.message

    def area():
        return next(n for n in panel.pipeline_editor.get_graph_spec().nodes if n.node_type == "condition_mask")

    def update(value):
        return ActionRequest("cv.patch_graph_spec", {"operations": [
            {"op": "update_node", "node_id": area().id, "params": {"threshold": value}}]})

    assert area().params == {"threshold": 4.5, "operator": "gt"}
    assert apply_previewed_action(runtime, update(6)).status is ActionStatus.APPLIED
    assert runtime.preview_action(update(101)).error_code == "agent.cv.graph_patch_node_params_invalid"
    assert area().params == {"threshold": 6, "operator": "gt"}


def test_cv_adapter_patch_graph_spec_preview():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={"operations": [{"op": "add_node", "node_type": "canny"}]},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    payload = result.preview_payload
    assert payload["context_summary"]["operations_count"] == 1
    assert payload["context_summary"]["nodes_after"] == 3
    assert payload["structural_diff"]["changed"] is True
    assert "canny" in payload["structural_diff"]["added_node_types"]


def test_cv_adapter_graph_catalog_respects_authored_cv_mode():
    # General offers most domain operations; emit_result keeps a separate contract per domain.
    industrial_editor = _DisconnectedGraphPipelineEditor()
    industrial_editor.get_graph_spec().cv_mode = "industrial"
    runtime, _panel = _runtime_with_panel(industrial_editor)

    industrial = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "add_node", "node_type": "emit_result"}
                ]
            },
        )
    )

    assert industrial.status is ActionStatus.PREVIEW
    assert (
        industrial.preview_payload["operations_normalized"][0]["node_type"]
        == "emit_result"
    )

    general_runtime, _general_panel = _runtime_with_panel(
        _DisconnectedGraphPipelineEditor()
    )
    general = general_runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "add_node", "node_type": "emit_result"}
                ]
            },
        )
    )

    assert general.status is ActionStatus.FAILED
    assert general.error_code == "agent.cv.graph_patch_unknown_node"


def test_cv_adapter_patch_graph_spec_apply_and_revert():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source_node_id = panel.pipeline_editor.get_graph_spec().nodes[0].id

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "update_node", "node_id": source_node_id, "title": "Assistant Input"}
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["revert_token"]["kind"] == "cv.patch_graph_spec"
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    assert source.title == "Assistant Input"

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    reverted_source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    assert reverted_source.title == "Входное изображение"


def test_cv_graph_preview_and_revert_carry_authority_generation():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = panel.pipeline_editor.get_graph_spec().nodes[0]
    request = ActionRequest(
        kind="cv.patch_graph_spec",
        input_payload={
            "operations": [
                {
                    "op": "update_node",
                    "node_id": source.id,
                    "title": "Generation guarded",
                }
            ]
        },
    )

    preview = runtime.preview_action(request)
    assert preview.preview_payload[
        "previous_graph_authority_generation"
    ] == 0
    applied = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["revert_token"][
        "applied_graph_authority_generation"
    ] == 1


def test_cv_adapter_guarded_revert_rejects_later_graph_edit():
    runtime, panel = _runtime_with_panel(_GuardedGraphPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    applied = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "update_node",
                        "node_id": source.id,
                        "title": "Assistant Input",
                    }
                ]
            },
            confirmed=True,
        )
    )
    assert applied.status is ActionStatus.APPLIED
    assert panel.pipeline_editor.mutation_operations == [
        "cv.patch_graph_spec"
    ]

    current_source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    current_source.enabled = False

    reverted = runtime.revert_action(
        applied.output_payload["revert_token"]
    )

    assert reverted.status is ActionStatus.FAILED
    assert reverted.error_code == "agent.cv.graph_spec_revert_failed"
    assert current_source.enabled is False


def test_cv_adapter_patch_graph_spec_apply_blocks_invalid_graph():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "disconnect_edge",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    },
                    {"op": "add_node", "node_type": "canny", "as": "canny"},
                    {
                        "op": "connect",
                        "source_node_id": "$canny",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    },
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.graph_apply_blocked_by_validation"


def test_cv_adapter_patch_graph_spec_connect_apply_and_revert():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    nodes = panel.pipeline_editor.get_graph_spec().nodes

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "connect",
                        "source_node_id": nodes[0].id,
                        "source_port_key": "image",
                        "target_node_id": nodes[1].id,
                        "target_port_key": "image",
                    }
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["operations_normalized"][0]["op"] == "connect"
    assert len(panel.pipeline_editor.get_graph_spec().edges) == 1

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert panel.pipeline_editor.get_graph_spec().edges == []


def test_cv_adapter_patch_graph_spec_resolves_connect_node_types():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    nodes = panel.pipeline_editor.get_graph_spec().nodes

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "connect",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    }
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    operation = result.output_payload["operations_normalized"][0]
    assert operation["source_node_id"] == nodes[0].id
    assert operation["target_node_id"] == nodes[1].id
    assert len(panel.pipeline_editor.get_graph_spec().edges) == 1


def test_cv_adapter_patch_graph_spec_resolves_update_node_title():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "update_node", "node_id": "Входное изображение", "title": "Assistant Input"}
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    assert source.title == "Assistant Input"


def test_cv_adapter_patch_graph_spec_rejects_ambiguous_node_reference():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    duplicate = deepcopy(panel.pipeline_editor.get_graph_spec().nodes[0])
    duplicate.id = "duplicate_source"
    panel.pipeline_editor.get_graph_spec().nodes.append(duplicate)

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "update_node", "node_id": "source_image", "title": "Ambiguous"}
                ]
            },
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.graph_patch_node_reference_ambiguous"


def test_cv_adapter_patch_graph_spec_disconnect_apply_and_revert():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    edge_id = panel.pipeline_editor.get_graph_spec().edges[0].id

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={"operations": [{"op": "disconnect_edge", "edge_id": edge_id}]},
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["operations_normalized"][0]["op"] == "disconnect_edge"
    assert preview.preview_payload["structural_diff"]["edge_count_delta"] == -1

    applied = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={"operations": [{"op": "disconnect_edge", "edge_id": edge_id}]},
            confirmed=True,
        )
    )

    assert applied.status is ActionStatus.APPLIED
    assert panel.pipeline_editor.get_graph_spec().edges == []

    reverted = runtime.revert_action(applied.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert len(panel.pipeline_editor.get_graph_spec().edges) == 1


def test_cv_adapter_patch_graph_spec_disconnect_resolves_endpoints():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    edge_id = panel.pipeline_editor.get_graph_spec().edges[0].id

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "disconnect_edge",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    }
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["operations_normalized"][0] == {
        "op": "disconnect_edge",
        "edge_id": edge_id,
    }
    assert panel.pipeline_editor.get_graph_spec().edges == []


def test_cv_adapter_patch_graph_spec_disconnect_reports_missing_edge():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "disconnect_edge",
                        "source_node_id": "source_image",
                        "source_port_key": "mask",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    }
                ]
            },
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.graph_patch_edge_reference_missing"


def test_cv_adapter_patch_graph_spec_inserts_node_between_endpoints():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "insert_node",
                        "node_type": "canny",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    }
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    graph_spec = panel.pipeline_editor.get_graph_spec()
    assert {node.node_type for node in graph_spec.nodes} == {
        "source_image",
        "result_output",
        "canny",
    }
    assert len(graph_spec.edges) == 2
    operation = result.output_payload["operations_normalized"][0]
    assert operation["op"] == "insert_node"
    assert len(operation["edge_ids"]) == 2

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert len(panel.pipeline_editor.get_graph_spec().nodes) == 2
    assert len(panel.pipeline_editor.get_graph_spec().edges) == 1


def test_cv_adapter_patch_graph_spec_updates_typed_node_params():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    insert = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "insert_node",
                        "node_type": "canny",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    }
                ]
            },
            confirmed=True,
        )
    )
    assert insert.status is ActionStatus.APPLIED

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "update_node",
                        "node_id": "canny",
                        "params": {"t1": "40", "threshold2": 90},
                    }
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    canny = next(
        node for node in panel.pipeline_editor.get_graph_spec().nodes if node.node_type == "canny"
    )
    assert canny.params["threshold1"] == 40
    assert canny.params["threshold2"] == 90
    assert result.output_payload["operations_normalized"][0]["params"]["threshold1"] == 40


def test_cv_adapter_patch_graph_spec_rejects_unknown_node_param():
    runtime, _panel = _runtime_with_panel(_RepairableGraphPipelineEditor())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "update_node", "node_id": "canny", "params": {"unknown": 1}}
                ]
            },
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.graph_patch_node_params_unknown"


def test_cv_adapter_patch_graph_spec_removes_single_node_and_reconnects():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    inserted = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "insert_node",
                        "node_type": "canny",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    }
                ]
            },
            confirmed=True,
        )
    )
    assert inserted.status is ActionStatus.APPLIED

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "remove_node", "node_id": "canny", "reconnect": True}
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    graph_spec = panel.pipeline_editor.get_graph_spec()
    assert {node.node_type for node in graph_spec.nodes} == {
        "source_image",
        "result_output",
    }
    assert len(graph_spec.edges) == 1
    operation = result.output_payload["operations_normalized"][0]
    assert operation["reconnect"] is True
    assert operation["reconnected_edge_id"]

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert any(node.node_type == "canny" for node in panel.pipeline_editor.get_graph_spec().nodes)


def test_cv_adapter_patch_graph_spec_moves_single_node():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "move_node", "node_id": "source_image", "position": [120, 80]}
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    assert source.position == (120.0, 80.0)
    operation = result.output_payload["operations_normalized"][0]
    assert operation["position"] == [120.0, 80.0]

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    reverted_source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    assert reverted_source.position != (120.0, 80.0)


def test_cv_adapter_patch_graph_spec_auto_layouts_graph():
    from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
    from screen_selector.cv.pipeline.method_graph_ui.models import new_graph_edge

    editor = _DisconnectedGraphPipelineEditor()
    graph = editor.get_graph_spec()
    source, sink = graph.nodes
    left, right = (build_graph_node("threshold_mask") for _ in range(2))
    combine = build_graph_node("mask_combine")
    graph.nodes.extend([left, right, combine])
    graph.edges = [
        new_graph_edge(source.id, "image", left.id, "image"),
        new_graph_edge(source.id, "image", right.id, "image"),
        new_graph_edge(left.id, "mask", combine.id, "mask_a"),
        new_graph_edge(right.id, "mask", combine.id, "mask_b"),
        new_graph_edge(combine.id, "mask", sink.id, "mask"),
    ]
    source.position = (50.0, 60.0)
    source.metadata["locked"] = True
    runtime, panel = _runtime_with_panel(editor)

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={"operations": [{"op": "auto_layout"}]},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    graph_spec = panel.pipeline_editor.get_graph_spec()
    positions = {node.id: node.position for node in graph_spec.nodes}
    assert positions[source.id] == (50.0, 60.0)
    assert positions[left.id][0] == positions[right.id][0]
    assert abs(positions[left.id][1] - positions[right.id][1]) >= 180
    for edge in graph_spec.edges:
        assert positions[edge.source_node_id][0] < positions[edge.target_node_id][0]
    operation = result.output_payload["operations_normalized"][0]
    assert operation["op"] == "auto_layout"
    assert operation["positions"] == {key: list(point) for key, point in positions.items() if key != source.id}
    assert result.output_payload["structural_diff"]["changed"] is True


def test_cv_adapter_patch_graph_spec_batch_references_created_node_by_alias():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "add_node",
                        "node_type": "preprocess_gaussian_blur",
                        "as": "blur",
                    },
                    {
                        "op": "update_node",
                        "node_id": "$blur",
                        "params": {"kernel": 5},
                    },
                    {
                        "op": "connect",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "$blur",
                        "target_port_key": "image",
                    },
                    {
                        "op": "connect",
                        "source_node_id": "$blur",
                        "source_port_key": "image",
                        "target_node_id": "result_output",
                        "target_port_key": "image",
                    },
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    graph_spec = panel.pipeline_editor.get_graph_spec()
    blur = next(
        node for node in graph_spec.nodes if node.node_type == "preprocess_gaussian_blur"
    )
    assert blur.params["kernel"] == 5
    assert len(graph_spec.edges) == 2
    assert result.output_payload["operations_normalized"][0]["as"] == "blur"


def test_cv_adapter_patch_graph_spec_exposes_operation_digest():
    runtime, _panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "add_node",
                        "node_type": "preprocess_gaussian_blur",
                        "as": "blur",
                    },
                    {
                        "op": "connect",
                        "source_node_id": "source_image",
                        "source_port_key": "image",
                        "target_node_id": "$blur",
                        "target_port_key": "image",
                    },
                ]
            },
        )
    )

    assert result.status is ActionStatus.PREVIEW
    digest = result.preview_payload["operation_digest"]
    assert [item["op"] for item in digest] == ["add_node", "connect"]
    assert digest[0]["as"] == "blur"
    assert digest[1]["edge_id"]


def test_cv_adapter_patch_graph_spec_rejects_missing_batch_alias():
    runtime, _panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {"op": "move_node", "node_id": "$missing", "position": [10, 20]}
                ]
            },
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.graph_patch_batch_alias_missing"


def test_cv_graph_spec_apply_requires_preview_token_and_does_not_mutate():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    before_title = source.title

    result = runtime.apply_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "update_node",
                        "node_id": source.id,
                        "title": "Unpreviewed title",
                    }
                ]
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.preview_token_required"
    assert source.title == before_title


def test_cv_graph_spec_apply_uses_exact_one_time_preview_snapshot():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    request = ActionRequest(
        kind="cv.patch_graph_spec",
        input_payload={
            "operations": [
                {
                    "op": "update_node",
                    "node_id": source.id,
                    "title": "Previewed title",
                }
            ]
        },
    )

    preview = runtime.preview_action(request)
    assert preview.preview_token.startswith("cvpt_")
    expected_spec_payload = deepcopy(
        preview.preview_payload["patched_graph_spec"]
    )
    runtime.attach("cv", panel)
    preview.preview_payload["patched_graph_spec"]["nodes"][0]["title"] = (
        "Client-side tamper"
    )

    applied = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload[
        "applied_preview_token_digest"
    ].startswith("sha256:")
    assert preview.preview_token not in str(applied.output_payload)
    assert next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.id == source.id
    ).title == "Previewed title"
    from screen_selector.cv.pipeline.method_graph_ui.models import (
        deserialize_graph_spec,
        graph_spec_semantic_digest,
    )

    assert graph_spec_semantic_digest(
        panel.pipeline_editor.get_graph_spec()
    ) == graph_spec_semantic_digest(
        deserialize_graph_spec(expected_spec_payload)
    )

    reused = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert reused.status is ActionStatus.BLOCKED
    assert reused.error_code == "agent.cv.preview_token_invalid"


def test_cv_graph_preview_token_rejects_changed_request_without_consuming_token():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    request = ActionRequest(
        kind="cv.patch_graph_spec",
        input_payload={
            "operations": [
                {
                    "op": "update_node",
                    "node_id": source.id,
                    "title": "Approved title",
                }
            ]
        },
    )
    preview = runtime.preview_action(request)

    mismatch = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload={
                "operations": [
                    {
                        "op": "update_node",
                        "node_id": source.id,
                        "title": "Different title",
                    }
                ]
            },
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert mismatch.status is ActionStatus.BLOCKED
    assert (
        mismatch.error_code
        == "agent.cv.preview_token_request_mismatch"
    )

    applied = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert applied.status is ActionStatus.APPLIED


def test_cv_graph_preview_token_is_bound_to_assistant_context():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    input_payload = {
        "operations": [
            {
                "op": "update_node",
                "node_id": source.id,
                "title": "Context-bound title",
            }
        ]
    }
    context_a = AgentContextSnapshot(
        source="cv",
        competence="cv",
        subject_type="cv_panel",
        subject_id="panel-a",
        project_path="project-a.screph",
        session_id="session-a",
        metadata={"context_revision": "revision-a"},
    )
    context_b = AgentContextSnapshot(
        source="cv",
        competence="cv",
        subject_type="cv_panel",
        subject_id="panel-b",
        project_path="project-b.screph",
        session_id="session-b",
        metadata={"context_revision": "revision-b"},
    )
    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload=input_payload,
            context=context_a,
        )
    )

    mismatch = runtime.apply_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload=input_payload,
            context=context_b,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert mismatch.status is ActionStatus.BLOCKED
    assert mismatch.error_code == "agent.cv.preview_token_context_mismatch"
    assert source.title != "Context-bound title"

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload=input_payload,
            context=context_a,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )
    assert applied.status is ActionStatus.APPLIED


def test_cv_graph_preview_transaction_rejects_oversized_snapshot(
    monkeypatch,
):
    from ai_agent.adapters import cv_transactions as cv_adapter

    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    monkeypatch.setattr(cv_adapter, "_CV_PREVIEW_TRANSACTION_MAX_BYTES", 1)

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "update_node",
                        "node_id": source.id,
                        "title": "Oversized",
                    }
                ]
            },
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.preview_transaction_too_large"
    assert result.preview_token == ""


def test_cv_graph_preview_token_expires_fail_closed(monkeypatch):
    from ai_agent.adapters import cv_transactions as cv_adapter

    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    request = ActionRequest(
        kind="cv.patch_graph_spec",
        input_payload={
            "operations": [
                {
                    "op": "update_node",
                    "node_id": source.id,
                    "title": "Expired title",
                }
            ]
        },
    )
    preview = runtime.preview_action(request)
    monkeypatch.setattr(
        cv_adapter,
        "_CV_PREVIEW_TRANSACTION_TTL_SECONDS",
        0,
    )

    result = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.preview_token_invalid"
    assert source.title != "Expired title"


def test_cv_graph_preview_token_is_invalidated_when_controller_changes():
    runtime, first_panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in first_panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    request = ActionRequest(
        kind="cv.patch_graph_spec",
        input_payload={
            "operations": [
                {
                    "op": "update_node",
                    "node_id": source.id,
                    "title": "Wrong controller",
                }
            ]
        },
    )
    preview = runtime.preview_action(request)
    second_panel = SimpleNamespace(
        pipeline_editor=_GraphDraftPipelineEditor()
    )

    runtime.attach("cv", second_panel)
    result = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.cv.preview_token_invalid"
    assert source.title != "Wrong controller"


def test_cv_graph_preview_context_requires_strict_json_contract():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.patch_graph_spec",
            input_payload={
                "operations": [
                    {
                        "op": "update_node",
                        "node_id": source.id,
                        "title": "Strict JSON",
                    }
                ]
            },
            context=AgentContextSnapshot(
                source="cv",
                metadata={"not_json": object()},
            ),
        )
    )

    assert result.status is ActionStatus.FAILED
    assert (
        result.error_code
        == "agent.cv.preview_transaction_snapshot_failed"
    )
    assert result.preview_token == ""


def test_cv_graph_stale_preview_does_not_overwrite_later_edit():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    source = next(
        node
        for node in panel.pipeline_editor.get_graph_spec().nodes
        if node.node_type == "source_image"
    )
    request = ActionRequest(
        kind="cv.patch_graph_spec",
        input_payload={
            "operations": [
                {
                    "op": "update_node",
                    "node_id": source.id,
                    "title": "Assistant title",
                }
            ]
        },
    )
    preview = runtime.preview_action(request)
    source.enabled = False

    result = runtime.apply_action(
        ActionRequest(
            kind=request.kind,
            input_payload=request.input_payload,
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.graph_patch_apply_failed"
    assert source.enabled is False
