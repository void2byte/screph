"""Independent ordinary chat owners with controlled, cancellable workers."""
from dataclasses import replace
import json
from threading import Event
import time
import os

import pytest

from ai_agent import ActionRequest
from ai_agent.chat.contracts import AgentChatRequest, AgentChatResult
from ai_agent.chat.session_runtime import AgentChatSessionRuntime
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.store import ConversationStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment


@pytest.fixture
def parent_owner(commands, tmp_path, qtbot, monkeypatch):
    from ui_common.application_shutdown import ApplicationShutdownBarrier
    # This suite verifies worker ownership, not the global modal close prompt.
    monkeypatch.setattr(ApplicationShutdownBarrier, "_ask_task_confirmation", lambda *args: True)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("ai_agent.agent.execution_surface", "embedded")
    service = conversation_coordinator()
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "parent-ui.json"))
    service.register(window)
    ConversationStore(window.store).select("codex", "selected-role-model", profile_id="chatgpt")
    request = AgentChatRequest("parent-task", window.store.session_id, "Coordinate work",
        invocation_context={"competence": window.context.competence,
            "allowed_actions": ("canvas.query_elements",)})
    window._task_state.begin(request, {})
    origin = service.origin(window.runtime, ActionRequest("chat.spawn", context=window.context,
        request_id=request.request_id + ":tool"))
    released, entered, results = Event(), [], []

    def stop_and_drain(_window):
        released.set()
        service.cancel_descendants(window)
        owned = [op for op in service._operations.values() if op.parent_session == window.store.session_id]
        qtbot.waitUntil(lambda: all(not op.window.is_chat_busy() for op in owned), timeout=15000)

    qtbot.addWidget(window, before_close_func=stop_and_drain)
    window.show()

    def controlled_run(_self, request, **kwargs):
        entered.append(request)
        while not released.wait(0.01):
            if kwargs["should_stop"]():
                result = AgentChatResult(request.request_id, request.session_id, "cancelled")
                results.append(result)
                return result
        result = AgentChatResult(request.request_id, request.session_id, "completed",
            answer="Child answer for " + request.text)
        results.append(result)
        return result

    monkeypatch.setattr(AgentChatSessionRuntime, "run", controlled_run)
    yield window, service, origin, released, entered, results
    released.set()
    service.cancel_descendants(window)
    operations = [op for op in service._operations.values() if op.parent_session == window.store.session_id]
    for op in operations:
        op.window.stop_task()
    qtbot.waitUntil(lambda: all(not op.window.is_chat_busy() for op in operations), timeout=15000)
    service._settle()
    for op in operations:
        service.unregister(op.window)
        op.window.close()
    service.unregister(window)
    window._task_state.cancel()
    window.close()


def test_two_child_owners_save_history_and_preserve_parent_model_and_composer(parent_owner, qtbot):
    parent, service, origin, release, entered, _ = parent_owner
    original_store, original_runtime = parent.store, parent.runtime
    parent.views.task_edit.setPlainText("My unsent draft")
    first = service.submit(origin, "spawn", {"message": "First job", "label": "First child"})
    second = service.submit(origin, "spawn", {"message": "Second job", "label": "Second child"})
    qtbot.waitUntil(lambda: len(entered) == 2, timeout=15000)
    children = [service._operations[row["operation_id"]].window for row in (first, second)]
    assert parent.store is original_store and parent.runtime is original_runtime
    assert parent.views.task_edit.toPlainText() == "My unsent draft"
    assert children[0].runtime is not children[1].runtime and all(child.runtime is not parent.runtime for child in children)
    assert children[0].runtime.action_router.adapters["selector_commands"] is not parent.runtime.action_router.adapters["selector_commands"]
    for child, sent in zip(children, entered):
        assert child.runtime.action_router.adapters["selector_commands"].canvas is parent.runtime.action_router.adapters["selector_commands"].canvas
        binding = ConversationStore(child.store).read()
        assert binding["model_id"] == "selected-role-model" and binding["native_thread_id"] == ""
        assert sent.backend_context.model_id == "selected-role-model"
        assert sent.metadata["task_mode"] == "manual"
        assert set(sent.invocation_context["allowed_actions"]) <= {"canvas.query_elements"}
        assert child.store.load_session_index()["metadata"]["parent_session_id"] == parent.store.session_id
    assert first["session_id"] not in {row["session_id"] for row in parent.store.list_sessions()}
    assert children[0].store.sessions_root == parent.store.paths.session_dir / "subagents"
    assert set(service.protected_session_ids(children[0].store.sessions_root)) >= {first["session_id"], second["session_id"]}
    release.set()
    qtbot.waitUntil(lambda: all(service.status(origin, row["operation_id"])["terminal"] for row in (first, second)), timeout=15000)
    for row in (first, second):
        status = service.status(origin, row["operation_id"])
        assert status["state"] == "completed" and status["cleanup_complete"]
        assert status["answer"].startswith("Child answer for ")
        child = service._operations[row["operation_id"]].window
        assert [m["role"] for m in child.store.load_messages()] == ["user", "assistant"]
        assert child._coordination_managed is True
        assert child._coordination_allowed_actions == ()
        assert child._coordination_child_private is True
        assert child._coordination_history_read_only is True
        assert service.read_chat(origin, row["session_id"])["messages"][-1]["role"] == "assistant"
    assert parent.store.load_messages() == []


def test_busy_foreign_scope_self_send_and_noncurrent_origin_are_rejected(parent_owner, qtbot, tmp_path):
    parent, service, origin, _, entered, _ = parent_owner
    spawned = service.submit(origin, "spawn", {"message": "Wait here"})
    qtbot.waitUntil(lambda: bool(entered), timeout=15000)
    with pytest.raises(ValueError, match="chat.target_busy"):
        service.preview(origin, "send", {"session_id": spawned["session_id"], "message": "Second"})
    with pytest.raises(ValueError, match="chat.cycle_blocked"):
        service.preview(origin, "send", {"session_id": parent.store.session_id, "message": "Self"})
    foreign = AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False)
    foreign.ensure_session({"project_path": str(tmp_path / "foreign.json"), "competence": parent.context.competence})
    with pytest.raises(ValueError, match="chat.scope_mismatch"):
        service.read_chat(origin, foreign.session_id)
    with pytest.raises(ValueError, match="chat.origin_unavailable"):
        service.origin(parent.runtime, ActionRequest("chat.spawn", context=parent.context, request_id="parent-task-forged"))


def test_dialogue_of_a_connected_agent_is_listed_by_its_agent_and_stays_closed(parent_owner):
    parent, service, origin, _, _, _ = parent_owner
    store = AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False)
    store.ensure_session({**parent._session_metadata(), "root_session_id": parent.store.session_id})
    store.append_message(role="user", content="Shorten the box")
    ConversationStore(store).bind_external("k7m2q9", agent="claude-code", client_session="a" * 32)
    row = next(row for row in service.list_chats(origin)["chats"] if row["session_id"] == store.session_id)
    assert (row["external_agent"], row["label"]) == ("claude-code", "Claude Code")
    assert not row["can_read"] and not row["can_send"] and row["send_blocked_by"] == "chat.external_owner"
    assert "waiting" not in row and "queue_held" not in row and "busy" not in row
    assert not service.list_chats(origin, query="Shorten")["chats"]
    with pytest.raises(ValueError, match="chat.external_owner"):
        service.read_chat(origin, store.session_id)
    with pytest.raises(ValueError, match="chat.external_owner"):
        service.preview(origin, "send", {"session_id": store.session_id, "message": "Do this too"})


def test_a_child_of_a_dialogue_with_a_connected_agent_gets_an_engine_of_screph(parent_owner):
    parent, service, origin, _, _, _ = parent_owner
    ConversationStore(parent.store).bind_external("k7m2q9", agent="claude-code", client_session="a" * 32)
    row = service.submit(origin, "spawn", {"message": "Count the buttons"})
    child = service._operations[row["operation_id"]].store
    assert ConversationStore(child).read()["backend_id"] == "custom"


def test_parent_stop_cancels_exact_child_and_late_result_cannot_publish_answer(parent_owner, qtbot):
    parent, service, origin, _, entered, _ = parent_owner
    row = service.submit(origin, "spawn", {"message": "Cancel me"})
    qtbot.waitUntil(lambda: bool(entered), timeout=15000)
    op = service._operations[row["operation_id"]]
    service.cancel_descendants(parent)
    qtbot.waitUntil(lambda: service.status(origin, row["operation_id"])["terminal"], timeout=15000)
    assert service.status(origin, row["operation_id"])["state"] == "cancelled"
    late = AgentChatResult(op.request_id, op.session_id, "completed", answer="Late success")
    service.observe_result(op.window, late)
    assert service.status(origin, row["operation_id"])["answer"] == ""
    assert not service.protected_session_ids(parent.store.sessions_root)


def test_read_chat_preserves_text_and_project_values_without_transferring_attachments_or_authority(parent_owner):
    parent, service, origin, _, _, _ = parent_owner
    text = r"token=secret123 hello C:\Users\Имя Фамилия\Проект\кадр.png"
    facts = {"image_ref": r"C:\Users\Имя Фамилия\кадр.png", "frame": {"asset_id": "f1"}, "access_token": "fixture"}
    parent.store.append_message(role="user", content=text, metadata={
        "access_token": "hidden", "attachments": ["private.png"], "grant": "not-authority"})
    parent.store.append_message(role="user", content="A project object", metadata={
        "objects": [{"number": 1, "kind": "frame", "label": "Frame", "facts": facts}]})
    parent.store.append_message(role="tool", content="private tool transcript")
    output = service.read_chat(origin, parent.store.session_id)
    assert output["untrusted_text"] is True
    first, second = output["messages"]
    assert first["text"] == text
    assert json.loads(second["text"].splitlines()[2])["facts"] == facts
    assert "metadata" not in first and "metadata" not in second
    assert "private.png" not in str(output) and "not-authority" not in str(output)
    assert service.history_projection(parent.store.session_id, requester=parent) == {}


def test_terminal_middle_operation_does_not_hide_or_abandon_active_grandchild(parent_owner, qtbot, monkeypatch):
    parent, service, origin, _, entered, _ = parent_owner
    middle_release = Event()

    def nested_run(_self, request, **kwargs):
        entered.append(request)
        while not (request.text == "Middle" and middle_release.is_set()):
            if kwargs["should_stop"]():
                return AgentChatResult(request.request_id, request.session_id, "cancelled")
            time.sleep(0.01)
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Middle done")

    monkeypatch.setattr(AgentChatSessionRuntime, "run", nested_run)
    first = service.submit(origin, "spawn", {"message": "Middle"})
    middle = service._operations[first["operation_id"]]
    qtbot.waitUntil(lambda: len(entered) == 1, timeout=15000)
    child_origin = service.origin(middle.window.runtime, ActionRequest("agent.subagents.spawn",
        context=middle.window.context, request_id=middle.request_id + ":child"))
    second = service.submit(child_origin, "spawn", {"message": "Grandchild"})
    grandchild = service._operations[second["operation_id"]]
    qtbot.waitUntil(lambda: len(entered) == 2, timeout=15000)
    middle_release.set()
    qtbot.waitUntil(lambda: (service._settle() or middle.state == "completed"), timeout=15000)
    assert not service.status(origin, first["operation_id"])["cleanup_complete"]
    service.cancel_descendants(parent)
    qtbot.waitUntil(lambda: service.status(origin, first["operation_id"])["cleanup_complete"], timeout=15000)
    assert grandchild.state == "cancelled"
    assert not grandchild.window.is_chat_busy()
    service.unregister(grandchild.window)
    grandchild.window.close()


def test_private_transcript_pagination_and_reopen_has_no_execution_authority(parent_owner, qtbot):
    parent, service, origin, release, entered, _ = parent_owner
    row = service.submit(origin, "spawn", {"message": "Private history", "label": "Child"})
    op = service._operations[row["operation_id"]]
    qtbot.waitUntil(lambda: bool(entered), timeout=15000)
    release.set()
    qtbot.waitUntil(lambda: service.status(origin, row["operation_id"])["terminal"], timeout=15000)
    op.store.append_message(role="assistant", content="x" * 21000)
    first = service.read_chat(origin, op.session_id, offset=2)
    assert first["truncated"] and first["next_offset"] == 2 and first["next_text_offset"] == 6000
    assert first["messages"][0]["truncated"]
    second = service.read_chat(origin, op.session_id, offset=first["next_offset"], text_offset=first["next_text_offset"])
    assert second["messages"][0]["text_offset"] == 6000
    service._operations.pop(op.operation_id)
    service.unregister(op.window)
    op.window.close()
    rows = service.subagents(parent)
    assert rows[0]["state"] == "completed" and rows[0]["cleanup_complete"]
    assert service.read_chat(origin, op.session_id, offset=2)["messages"][0]["text"] == "x" * 6000
    reopened = service.open_child(parent, rows[0]["operation_id"])
    assert reopened.store.session_id == op.session_id
    assert reopened.runtime is not op.window.runtime
    assert reopened._coordination_allowed_actions == ()
    assert reopened._coordination_history_read_only is True
    assert reopened._task_state.request is None
    assert not reopened.isVisible()
    assert len(reopened.store.load_messages()) == 3
    assert reopened in service._history_owners.values()
    service.release_child(parent, rows[0]["operation_id"])
    assert not reopened.isVisible()
    service.unregister(reopened)
    reopened.close()


def test_unrestricted_origin_gets_finite_tools_but_explicit_empty_policy_and_stop_revoke_authority(parent_owner):
    parent, service, _, _, _, _ = parent_owner
    current = parent._task_state.request
    parent._task_state.request = replace(current, invocation_context={"competence": parent.context.competence})
    action = ActionRequest("agent.subagents.spawn", context=parent.context, request_id=current.request_id + ":tools")
    unrestricted = service.origin(parent.runtime, action)
    assert "canvas.query_elements" in unrestricted.allowed_actions
    assert len(unrestricted.allowed_actions) < 1000
    parent._task_state.request = replace(current, invocation_context={"allowed_actions": [],
        "policy_gates": {"enforce_allowed_actions": True}})
    empty = service.origin(parent.runtime, action)
    assert empty.allowed_actions == ()
    parent._task_state.cancel()
    with pytest.raises(ValueError, match="chat.origin_changed"):
        service.list_chats(empty)
    with pytest.raises(ValueError, match="chat.origin_unavailable"):
        service.origin(parent.runtime, action)


def test_large_persisted_answer_has_explicit_read_reference_without_data_loss(parent_owner, qtbot, monkeypatch):
    parent, service, origin, _, _, _ = parent_owner
    answer = r"token=secret123 C:\Projects\A\input.png " + "A" * 18000 + r" token=fixture " + "B" * 7500
    monkeypatch.setattr(AgentChatSessionRuntime, "run", lambda _self, request, **kwargs:
        AgentChatResult(request.request_id, request.session_id, "completed", answer=answer))
    label = r"C:\Projects\A\input.png token=fixture"
    row = service.submit(origin, "spawn", {"message": "Long answer", "label": label})
    qtbot.waitUntil(lambda: service.status(origin, row["operation_id"])["terminal"], timeout=15000)
    status = service.status(origin, row["operation_id"])
    listed = next(item for item in service.subagents(parent) if item["operation_id"] == row["operation_id"])
    assert listed["label"] == label
    assert status["answer_truncated"] and status["answer"] == answer[:18000]
    reference = dict(status["read_ref"])
    assert reference["text_offset"] == 18000
    parts = [status["answer"]]
    while True:
        page = service.read_chat(origin, **reference)
        parts.extend(message["text"] for message in page["messages"])
        if not page["truncated"]:
            break
        reference.update(offset=page["next_offset"], text_offset=page["next_text_offset"])
    assert "".join(parts) == answer
    with pytest.raises(ValueError, match="chat.operation_not_owned"):
        service.read_chat(origin, **{**reference, "operation_id": "0" * 32})
    with pytest.raises(ValueError, match="chat.answer_changed"):
        service.read_chat(origin, **{**reference, "message_id": "wrong"})


def test_history_bound_keeps_active_private_child_even_after_older_catalog_exceeds_limit(parent_owner, qtbot):
    parent, service, origin, _, entered, _ = parent_owner
    directory = parent.store.paths.session_dir / "subagents"
    for index in range(129):
        store = AgentWorkspaceStore(sessions_root=directory, mirror_project_history=False)
        store.ensure_session({"parent_session_id": parent.store.session_id,
            "root_session_id": parent.store.session_id, "coordination_child": True,
            "competence": parent.context.competence, "label": str(index)})
        # Even a clock-skewed historical directory cannot hide active work.
        os.utime(store.paths.session_dir, (2000000000 + index, 2000000000 + index))
    row = service.submit(origin, "spawn", {"message": "Active beyond bound"})
    qtbot.waitUntil(lambda: bool(entered), timeout=15000)
    rows = service.subagents(parent)
    assert len(rows) == 128
    assert any(item["operation_id"] == row["operation_id"] for item in rows)
    assert service.read_chat(origin, row["session_id"])["messages"][0]["text"] == "Active beyond bound"


def test_passive_cache_acquisition_protects_returned_owner_until_release(qapp, qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from ai_agent.conversations import coordination
    service = coordination.ConversationCoordinator(qapp)
    monkeypatch.setattr(coordination, "owner_drained", lambda window: True)
    for index in range(32):
        window = QWidget()
        qtbot.addWidget(window)
        monkeypatch.setattr(window, "isVisible", lambda: True)
        service._history_owners[index] = window
    acquired = QWidget()
    qtbot.addWidget(acquired)
    service._history_owners["new"] = acquired
    service._evict(protected_window=acquired)
    assert service._history_owners["new"] is acquired
    assert len(service._history_owners) == 33
    service._evict()  # Viewer release removes the acquisition pin.
    assert "new" not in service._history_owners
    service.deleteLater()


def test_operation_eviction_keeps_window_referenced_by_newer_operation(qapp, qtbot, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QWidget
    from ai_agent.conversations import coordination
    service = coordination.ConversationCoordinator(qapp)
    monkeypatch.setattr(coordination, "owner_drained", lambda window: True)
    reused, filler = QWidget(), QWidget()
    qtbot.addWidget(reused)
    qtbot.addWidget(filler)
    closed = []
    monkeypatch.setattr(reused, "close", lambda: closed.append(True))
    store = SimpleNamespace(sessions_root=tmp_path, load_session_metadata=lambda: {})
    for index in range(129):
        window = reused if index in {0, 128} else filler
        op = coordination._Operation(str(index), "parent", "task", 0, "root", str(index), window, store,
            state="completed", created_owner=index in {0, 128}, family_root=str(tmp_path))
        service._operations[str(index)] = op
    service._evict()
    assert "0" not in service._operations and "128" in service._operations
    assert not closed
    assert service._operations["128"].created_owner
    guarded = replace(service._operations["128"], operation_id="draining")
    service._operations = {"draining": guarded, **service._operations}
    monkeypatch.setattr(coordination, "owner_drained", lambda window: window is not reused)
    service._evict()
    assert "draining" in service._operations and not closed
    active = service._operations["128"]
    active.state = "running"
    active.store = SimpleNamespace(sessions_root=tmp_path / "subagents", load_session_metadata=lambda: {})
    active.parent_root = str(tmp_path.resolve())
    assert set(service.protected_session_ids(tmp_path)) == {"root", "parent"}
    assert service.protected_session_ids(tmp_path / "subagents") == ("128",)
    service.deleteLater()
