from __future__ import annotations

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest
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
        from screen_selector.cv.pipeline.method_graph_ui.models import GraphSpec

        self._graph_spec = spec or GraphSpec()


def _runtime_with_graph_panel() -> tuple[AIAgentRuntime, object]:
    panel = SimpleNamespace(pipeline_editor=_GraphDraftPipelineEditor(),
                            settings_manager=_SettingsManager())
    runtime = AIAgentRuntime(
        settings_manager=_SettingsManager(),
        history_store=NoopAgentHistoryStore(),
    )
    runtime.attach("cv", panel)
    return runtime, panel


def test_cv_adapter_create_graph_draft_preview():
    runtime, _panel = _runtime_with_graph_panel()

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.create_graph_draft",
            input_payload={"nodes": ["source_image", "canny", "result_output"]},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    payload = result.preview_payload
    assert payload["context_summary"]["nodes_after"] == 3
    assert payload["context_summary"]["edges_after"] >= 2
    assert [item["node_type"] for item in payload["draft_nodes"]] == [
        "source_image",
        "canny",
        "result_output",
    ]
    assert all(item["ok"] for item in payload["connect_results"])


def test_cv_adapter_create_graph_draft_preserves_execution_family():
    runtime, panel = _runtime_with_graph_panel()
    panel.pipeline_editor.get_graph_spec().execution_family = "temporal"

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.create_graph_draft",
            input_payload={
                "nodes": [
                    "source_frame_stream",
                    "temporal_motion_detector",
                ]
            },
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert (
        result.preview_payload["draft_graph_spec"]["execution_family"]
        == "temporal"
    )


def test_cv_adapter_create_graph_draft_apply_and_revert():
    runtime, panel = _runtime_with_graph_panel()

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.create_graph_draft",
            input_payload={"nodes": ["source_image", "canny", "result_output"]},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["revert_token"]["kind"] == "cv.create_graph_draft"
    assert {
        getattr(node, "node_type", "")
        for node in panel.pipeline_editor.get_graph_spec().nodes
    } == {"source_image", "canny", "result_output"}
    assert panel.pipeline_editor.get_graph_spec().metadata == {
        "agent_draft": True,
        "agent_draft_source": "ai_agent.cv.create_graph_draft",
    }
    assert all(
        node.metadata["agent_draft"]
        and node.metadata["agent_draft_source"]
        == "ai_agent.cv.create_graph_draft"
        for node in panel.pipeline_editor.get_graph_spec().nodes
    )

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert {
        getattr(node, "node_type", "")
        for node in panel.pipeline_editor.get_graph_spec().nodes
    } == {"source_image", "result_output"}


def test_cv_adapter_insert_snippet_preview_apply_and_revert():
    runtime, panel = _runtime_with_graph_panel()

    preview = runtime.preview_action(
        ActionRequest(
            kind="cv.insert_snippet",
            input_payload={"snippet_id": "preprocess_stable_contours"},
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    payload = preview.preview_payload
    assert payload["snippet"]["snippet_id"] == "preprocess_stable_contours"
    assert payload["context_summary"]["pasted_nodes"] == 3
    assert payload["context_summary"]["nodes_after"] == 5
    assert payload["structural_diff"]["added_node_types"].count("preprocess_grayscale") == 1

    result = apply_previewed_action(
        runtime,
        ActionRequest(
            kind="cv.insert_snippet",
            input_payload={"snippet_id": "preprocess_stable_contours"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["revert_token"]["kind"] == "cv.insert_snippet"
    assert len(panel.pipeline_editor.get_graph_spec().nodes) == 5

    reverted = runtime.revert_action(result.output_payload["revert_token"])

    assert reverted.status is ActionStatus.APPLIED
    assert len(panel.pipeline_editor.get_graph_spec().nodes) == 2


def test_cv_adapter_insert_snippet_rejects_invalid_anchor():
    runtime, _panel = _runtime_with_graph_panel()

    result = runtime.preview_action(
        ActionRequest(
            kind="cv.insert_snippet",
            input_payload={
                "snippet_id": "preprocess_stable_contours",
                "target_anchor": "bad",
            },
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"
    assert "'bad'" in result.message
