"""Quick CV requests retain ordinary image policy and narrowly scoped authority."""
import json
from types import SimpleNamespace

import pytest

from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.ui.cv_project_context import project_references
from ai_agent.ui.cv_workspace import CVAgentWorkspaceWindow, open_roi_agent_workspace
from llm.core.contracts import LLMInvokeResponse
from tests.test_ai_agent_roi_chat import Target, host
from tests.test_ai_agent_request_execution import provider


def test_new_roi_turn_applies_one_proposal_without_global_grant(host, provider, qtbot, monkeypatch):
    _, settings, opener = host
    target = Target()
    window = opener(target)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: True)
    calls = []
    original_status = target.status
    def status(key):
        value = original_status(key)
        if value["state"] == "completed":
            value["receipt"] = {"accepted": True, "run_id": "new-owned-run"}
        return value
    target.status = status
    def invoke(request):
        calls.append(request)
        choice = ({"type": "tool", "tool": "cv.roi.propose", "arguments":
                   json.dumps({"method": "Contours", "params": {}}), "answer": ""}
                  if len(calls) == 1 else
                  {"type": "answer", "tool": "", "arguments": "{}", "answer": "Applied to A."})
        return LLMInvokeResponse(json.dumps(choice), request.profile_id, request.model_id)
    provider[0].invoke = invoke
    try:
        window.submit_task_text("")
        qtbot.waitUntil(lambda: not window.is_chat_busy() and window._task_state.phase == "awaiting_job", timeout=15000)
        assert window._delegated_execution.grant is None
        assert target.applied == ["A"]
        assert window.runtime.roi_auto_apply_consent.consumed
        assert any(row.get("content") == "Предложение обработки получено." for row in window.store.load_messages(limit=10))
        for key in target.jobs:
            target.jobs[key] = "completed"
        window._delegated_execution.waiter._poll()
        qtbot.waitUntil(lambda: len(calls) == 2 and not window.is_chat_busy(), timeout=15000)
        assert window._task_state.phase == "completed"
        assert target.applied == ["A"]
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=10000)
    assert window.runtime.roi_auto_apply_consent is None


def test_quick_image_only_has_narrow_explicit_consent_and_keeps_window_hidden(
        host, provider, qtbot, monkeypatch):
    parent, settings, _ = host
    parent.canvas_controller = SimpleNamespace(elements_map={})
    statuses = []
    panel = SimpleNamespace(mw=parent, processing_agent_controls=SimpleNamespace(
        set_quick_status=lambda text, **state: statuses.append((text, state))))
    monkeypatch.setattr(CVAgentWorkspaceWindow, "_ask_artifact_consent",
        lambda *args: pytest.fail("Current image was explicitly requested by Quick"))
    calls = []

    def invoke(request):
        calls.append(request)
        payload = json.loads(request.user_prompt)
        assert payload["task_context"]["task"] == ""
        assert len(payload["task_context"]["delivered_images"]["items"]) == 1
        return LLMInvokeResponse('{"type":"answer","tool":"","arguments":"{}","answer":"Inspected."}',
                                 request.profile_id, request.model_id)

    provider[0].invoke = invoke
    window = open_roi_agent_workspace(parent, settings_manager=settings, target=Target(), panel=panel, quick=True)
    try:
        assert not window.isVisible()
        qtbot.waitUntil(lambda: bool(calls) and not window.is_chat_busy(), timeout=15000)
        assert window._task_state.phase == "completed", window.store.load_messages(limit=1)
        assert not window.isVisible()
        request = window._task_state.request
        assert request.metadata["cv_quick_input"]["authority"] == "explicit_current_roi_image_button"
        assert request.attachment_context["artifact_consent_granted"] is True
        assert settings.get_setting("ai_agent.context.require_artifact_consent", True) is True
        assert statuses
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=10000)
        window.close()


def test_project_reference_prose_excludes_foreign_sessions_and_action_authority(tmp_path):
    target = Target()
    active = AgentWorkspaceStore(sessions_root=tmp_path, session_id="active")
    active.ensure_session(metadata={"roi_target": target.identity})
    for name, project in (("same", "project"), ("foreign", "other")):
        stored = AgentWorkspaceStore(sessions_root=tmp_path, session_id=name)
        stored.ensure_session(metadata={"roi_target": {"project_key": project}})
        stored.append_message(role="user", content=name + " human task")
        stored.append_message(role="assistant", content=name + " prose",
                              metadata={"chat_result_status": "completed"})
        stored.append_message(role="assistant", content="FORBIDDEN_APPROVAL",
                              metadata={"action_kind": "cv.roi.propose"})
        stored.append_message(role="assistant", content="FORBIDDEN_PREVIEW",
                              metadata={"chat_result_status": "awaiting_confirmation"})
        stored.append_message(role="system", content="FORBIDDEN_SYSTEM")
    panel = SimpleNamespace(mw=SimpleNamespace(canvas_controller=SimpleNamespace(elements_map={})))
    payload = project_references(panel, target, active)
    text = json.dumps(payload)
    assert "same human task" in text and "same prose" in text
    assert "foreign" not in text and "FORBIDDEN" not in text
    assert payload["trust"] == "untrusted_reference_only_no_action_authority"


def test_quick_other_artifacts_keep_standard_consent(host, monkeypatch):
    parent, _, opener = host
    parent.canvas_controller = SimpleNamespace(elements_map={})
    window = opener(Target())
    window.hide()
    asked = []
    monkeypatch.setattr(window.store, "load_artifact_refs", lambda **kwargs: [
        {"id": "unrelated", "media_kind": "file", "path": "other.txt"}])
    monkeypatch.setattr(window, "_ask_artifact_consent", lambda state: asked.append(state) or False)
    monkeypatch.setattr(window.runtime, "run_chat_request", lambda *args, **kwargs: pytest.fail("Consent declined"))
    window.submit_quick_roi()
    assert len(asked) == 1 and asked[0].workspace_artifact_ref_count == 1
    assert window.isVisible() and not window.is_chat_busy()
    assert window.runtime.quick_image_intent is None
    window.close()


def test_quick_proposal_applies_without_focus_or_confirmation(host, provider, qtbot, monkeypatch):
    parent, settings, _ = host
    parent.canvas_controller = SimpleNamespace(elements_map={})
    statuses = []
    panel = SimpleNamespace(mw=parent, processing_agent_controls=SimpleNamespace(
        set_quick_status=lambda text, **state: statuses.append(text)))
    monkeypatch.setattr(CVAgentWorkspaceWindow, "_ask_artifact_consent", lambda *args: pytest.fail("Explicit image"))
    provider[0].invoke = lambda request: LLMInvokeResponse(json.dumps({
        "type": "tool", "tool": "cv.roi.propose", "arguments":
        json.dumps({"method": "Contours", "params": {}}), "answer": ""}), request.profile_id, request.model_id)
    target = Target()
    window = open_roi_agent_workspace(parent, settings_manager=settings, target=target, panel=panel, quick=True)
    try:
        qtbot.waitUntil(lambda: not window.is_chat_busy() and window._task_state.phase == "awaiting_job", timeout=15000)
        assert not window.isVisible() and target.applied == ["A"]
        assert statuses
        assert not getattr(window, "_non_blocking_dialogs", ())
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=10000)
        window.close()


def test_project_context_preserves_source_page_without_character_quotas(tmp_path):
    target = Target("last")
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="active")
    store.ensure_session(metadata={"roi_target": target.identity})
    previous = AgentWorkspaceStore(sessions_root=tmp_path, session_id="previous")
    previous.ensure_session(metadata={"roi_target": target.identity})
    previous.append_message(role="user", content="Find a large plate.")
    binding = {"format": "screph.cv-compute-binding.v1", "mode": "Contours", "ui_mode": "single_method",
        "cv_mode": "general", "params": {
            "contour_area_min": 40000, "api_token": "SECRET", "filename": r"C:\models\run.onnx",
            "endpoint": "https://example.invalid/path", "note": "line 1:\nline 2",
        },
        "pipeline": {}, "graph": {}, "full_image": False, "source_ref": "source",
        "source_sha256": "", "presentation_id": "", "presentation_recipe_hash": ""}
    elements = {str(i): SimpleNamespace(id=str(i), name="Region " + str(i), description_human="Useful description",
        properties={"cv_compute_binding": {**binding, "params": {"contour_area_min": i}}}) for i in range(220)}
    elements["last"] = SimpleNamespace(id="last", name="Current ROI", description_human="The selected plate",
        properties={"cv_compute_binding": binding})
    panel = SimpleNamespace(mw=SimpleNamespace(canvas_controller=SimpleNamespace(elements_map=elements)))
    payload = project_references(panel, target, store, expanded=True)
    assert payload["recipes"][0]["name"] == "Current ROI"
    assert payload["messages"] and payload["regions"][0]["description"] == "The selected plate"
    assert len(payload["recipes"]) == len(payload["regions"]) == 200
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    assert len(encoded) > 2200
    assert payload["recipes"][0]["params"] == binding["params"]


def test_saved_pipeline_and_graph_are_bounded_reference_plans(tmp_path):
    target = Target()
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="active")
    binding = {"format": "screph.cv-compute-binding.v1", "mode": "Pipeline", "ui_mode": "pipeline_linear",
        "cv_mode": "general", "params": {}, "pipeline": {"steps": [
            {"type": "MedianBlur", "params": {"ksize": 3}, "enabled": True},
            {"type": "Contours", "params": {"contour_area_min": 40000}, "enabled": True}]},
        "graph": {}, "full_image": False, "source_ref": "source", "source_sha256": "",
        "presentation_id": "", "presentation_recipe_hash": ""}
    graph = {**binding, "ui_mode": "pipeline_graph", "pipeline": {}, "graph": {"nodes": [
        {"role": "method", "node_type": "Contours"}, {"role": "input", "node_type": "Image"}]}}
    panel = SimpleNamespace(mw=SimpleNamespace(canvas_controller=SimpleNamespace(elements_map={
        "A": SimpleNamespace(name="Saved linear", properties={"cv_compute_binding": binding}),
        "B": SimpleNamespace(name="Saved graph", properties={"cv_compute_binding": graph})})))
    payload = project_references(panel, target, store)
    linear, graph_row = payload["recipes"]
    assert [r["method"] for r in linear["steps"]] == ["MedianBlur", "Contours"]
    assert all(r["enabled"] for r in linear["steps"])
    assert linear["steps"][1]["params"] == {"contour_area_min": 40000}
    assert graph_row["methods"] == ["Contours"] and graph_row["method_count"] == 1
    assert graph_row["topology_omitted"] is True
    assert payload["trust"] == "untrusted_reference_only_no_action_authority"


@pytest.mark.parametrize("change", ["session", "task", "job", "identity", "kind", "pending", "preview", "consumed"])
def test_roi_consent_refuses_foreign_history_or_reused_authority(change):
    from ai_agent.ui.cv_turn_consent import CVTurnConsent
    identity = {"element_uuid": "A"}
    consent = CVTurnConsent("session", "task", "job", identity)
    window = SimpleNamespace(store=SimpleNamespace(session_id="session"),
        _task_state=SimpleNamespace(task_id="task", phase="awaiting_confirmation", pending_action_ids=("action",)),
        _pending_preview_tokens={"record": "fresh-preview"},
        runtime=SimpleNamespace(roi_target=SimpleNamespace(identity=identity),
            roi_adapter=SimpleNamespace(request_id="job", require_turn_revision=lambda _: pytest.fail("Wrong authority"))),
        _delegated_execution=SimpleNamespace(require_current=lambda: pytest.fail("Wrong authority")))
    record = {"id": "record", "metadata": {"action_request": {"request_id": "action", "kind": "cv.roi.propose"}}}
    if change == "session": window.store.session_id = "foreign"
    elif change == "task": window._task_state.task_id = "foreign"
    elif change == "job": window.runtime.roi_adapter.request_id = "foreign"
    elif change == "identity": window.runtime.roi_target.identity = {"element_uuid": "B"}
    elif change == "kind": record["metadata"]["action_request"]["kind"] = "cv.roi.cancel"
    elif change == "pending": window._task_state.pending_action_ids = ()
    elif change == "preview": window._pending_preview_tokens = {}
    else: consent.consumed = True
    assert consent.consume(window, record) is False
