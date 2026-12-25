from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus

from tests.agent_test_doubles import (
    GuardedGraphEditorTestMixin,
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


class _GraphDraftPipelineEditor(GuardedGraphEditorTestMixin):
    def __init__(self) -> None:
        self._graph_spec = self._build_graph_spec()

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


class _DisconnectedGraphPipelineEditor(GuardedGraphEditorTestMixin):
    def __init__(self) -> None:
        self._graph_spec = self._build_graph_spec()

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


class _RepairableGraphPipelineEditor(GuardedGraphEditorTestMixin):
    def __init__(self) -> None:
        self._graph_spec = self._build_graph_spec()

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


def _cv_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="cv", competence="cv")


def test_runtime_routes_cv_patch_graph_spec_without_llm():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph add canny",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.patch_graph_spec"
    assert action.input_payload["operations"][0]["op"] == "add_node"
    assert action.input_payload["operations"][0]["node_type"] == "canny"


def test_runtime_routes_cv_patch_graph_connect_without_llm():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    context = _cv_context()
    nodes = panel.pipeline_editor.get_graph_spec().nodes

    response = runtime.accept_user_task(
        f"patch cv graph connect {nodes[0].id}:image -> {nodes[1].id}:image",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    operation = action.input_payload["operations"][0]
    assert operation["op"] == "connect"
    assert operation["source_node_id"] == nodes[0].id
    assert operation["source_port_key"] == "image"
    assert operation["target_node_id"] == nodes[1].id
    assert operation["target_port_key"] == "image"


def test_runtime_routes_and_applies_cv_patch_graph_connect_by_node_type():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph connect source_image:image -> result_output:image",
        source="cv",
        context=context,
    )
    action = response.proposed_actions[0]
    assert action.preview_token.startswith("cvpt_")
    result = runtime.apply_action(
        ActionRequest(
            kind=action.kind,
            input_payload=action.input_payload,
            context=context,
            confirmed=True,
            preview_token=action.preview_token,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert len(panel.pipeline_editor.get_graph_spec().edges) == 1


def test_runtime_routes_cv_patch_graph_disconnect_without_llm():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()
    edge_id = panel.pipeline_editor.get_graph_spec().edges[0].id

    response = runtime.accept_user_task(
        f"patch cv graph disconnect edge {edge_id}",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.input_payload["operations"][0] == {
        "op": "disconnect_edge",
        "edge_id": edge_id,
    }


def test_runtime_routes_and_applies_cv_patch_graph_disconnect_by_endpoints():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph disconnect source_image:image -> result_output:image",
        source="cv",
        context=context,
    )
    action = response.proposed_actions[0]
    result = apply_previewed_action(
        runtime,
        ActionRequest(kind=action.kind, input_payload=action.input_payload, confirmed=True)
    )

    assert result.status is ActionStatus.APPLIED
    assert panel.pipeline_editor.get_graph_spec().edges == []


def test_runtime_routes_and_applies_cv_patch_graph_insert_between_endpoints():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph insert canny between source_image:image -> result_output:image",
        source="cv",
        context=context,
    )
    action = response.proposed_actions[0]
    result = apply_previewed_action(
        runtime,
        ActionRequest(kind=action.kind, input_payload=action.input_payload, confirmed=True)
    )

    assert result.status is ActionStatus.APPLIED
    assert len(panel.pipeline_editor.get_graph_spec().nodes) == 3
    assert len(panel.pipeline_editor.get_graph_spec().edges) == 2


def test_runtime_routes_cv_patch_graph_update_params_without_llm():
    runtime, _panel = _runtime_with_panel(_RepairableGraphPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph update canny params threshold1=40 threshold2=90",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    operation = response.proposed_actions[0].input_payload["operations"][0]
    assert operation == {
        "op": "update_node",
        "node_id": "canny",
        "params": {"threshold1": 40, "threshold2": 90},
    }


def test_runtime_routes_cv_patch_graph_remove_single_node_with_reconnect():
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
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph remove node canny reconnect",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.proposed_actions[0].input_payload["operations"][0] == {
        "op": "remove_node",
        "node_id": "canny",
        "reconnect": True,
    }


def test_runtime_routes_cv_patch_graph_move_node_without_llm():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph move source_image to 120, 80",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.proposed_actions[0].input_payload["operations"][0] == {
        "op": "move_node",
        "node_id": "source_image",
        "position": [120.0, 80.0],
    }


def test_runtime_routes_cv_patch_graph_auto_layout_without_llm():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph auto layout",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.proposed_actions[0].input_payload["operations"][0] == {
        "op": "auto_layout"
    }


def test_runtime_routes_and_applies_cv_patch_graph_text_batch():
    runtime, panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph add preprocess_gaussian_blur as blur; "
        "update $blur params kernel=5; "
        "connect source_image:image -> $blur:image; "
        "connect $blur:image -> result_output:image",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    action = response.proposed_actions[0]
    assert len(action.input_payload["operations"]) == 4
    assert action.input_payload["operations"][0]["as"] == "blur"

    result = apply_previewed_action(
        runtime,
        ActionRequest(kind=action.kind, input_payload=action.input_payload, confirmed=True)
    )

    assert result.status is ActionStatus.APPLIED
    graph_spec = panel.pipeline_editor.get_graph_spec()
    blur = next(
        node for node in graph_spec.nodes if node.node_type == "preprocess_gaussian_blur"
    )
    assert blur.params["kernel"] == 5
    assert len(graph_spec.edges) == 2


def test_runtime_routes_and_applies_cv_patch_graph_text_insert_alias_batch():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph insert preprocess_gaussian_blur as blur "
        "between source_image:image -> result_output:image; "
        "update $blur params kernel=5",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    action = response.proposed_actions[0]
    assert action.input_payload["operations"][0]["op"] == "insert_node"
    assert action.input_payload["operations"][0]["as"] == "blur"

    result = apply_previewed_action(
        runtime,
        ActionRequest(kind=action.kind, input_payload=action.input_payload, confirmed=True)
    )

    assert result.status is ActionStatus.APPLIED
    graph_spec = panel.pipeline_editor.get_graph_spec()
    blur = next(
        node for node in graph_spec.nodes if node.node_type == "preprocess_gaussian_blur"
    )
    assert blur.params["kernel"] == 5
    assert len(graph_spec.edges) == 2


def test_runtime_rejects_cv_patch_graph_text_batch_with_invalid_segment():
    runtime, _panel = _runtime_with_panel(_DisconnectedGraphPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph add preprocess_gaussian_blur as blur; nonsense",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_parse_failed"
    assert response.proposed_actions == ()


def test_runtime_routes_cv_patch_graph_update_title_without_llm():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()
    node_id = panel.pipeline_editor.get_graph_spec().nodes[0].id

    response = runtime.accept_user_task(
        f'patch cv graph update {node_id} title "Assistant Input"',
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.patch_graph_spec"
    assert action.input_payload["operations"][0] == {
        "op": "update_node",
        "node_id": node_id,
        "title": "Assistant Input",
    }


def test_runtime_routes_cv_patch_graph_update_enabled_without_llm():
    runtime, panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()
    node_id = panel.pipeline_editor.get_graph_spec().nodes[0].id

    response = runtime.accept_user_task(
        f"patch cv graph update {node_id} enabled false",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.patch_graph_spec"
    assert action.input_payload["operations"][0] == {
        "op": "update_node",
        "node_id": node_id,
        "enabled": False,
    }


def test_runtime_returns_explicit_error_when_cv_graph_patch_is_not_parseable():
    runtime, _panel = _runtime_with_panel(_GraphDraftPipelineEditor())
    context = _cv_context()

    response = runtime.accept_user_task(
        "patch cv graph",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.patch_graph_spec_parse_failed"
    assert response.diagnostics["status"] == "failed"
