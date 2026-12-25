from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus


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

    def _build_graph_spec(self):
        from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
        from screen_selector.cv.pipeline.method_graph_ui.edit_ops import connect_graph_nodes
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        source = build_graph_node("source_image")
        sink = build_graph_node("result_output")
        spec = GraphSpec(nodes=[source, sink], edges=[])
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
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        self._graph_spec = spec or GraphSpec()


def _runtime_with_cv_panel() -> tuple[AIAgentRuntime, object]:
    panel = SimpleNamespace(pipeline_editor=_GraphDraftPipelineEditor())
    runtime = AIAgentRuntime(settings_manager=_SettingsManager())
    runtime.attach("cv", panel)
    return runtime, panel


def _cv_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="cv", competence="cv")


def test_cv_adapter_saves_user_method_flow_snippet(tmp_path):
    runtime, _panel = _runtime_with_cv_panel()
    snippets_dir = tmp_path / "snippets"

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.save_snippet",
            input_payload={
                "snippet_id": "assistant_saved_chain",
                "title": "Assistant Saved Chain",
                "snippets_dir": str(snippets_dir),
            },
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["nodes"] >= 1
    assert not (snippets_dir / "assistant_saved_chain.json").exists()

    applied = runtime.apply_action(
        ActionRequest(
            kind="cv.save_snippet",
            input_payload={
                "snippet_id": "assistant_saved_chain",
                "title": "Assistant Saved Chain",
                "snippets_dir": str(snippets_dir),
            },
            confirmed=True,
            preview_token=preview.preview_token,
        )
    )

    assert applied.status is ActionStatus.APPLIED
    assert (snippets_dir / "assistant_saved_chain.json").exists()
    assert applied.output_payload["saved_path"].endswith("assistant_saved_chain.json")


def test_runtime_routes_cv_save_snippet_to_proposed_action(tmp_path):
    runtime, _panel = _runtime_with_cv_panel()
    context = _cv_context()

    response = runtime.accept_user_task(
        f'save cv snippet snippet_id=stable_edges snippets_dir="{tmp_path}" title="Stable Edges"',
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.save_snippet_suggested"
    assert response.diagnostics["status"] == "preview"
    action = response.proposed_actions[0]
    assert action.kind == "cv.save_snippet"
    assert action.input_payload["snippet_id"] == "stable_edges"
    assert action.input_payload["snippets_dir"] == str(tmp_path)
    assert action.input_payload["title"] == "Stable Edges"


def test_runtime_returns_explicit_error_when_cv_save_snippet_is_not_parseable():
    runtime, _panel = _runtime_with_cv_panel()
    context = _cv_context()

    response = runtime.accept_user_task(
        "save cv snippet stable_edges",
        source="cv",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.cv.save_snippet_parse_failed"
    assert response.diagnostics["status"] == "failed"
