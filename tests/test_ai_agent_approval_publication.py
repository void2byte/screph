"""Approval audit stays immediate while derived publications are coalesced."""
from __future__ import annotations

from copy import deepcopy

import pytest
from PySide6.QtCore import QCoreApplication

from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat import session_summary as summary_module
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import ActionStatus
from ai_agent.ui import workspace as workspace_module
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_workspace_actions_ui import (
    _FakeWorkspaceActionRuntime,
    _build_context_snapshot,
)


@pytest.fixture
def approval_window(tmp_path, qtbot, monkeypatch):
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", session_id="approval-origin")
    record = store.append_action_record({
        "action_kind": "canvas.rename_selected_element",
        "status": "blocked", "surface": "selector", "competence": "canvas",
        "summary": "Requires confirmation", "error_code": "agent.confirmation_required",
        "metadata": {"action_request": {
            "kind": "canvas.rename_selected_element", "request_id": "approval-action",
            "input_payload": {"new_name": "Confirmed"},
        }},
    })
    window = AgentWorkspaceWindow(runtime=runtime, context=_build_context_snapshot(), store=store)
    qtbot.addWidget(window)
    request = AgentChatRequest("approval-turn", store.session_id, "Rename selected element")
    window._task_state.begin(request, {})
    window._task_state.observe(AgentChatResult(
        request.request_id, request.session_id, "awaiting_confirmation",
        proposed_actions=({"action_id": "approval-action"},),
        diagnostics={"code": "agent.tool_action_prepared"},
    ))
    resumed, errors = [], []
    monkeypatch.setattr(window, "_resume_after_confirmation", lambda: resumed.append(True))
    monkeypatch.setattr(window, "_show_action_error", lambda code, message: errors.append((code, message)))
    return window, runtime, store, record, resumed, errors


def test_continuation_does_not_read_the_summary_being_replaced(tmp_path, monkeypatch):
    from ai_agent.chat.request_builder import read_workspace_chat_history

    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="parallel-summary")
    store.ensure_session()
    before = summary_module.write_workspace_session_summary(store)

    def replacing_summary():
        raise PermissionError("Previous turn is publishing session_summary.json")

    monkeypatch.setattr(store, "load_session_summary", replacing_summary)
    history = read_workspace_chat_history(store, "cv")
    after = summary_module.build_workspace_session_summary(store)
    assert history.summary
    assert (after.id, after.created_at) == (before.id, before.created_at)


def publication_spy(monkeypatch, store):
    indexes, summaries = [], []
    refresh = store.refresh_session_index
    write_summary = workspace_module.write_workspace_session_summary

    def refresh_index():
        indexes.append(store.session_id)
        return refresh()

    def summary(target):
        summaries.append(target.session_id)
        return write_summary(target)

    monkeypatch.setattr(store, "refresh_session_index", refresh_index)
    monkeypatch.setattr(workspace_module, "write_workspace_session_summary", summary)
    return indexes, summaries


def test_approval_publishes_once_with_audit_before_and_after_owner(approval_window, monkeypatch, qtbot):
    window, runtime, store, source, resumed, errors = approval_window
    indexes, summaries = publication_spy(monkeypatch, store)
    apply = runtime.apply_action

    def owner(request):
        # Read the real files at the effect boundary, not mocked append calls.
        assert [row["status"] for row in store.load_actions()] == ["blocked", "approved"]
        assert [row["kind"] for row in store.load_timeline()] == ["action_approval_decision"]
        assert [row["status"] for row in store.load_decision_records()] == ["approved"]
        assert store.load_messages() == []
        assert indexes == summaries == []
        return apply(request)

    monkeypatch.setattr(runtime, "apply_action", owner)
    result = window._approve_action_record(source)
    assert result.status is ActionStatus.APPLIED
    assert len(runtime.applied_requests) == 1 and not errors
    actions = store.load_actions()
    assert [row["status"] for row in actions] == ["blocked", "approved", "applied"]
    assert actions[1]["metadata"]["source_action_record_id"] == source["id"]
    assert actions[2]["metadata"]["source_action_record_id"] == actions[1]["id"]
    assert [row["status"] for row in store.load_decision_records()] == ["approved", "applied"]
    assert [row["kind"] for row in store.load_timeline()] == [
        "action_approval_decision", "action_approve_apply_result",
    ]
    assert indexes == summaries == [store.session_id]
    index = store.load_session_index()
    assert index["action_count"] == 3 and index["decision_count"] == 2
    assert index["session_summary"]["action_count"] == 3
    assert store.load_session_summary()["last_action_summary"] == actions[-1]["summary"]
    qtbot.waitUntil(lambda: resumed == [True])


@pytest.mark.parametrize("failed_status", ["approved", "applied"])
def test_approval_primary_write_failure_preserves_effect_boundary(
    approval_window, monkeypatch, failed_status,
):
    window, runtime, store, source, _resumed, errors = approval_window
    indexes, summaries = publication_spy(monkeypatch, store)
    append = store.append_action_record

    def fail_write(record):
        if record.get("status") == failed_status:
            raise OSError("audit write failed")
        return append(record)

    monkeypatch.setattr(store, "append_action_record", fail_write)
    assert window._approve_action_record(source) is None
    assert errors and errors[0][0] == "agent.workspace.approve_failed"
    assert "audit write failed" in errors[0][1]
    assert len(runtime.applied_requests) == (failed_status == "applied")
    expected = ["blocked"] if failed_status == "approved" else ["blocked", "approved"]
    assert [row["status"] for row in store.load_actions()] == expected
    assert summaries == [store.session_id]
    assert indexes == [store.session_id]
    assert store.load_session_summary()["action_count"] == len(expected)
    assert store.load_session_index()["action_count"] == len(expected)


@pytest.mark.parametrize("suffix", [".json", ".md"])
def test_summary_publication_failure_keeps_result_and_flushes_final_index(
    approval_window, monkeypatch, suffix,
):
    window, runtime, store, source, _resumed, errors = approval_window
    indexes, summaries = publication_spy(monkeypatch, store)
    publish = summary_module.write_text_atomic

    def fail_summary(path, *args, **kwargs):
        if path.name == "session_summary" + suffix:
            raise OSError("summary publication failed")
        return publish(path, *args, **kwargs)

    monkeypatch.setattr(summary_module, "write_text_atomic", fail_summary)
    result = window._approve_action_record(source)
    assert result.status is ActionStatus.APPLIED and not errors
    assert len(runtime.applied_requests) == 1
    assert [row["status"] for row in store.load_actions()] == ["blocked", "approved", "applied"]
    assert [row["status"] for row in store.load_decision_records()] == ["approved", "applied"]
    assert store.load_session_index()["action_count"] == 3
    assert store.load_session_index()["decision_count"] == 2
    assert "summary publication failed" in window.views.status_label.text()
    assert summaries == indexes == [store.session_id]
    store.append_message(role="user", content="after failed summary")
    assert indexes == [store.session_id, store.session_id]
    assert store.load_session_index()["message_count"] == 2


@pytest.mark.parametrize("mode", ["ordinary", "nested", "exception", "explicit"])
def test_index_scope_keeps_appends_immediate_and_flushes_once(tmp_path, monkeypatch, mode):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="index-scope")
    store.ensure_session()
    refreshed = []
    refresh = store.refresh_session_index

    def refresh_index():
        refreshed.append(True)
        return refresh()

    monkeypatch.setattr(store, "refresh_session_index", refresh_index)

    def work():
        with store.defer_session_index_updates():
            store.append_message(role="user", content="immediate audit")
            assert store.load_messages()[0]["content"] == "immediate audit"
            assert refreshed == []
            if mode == "nested":
                with store.defer_session_index_updates():
                    store.append_timeline_event(kind="nested-audit")
                assert refreshed == []
            elif mode == "explicit":
                assert store.refresh_session_index()["message_count"] == 1
                assert refreshed == [True]
            elif mode == "exception":
                raise ValueError("owner failure")

    if mode == "exception":
        with pytest.raises(ValueError, match="owner failure"):
            work()
    else:
        work()
    assert refreshed == [True]
    assert store.load_session_index()["message_count"] == 1
    # The scope does not leave ordinary appends permanently deferred.
    store.append_message(role="assistant", content="after scope")
    assert refreshed == [True, True]
    assert store.load_session_index()["message_count"] == 2


def test_failed_index_flush_keeps_primary_exception_and_future_refresh(tmp_path, monkeypatch):
    store = AgentWorkspaceStore(sessions_root=tmp_path, session_id="failed-flush")
    store.ensure_session()
    refresh = store.refresh_session_index

    def fail_index():
        raise OSError("derived index failed")

    monkeypatch.setattr(store, "refresh_session_index", fail_index)
    with pytest.raises(ValueError, match="primary failure"):
        with store.defer_session_index_updates():
            store.append_message(role="user", content="survives failed index")
            raise ValueError("primary failure")
    assert store.load_messages()[0]["content"] == "survives failed index"
    monkeypatch.setattr(store, "refresh_session_index", refresh)
    store.append_message(role="assistant", content="retry refresh")
    assert store.load_session_index()["message_count"] == 2


def test_stop_during_owner_does_not_resume_but_publishes_terminal_audit(
    approval_window, monkeypatch, qtbot,
):
    window, runtime, store, source, resumed, errors = approval_window
    indexes, summaries = publication_spy(monkeypatch, store)
    apply = runtime.apply_action

    def owner(request):
        window.stop_task()
        return apply(request)

    monkeypatch.setattr(runtime, "apply_action", owner)
    result = window._approve_action_record(source)
    assert result.status is ActionStatus.APPLIED and not errors
    assert window._task_state.phase == "cancelled"
    assert not window._task_state.pending_action_ids and not window._task_state.decisions
    QCoreApplication.processEvents()
    assert not resumed
    assert [row["status"] for row in store.load_actions()] == ["blocked", "approved", "applied"]
    assert indexes == summaries == [store.session_id]
    assert store.load_session_summary()["metadata"]["task_memory"]["phase"] == "cancelled"


@pytest.mark.parametrize("owner_fails", [False, True])
def test_session_change_during_owner_keeps_old_audit_and_new_task_untouched(
    approval_window, monkeypatch, tmp_path, qtbot, owner_fails,
):
    window, runtime, store, source, resumed, errors = approval_window
    indexes, summaries = publication_spy(monkeypatch, store)
    replacement = AgentWorkspaceStore(sessions_root=store.sessions_root, session_id="approval-next")
    from types import SimpleNamespace
    runtime._attachments = {}
    runtime.action_router = SimpleNamespace(adapters={})
    replacement.ensure_session(window._session_metadata())
    apply = runtime.apply_action
    captured = {}

    def owner(request):
        window.conversations._switch(replacement)
        window._task_state.begin(AgentChatRequest("new-task", replacement.session_id, "New goal"), {})
        captured["task"] = window._task_state
        captured["snapshot"] = deepcopy(window._task_state.snapshot())
        captured["status"] = window.views.status_label.text()
        if owner_fails:
            raise RuntimeError("old session owner failed")
        return apply(request)

    monkeypatch.setattr(runtime, "apply_action", owner)
    result = window._approve_action_record(source)
    assert (result is None if owner_fails else result.status is ActionStatus.APPLIED)
    assert not errors
    assert window.store is replacement
    assert window._task_state is captured["task"]
    assert window._task_state.snapshot() == captured["snapshot"]
    assert window.views.status_label.text() == captured["status"]
    QCoreApplication.processEvents()
    assert not resumed
    statuses = ["blocked", "approved"] if owner_fails else ["blocked", "approved", "applied"]
    assert [row["status"] for row in store.load_actions()] == statuses
    assert replacement.load_actions() == [] and replacement.load_messages() == []
    assert summaries == [store.session_id]
    assert indexes == [store.session_id]
    assert store.load_session_summary()["action_count"] == len(statuses)
    assert not replacement.paths.session_summary_json.exists()
