"""Real CV schemas must fit the ordinary multimodal Agent tool loop."""
import json
from types import SimpleNamespace

import pytest

from llm.core.contracts import LLMInvokeResponse
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.auto_tune.roi_chat import ROIChatTarget
from screen_selector.cv.auto_tune.ui import _AUTO_TUNE_SUPPORTED_MODES
from screen_selector.cv.methods.core.registry import get_method
from tests.test_ai_agent_roi_chat import Target, host
from tests.test_ai_agent_request_execution import provider


@pytest.mark.parametrize("quick", [False, True], ids=["ordinary", "quick-project-context"])
def test_real_catalog_index_and_largest_schema_fit_standard_tool_context(
        host, provider, qtbot, monkeypatch, quick):
    from llm.ui.role_model_selector import RoleLlmModelSelector
    monkeypatch.setattr(RoleLlmModelSelector, "_available_rows", lambda *args: [])
    schemas = {key: tuple(get_method(key, cv_mode=AppMode.GENERAL).get_params_schema(SimpleNamespace()))
               for key in sorted(_AUTO_TUNE_SUPPORTED_MODES)
               if get_method(key, cv_mode=AppMode.GENERAL) is not None}
    assert len(schemas) == 11

    class RealCatalogTarget(Target):
        def _lease(self, _request_id):
            self.validate()
            return SimpleNamespace(mode="no_processing", params_json="{}", schemas=schemas)

        describe = ROIChatTarget.describe

    target = RealCatalogTarget()
    index = target.describe("schema-check")
    assert {row["method"] for row in index["operations"]} == set(schemas)
    assert all(set(row) == {"method", "parameter_count"} for row in index["operations"])
    details = {key: target.describe("schema-check", method=key) for key in schemas}
    largest = max(details, key=lambda key: len(json.dumps(details[key], ensure_ascii=False)))
    for key, detail in details.items():
        assert len(detail["operations"]) == 1
        operation = detail["operations"][0]
        assert operation["method"] == key
        assert operation["parameters"] == [dict(name=p.name, label=p.label, kind=p.kind,
            default=p.default, min=p.min_value, max=p.max_value, step=p.step,
            choices=[c.value for c in p.choices], help=p.help) for p in schemas[key]]
    with pytest.raises(ValueError, match="exact admitted operation"):
        target.describe("schema-check", method="invented-method")

    _, _, opener = host
    window = opener(target)
    if quick:
        from ai_agent.chat.workspace_store import AgentWorkspaceStore
        binding = {"format": "screph.cv-compute-binding.v1", "mode": "Contours", "ui_mode": "single_method",
            "cv_mode": "general", "params": {"contour_area_min": 40000}, "pipeline": {}, "graph": {},
            "full_image": False, "source_ref": "source", "source_sha256": "",
            "presentation_id": "", "presentation_recipe_hash": ""}
        window._roi_panel.mw.canvas_controller = SimpleNamespace(elements_map={str(i): SimpleNamespace(
            name="Saved plate method " + str(i), properties={"cv_compute_binding": {**binding,
                "params": {"contour_area_min": 40000 + i, "contour_area_max": 90000, "threshold1": 20,
                           "threshold2": 60, "blur": 5, "contour_circ_min": 0}}}) for i in range(30)})
        old = AgentWorkspaceStore(sessions_root=window.store.sessions_root, session_id="previous-project")
        old.ensure_session(metadata={"roi_target": target.identity})
        for i in range(6):
            old.append_message(role="user", content=("Previous plate task " + str(i) + ". ") * 30)
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    results, calls = [], []
    window._chat_execution.result.connect(results.append)

    def invoke(request):
        calls.append(request)
        payload = json.loads(request.user_prompt)
        if quick and len(calls) == 1:
            references = window.context.metadata["project_references"]
            assert references["recipes"] and references["messages"]
            assert len(json.dumps(references, ensure_ascii=False, separators=(",", ":"))) > 1600
        if len(calls) == 1:
            choice = {"type": "tool", "tool": "cv.roi.describe", "arguments": "{}", "answer": ""}
        elif len(calls) == 2:
            actual = payload["tool_conversation"][-1]["result"]["output"]
            assert actual["operations"] == index["operations"]
            choice = {"type": "tool", "tool": "cv.roi.describe",
                      "arguments": json.dumps({"method": largest}), "answer": ""}
        else:
            assert len(calls) == 3
            rows = payload["tool_conversation"]
            assert len(rows) == 2
            assert rows[-1]["result"]["output"]["operations"] == json.loads(
                json.dumps(details[largest]["operations"]))
            choice = {"type": "answer", "tool": "", "arguments": "{}", "answer": "Schema inspected."}
        return LLMInvokeResponse(text=json.dumps(choice), profile_id=request.profile_id, model=request.model_id)

    provider[0].invoke = invoke
    try:
        if quick:
            window.submit_quick_roi()
        else:
            window.submit_task_text("Inspect the image and supported operations, then read the selected schema.")
        qtbot.waitUntil(lambda: bool(results) and not window.is_chat_busy(), timeout=15000)
        assert results[-1].status == "completed", results[-1].as_dict()
        assert len(calls) == 3
        assert all(call.max_tokens is None for call in calls)
        assert results[-1].diagnostics["prompt"]["payload_chars"] == [len(call.user_prompt) for call in calls]
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=10000)
        window.close()
