"""HTTP -> ordinary Agent review -> actual dataset store -> fresh HTTP read.

Source qualification only: the Desktop launcher is isolated by the existing
fixture. No model, training, download or external account is used.
"""
import pytest

from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.external.client import ScrephClient
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_element_commands import commands
from tests.test_ai_agent_learning_workspace import _adapter, classification
from tests.test_agent_external_session import isolated_external_environment, payload, remote


@pytest.mark.parametrize("kind,arguments,field,expected", [
    ("learning.set_sample_labels", {"class_id": "class:cat"}, "label_id", "class:cat"),
    ("learning.set_samples_review", {"review_state": "needs_review"}, "review_state", "needs_review"),
    ("learning.set_samples_excluded", {"excluded": True}, "excluded", True),
])
def test_dataset_effect_requires_review_and_is_read_in_new_request(
        classification, commands, qtbot, tmp_path, kind, arguments, field, expected):
    owner, _, store, panel = classification
    adapter, host = _adapter(owner)
    commands.runtime.action_router.adapters[adapter.key] = adapter
    commands.runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "custom")
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    qtbot.addWidget(window)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    window.views.task_edit.setPlainText("Update this disposable dataset after review and read the saved result.")
    window.views.codex_desktop_btn.click()
    session = window._chat_execution.external
    assert session is not None
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)

        def call(name, values):
            return payload(remote(qtbot, lambda: client.call(name, values)))

        first_request = session.request.request_id
        assert call("agent.use_competence", {"competence": "model_training"})["status"] == "applied"
        inspected = call("learning.inspect_dataset", {})["output"]
        before = store.revision
        binding = {"dataset_ref": inspected["dataset_ref"], "expected_revision": inspected["revision"]}
        preview = call(kind, {**binding, "sample_ids": ["sample:0001"], **arguments})
        assert preview["status"] == "preview"
        qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation")
        assert store.revision == before and panel.undo_stack.count() == 0
        record = next(row for row in window.store.load_actions()
            if row.get("action_kind") == kind and row.get("metadata", {}).get("phase") == "proposed_action")
        window._approve_action_record(record)
        qtbot.waitUntil(lambda: session.request.request_id != first_request and session.waiting, timeout=15000)
        assert store.revision > before and panel.undo_stack.count() == 1
        actual = getattr(store.get_sample("sample:0001").state, field)
        assert getattr(actual, "value", actual) == expected
        context = payload(remote(qtbot, client.context))
        assert any(row.get("kind") == kind and row.get("decision") == "approved"
                   and row.get("status") == "applied"
                   for row in context["task_memory"]["decisions"])
        assert call("agent.use_competence", {"competence": "model_training"})["status"] == "applied"
        inspected = call("learning.inspect_dataset", {})["output"]
        assert inspected["revision"] == store.revision
        rows = call("learning.list_dataset_samples", {"dataset_ref": inspected["dataset_ref"],
                    "expected_revision": inspected["revision"], "limit": 20})["output"]["samples"]
        assert next(row for row in rows if row["sample_id"] == "sample:0001")["state"][field] == expected
    finally:
        window.stop_task()
        qtbot.waitUntil(lambda: session.closed.is_set() and session._cleanup_thread is not None
                       and not session._cleanup_thread.is_alive(), timeout=15000)
        window.close()
