"""An MCP-created chain must be the recipe subsequently bound to Canvas."""
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.cv.panel.constants import (
    UI_MODE_PIPELINE_GRAPH, set_current_algo_ui_mode,
)
from screen_selector.cv.pipeline.models import PipelineSpec, new_step
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from tests.test_agent_external_cv_code_chain import _cv_owner, _External, commands


def test_mcp_chain_creation_from_graph_binds_new_chain(commands, qtbot, tmp_path):
    cv = _cv_owner(commands, qtbot, tmp_path)
    editor = cv.panel.pipeline_editor
    editor.start_method_chain(PipelineSpec(steps=[new_step("canny")]))
    set_current_algo_ui_mode(cv.panel, UI_MODE_PIPELINE_GRAPH)
    editor.graph_host.mutate_graph_spec(
        lambda graph: next(n for n in graph.nodes if n.node_type == "canny").params.update(threshold1=91))
    old_graph = serialize_graph_spec(editor.get_graph_spec())
    external = _External(commands, commands.context, qtbot, tmp_path,
                         "Create a standard HSV chain and bind it without running an agent model")
    try:
        workflow = external.call("cv.inspect_workflow", {})
        external.call("cv.set_input_scope", {"scope": "full_image",
            "expected_revision": workflow["revision"]}, mutate=True)
        external.call("cv.create_pipeline_draft", {"steps": [{"step_type": "hsv_mask",
            "params": {"h_min": 45, "h_max": 90, "s_min": 100, "v_min": 150}}]}, mutate=True)
        workflow = external.call("cv.inspect_workflow", {})
        assert workflow["ui_mode"] == "pipeline_linear"
        assert editor.get_runtime_mode_key() == "pipeline_linear"
        assert serialize_graph_spec(editor.get_graph_spec()) == old_graph
        objects = external.call("canvas.inspect_objects", {})
        external.call("cv.assign_current_workflow", {"subject_id": cv.subject_id,
            "expected_cv_revision": workflow["revision"],
            "expected_canvas_revision": objects["revision"]}, mutate=True)
        binding = element_binding(commands.canvas.elements_cache[cv.subject_id])
        assert binding["ui_mode"] == "pipeline_linear"
        assert binding["graph"] == {}
        assert [s["type"] for s in binding["pipeline"]["steps"]] == ["hsv_mask"]
        assert binding["pipeline"]["steps"][0]["params"]["h_min"] == 45
    finally:
        external.close()
        cv.panel.close()
