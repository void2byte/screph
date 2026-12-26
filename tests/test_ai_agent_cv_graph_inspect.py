"""cv.inspect_graph: the owner read of the current graph for graph patches and node payloads."""

from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.action_registry import build_default_action_registry
from ai_agent.contracts import ActionStatus

from tests.agent_test_doubles import NoopAgentHistoryStore
from tests.settings_test_double import MutableSettingsTestDouble


class _SettingsManager(MutableSettingsTestDouble):
    def __init__(self) -> None:
        self.values = {"ai_agent.enabled": True}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _BranchedGraphEditor:
    """Source feeds two branches; both reach the result sink through different ports."""

    def __init__(self) -> None:
        from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
        from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphOutputBinding, GraphSpec

        self.source = build_graph_node("source_image")
        self.mask = build_graph_node("hsv_mask")
        self.mask.params.update(h_min=78, h_max=95, close_k=3)
        self.circles = build_graph_node("hough_circles")
        self.sink = build_graph_node("result_output")
        self._spec = GraphSpec(
            nodes=[self.source, self.mask, self.circles, self.sink],
            edges=[],
            output_binding=GraphOutputBinding(result_node_id=self.sink.id),
        )
        for source, source_port, target, target_port in (
            (self.source, "image", self.mask, "image"),
            (self.source, "image", self.circles, "image"),
            (self.source, "image", self.sink, "image"),
            (self.mask, "mask", self.sink, "mask"),
            (self.circles, "contours", self.sink, "contours"),
        ):
            result = connect_graph_nodes(
                self._spec,
                source_node_id=source.id,
                source_port_key=source_port,
                target_node_id=target.id,
                target_port_key=target_port,
            )
            assert result.ok, result.message

    def get_graph_spec(self):
        return self._spec

    def get_graph_authority_generation(self):
        return 7


def _runtime(panel) -> AIAgentRuntime:
    runtime = AIAgentRuntime(settings_manager=_SettingsManager(), history_store=NoopAgentHistoryStore())
    runtime.attach("cv", panel)
    return runtime


def test_inspect_graph_is_a_registered_read_only_cv_action():
    spec = build_default_action_registry().get("cv.inspect_graph")

    assert spec is not None
    assert spec.competence == "cv"
    assert spec.risk_level.value == "read_only"


def test_inspect_graph_returns_node_ids_params_port_edges_and_output():
    editor = _BranchedGraphEditor()
    runtime = _runtime(SimpleNamespace(pipeline_editor=editor))

    result = runtime.apply_action(ActionRequest(kind="cv.inspect_graph", input_payload={}))

    assert result.status is ActionStatus.APPLIED, result.message
    payload = result.output_payload
    nodes = {node["id"]: node for node in payload["nodes"]}
    assert set(nodes) == {editor.source.id, editor.mask.id, editor.circles.id, editor.sink.id}
    assert nodes[editor.mask.id]["node_type"] == "hsv_mask"
    assert nodes[editor.mask.id]["params"]["h_min"] == 78
    assert nodes[editor.mask.id]["params"]["close_k"] == 3
    assert {port["key"] for port in nodes[editor.sink.id]["inputs"]} >= {"image", "mask", "contours"}
    assert nodes[editor.mask.id]["last_run"] is None
    edges = {(e["source_node_id"], e["source_port_key"], e["target_node_id"], e["target_port_key"])
             for e in payload["edges"]}
    assert (editor.mask.id, "mask", editor.sink.id, "mask") in edges
    assert (editor.circles.id, "contours", editor.sink.id, "contours") in edges
    assert all(edge["id"] for edge in payload["edges"])
    assert payload["output_binding"]["result_node_id"] == editor.sink.id
    assert payload["authority_generation"] == 7
    assert payload["validation"]["compatible"] is True
    ports = payload["validation"]["input_ports_by_node"]
    assert ports[editor.mask.id]["required"] == ["image"]
    assert ports[editor.mask.id]["missing"] == []
    assert "mask" in ports[editor.sink.id]["connected"]
    assert payload["last_run_available"] is False
    assert "nodes=4" in result.message and "edges=5" in result.message


def test_inspect_graph_preview_carries_the_same_read_without_changes():
    editor = _BranchedGraphEditor()
    before = editor.get_graph_spec()
    runtime = _runtime(SimpleNamespace(pipeline_editor=editor))

    result = runtime.preview_action(ActionRequest(kind="cv.inspect_graph", input_payload={}))

    assert result.status is ActionStatus.PREVIEW
    assert len(result.preview_payload["nodes"]) == 4
    assert editor.get_graph_spec() is before


def test_inspect_graph_reports_missing_editor():
    runtime = _runtime(SimpleNamespace())

    result = runtime.apply_action(ActionRequest(kind="cv.inspect_graph", input_payload={}))

    assert result.status is not ActionStatus.APPLIED
    assert result.error_code == "agent.cv.pipeline_editor_missing"
