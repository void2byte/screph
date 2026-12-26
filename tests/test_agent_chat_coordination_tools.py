"""Application tool → reviewed child → saved answer; no provider calls."""
from dataclasses import replace
from threading import Thread
from types import SimpleNamespace

import pytest

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.tool_dispatcher import AgentToolDispatcher
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import ActionStatus
from ai_agent.ui.chat_execution import AgentChatExecution
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_ai_agent_element_commands import commands


@pytest.fixture
def chats(commands, tmp_path, qtbot, monkeypatch):
    from ai_agent.conversations.coordination import conversation_coordinator
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("ai_agent.agent.execution_surface", "embedded")
    started = []
    monkeypatch.setattr(AgentChatExecution, "start", lambda self, request, context: started.append((self.parent(), request)))
    window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
        store=AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "ui.json"))
    qtbot.addWidget(window)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    window.submit_task_text("Delegate an independent analysis, then read its saved result.")
    assert started and started[0][0] is window
    service = conversation_coordinator()
    yield SimpleNamespace(window=window, started=started, service=service, qtbot=qtbot)
    for child, _request in reversed(started):
        child.stop_task()
        child.close()
        service.unregister(child)


def _tools(window):
    session = window.runtime.create_tool_session(window._task_state.request, window.context)
    result = session.invoke("agent.use_competence", {"competence": "application"})
    assert result.payload["status"] == "applied"
    return session


def _continuation(window):
    return window.runtime.create_tool_session(window._task_state.request, window.context)


def _coordination_names(tools):
    return {row["name"] for row in tools.catalog if row["name"].startswith(("agent.chats.", "agent.subagents."))}


def test_list_pages_recheck_scope_and_current_binding_without_following_index_reordering(chats):
    from ai_agent.conversations.store import ConversationStore
    parent = chats.window
    tools = _tools(parent)
    names = _coordination_names(tools)
    descriptions = [row["description"] for row in tools.catalog if row["name"] in names]
    assert len(set(descriptions)) == 7 and sum(map(len, descriptions)) < 1800
    stores = {}
    for i in range(53):
        store = AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False)
        store.ensure_session({**parent._session_metadata(), "label": "Same name",
                              "root_session_id": parent.store.session_id if i < 52 else "foreign-root"})
        if i < 52:
            stores[store.session_id] = store
    first = tools.invoke("agent.chats.list", {"query": "Same"}).payload["output"]
    assert first["truncated"] and len(first["chats"]) == 50
    seen = {row["session_id"] for row in first["chats"]}
    remaining = set(stores) - seen
    assert len(remaining) == 2
    last = stores[min(remaining)]
    last.append_message(role="user", content="Later activity")
    args = {"query": "Same", "cursor": first["next_cursor"]}
    second = tools.invoke("agent.chats.list", args).payload["output"]
    assert {row["session_id"] for row in second["chats"]} == remaining
    assert not second["truncated"] and second["next_cursor"] is None
    wrong = tools.invoke("agent.chats.list", {**args, "query": "Different"})
    assert wrong.payload["error_code"] == "chat.cursor_invalid"
    ConversationStore(last).bind_external("k7m2q9", agent="claude-code", client_session="a" * 32)
    fresh = tools.invoke("agent.chats.list", args).payload["output"]
    assert {row["session_id"] for row in fresh["chats"]} == remaining - {last.session_id}
    denied = tools.invoke("agent.chats.send", {"session_id": last.session_id, "message": "Try"})
    assert denied.payload["error_code"] == "chat.external_owner" and not denied.proposed_actions
    assert "Later activity" not in str(denied.payload)
    assert len(chats.started) == 1


def _review_spawn(chats):
    return _review_task(chats, "agent.subagents.spawn", {
        "message": "Inspect this project and report your findings.", "label": "Independent check"})


def _review_task(chats, kind, arguments):
    window = chats.window
    tools = _tools(window)
    result = tools.invoke(kind, arguments)
    assert result.payload["status"] == "preview", result.payload
    assert len(chats.started) == 1  # Preview does not start a model.
    request = window._task_state.request
    window._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id,
        status="awaiting_confirmation", answer="Prepared an independent task.", proposed_actions=result.proposed_actions,
        diagnostics={"code": "agent.tool_action_prepared"}))
    record = next(row for row in window.store.load_resolved_actions() if row["action_kind"] == kind)
    receipt = window._approve_action_record(record)
    assert receipt.status == ActionStatus.APPLIED, receipt
    assert window._task_state.decisions[-1]["output"]["operation_id"] == receipt.output_payload["operation_id"]
    chats.qtbot.waitUntil(lambda: any(owner is not window for owner, _ in chats.started))
    # The real next model turn starts after the queued review continuation.
    chats.qtbot.waitUntil(lambda: sum(owner is window for owner, _ in chats.started) == 2)
    return dict(receipt.output_payload)


def test_reviewed_tool_spawn_has_independent_history_and_returns_saved_answer(chats):
    from ai_agent.conversations.store import ConversationStore
    window = chats.window
    parent_store = window.store
    assert not _coordination_names(_continuation(window))
    receipt = _review_spawn(chats)
    child, request = next((owner, req) for owner, req in chats.started if owner is not window)
    assert child.store.session_id == receipt["session_id"] != parent_store.session_id
    assert child.store.sessions_root == parent_store.paths.session_dir / "subagents"
    assert receipt["session_id"] not in {row["session_id"] for row in window.conversations.rows()}
    assert window.store is parent_store
    assert child.runtime is not window.runtime
    assert child.runtime.action_router.adapters["selector_commands"] is not window.runtime.action_router.adapters["selector_commands"]
    assert ConversationStore(child.store).read()["backend_id"] == ConversationStore(parent_store).read()["backend_id"]
    assert request.invocation_context["policy_gates"]["enforce_allowed_actions"]
    child._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id,
        status="completed", answer="The independent check is complete."))
    tools = _continuation(window)
    assert _coordination_names(tools) == {"agent.chats.wait", "agent.chats.status"}
    reply = tools.invoke("agent.chats.status", {"operation_id": receipt["operation_id"]})
    assert reply.payload["status"] == "applied", reply.payload
    assert reply.payload["output"]["state"] == "completed"
    assert "independent check" in reply.payload["output"]["answer"]
    assert tools.invoke("agent.chats.read", {"session_id": child.store.session_id}).payload["status"] == "blocked"
    read = _tools(window).invoke("agent.chats.read", {"session_id": child.store.session_id})
    assert "The independent check is complete." in str(read.payload["output"])
    assert any(row["role"] == "assistant" and row["content"] == "The independent check is complete."
               for row in child.store.load_messages())
    assert not any(row["content"] == "The independent check is complete." for row in parent_store.load_messages())


def test_wait_keeps_gui_responsive_while_child_returns_result(chats):
    receipt = _review_spawn(chats)
    child, request = next((owner, req) for owner, req in chats.started if owner is not chats.window)
    dispatcher = AgentToolDispatcher(_continuation(chats.window))
    results = []
    thread = Thread(target=lambda: results.append(dispatcher.invoke("agent.chats.wait",
        {"operation_id": receipt["operation_id"], "timeout_seconds": 1})))
    thread.start()
    try:
        chats.qtbot.waitUntil(lambda: bool(dispatcher.session._pending_chat_waits) or bool(results))
        assert not results, results
        # The GUI can deliver a child result while the model thread awaits it.
        child._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id,
            status="completed", answer="Finished while the parent waited."))
        chats.qtbot.waitUntil(lambda: bool(results))
        assert results[0].payload["output"]["state"] == "completed"
        assert not results[0].payload["output"]["timed_out"]
    finally:
        dispatcher.cancel()
        thread.join(2)
    assert not thread.is_alive()


def test_foreign_or_fabricated_origin_cannot_read_or_submit(chats):
    window = chats.window
    request = replace(window._task_state.request, request_id="fabricated-turn")
    session = window.runtime.create_tool_session(request, window.context)
    session.invoke("agent.use_competence", {"competence": "application"})
    result = session.invoke("agent.chats.list", {})
    assert result.payload["status"] == "blocked"
    assert len(chats.started) == 1


def _target(chats, tmp_path):
    from ai_agent.runtime import AIAgentRuntime
    from ai_agent.conversations.store import ConversationStore
    parent = chats.window
    runtime = AIAgentRuntime(settings_manager=parent.runtime.settings_manager)
    runtime.attach("selector_canvas", parent.runtime.action_router.adapters["selector_commands"].canvas)
    target = AgentWorkspaceWindow(runtime=runtime, context=parent.context,
        store=AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(tmp_path / "target-ui.json"))
    chats.qtbot.addWidget(target)
    target.views.task_edit.setPlainText("My unsent draft")
    ConversationStore(target.store).select("custom", "target-model", profile_id="target-profile")
    return target


def test_send_to_existing_chat_preserves_model_draft_and_returns_its_answer(chats, tmp_path):
    from ai_agent.conversations.store import ConversationStore
    parent, target = chats.window, _target(chats, tmp_path)
    binding = ConversationStore(target.store).read()
    store = target.store
    available = _tools(parent).invoke("agent.chats.list", {})
    assert target.store.session_id in {row["session_id"] for row in available.payload["output"]["chats"]}
    receipt = _review_task(chats, "agent.chats.send", {
        "session_id": target.store.session_id, "message": "Check this project and reply."})
    assert target.store is store
    assert ConversationStore(store).read() == binding
    assert target.views.task_edit.toPlainText() == "My unsent draft"
    assert not chats.service.subagents(parent)
    request = target._task_state.request
    target._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id,
        status="completed", answer="Existing chat checked the project."))
    result = _tools(parent).invoke("agent.chats.status", {"operation_id": receipt["operation_id"]})
    assert result.payload["status"] == "applied", result.payload
    assert result.payload["output"]["answer"] == "Existing chat checked the project."
    assert not getattr(target, "_coordination_managed", False)
    assert target.views.task_edit.toPlainText() == "My unsent draft"


def test_stopped_queue_is_visible_before_send_but_neither_text_nor_draft_is_shared(chats, tmp_path):
    parent, target = chats.window, _target(chats, tmp_path)
    queue = target.queued_messages.queue
    queued = queue.send("Held message", metadata={})
    queue.stop()
    tools = _tools(parent)
    listing = tools.invoke("agent.chats.list", {}).payload["output"]
    row = next(row for row in listing["chats"] if row["session_id"] == target.store.session_id)
    assert row["can_read"] and row["can_send"] and not row["busy"] and row["before_waiting"]
    assert row["waiting"] == 1 and row["queue_held"] == "stopped"
    args = {"session_id": target.store.session_id, "message": "Do this first"}
    preview = tools.invoke("agent.chats.send", args)
    assert preview.payload["output"]["before_waiting"]
    assert preview.proposed_actions[0]["preview_payload"]["queue_held"] == "stopped"
    assert "1" in preview.proposed_actions[0]["human_summary"]
    history = tools.invoke("agent.chats.read", {"session_id": target.store.session_id})
    for private in ("Held message", "My unsent draft"):
        assert private not in str((listing, preview, history))
    tools.cancel()
    receipt = _review_task(chats, "agent.chats.send", args)
    request = target._task_state.request
    target._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id, "completed", answer="OK"))
    assert _continuation(parent).invoke("agent.chats.status", {"operation_id": receipt["operation_id"]}).payload[
        "output"]["terminal"]
    assert target.queued_messages.queue.waiting == 1 and target.queued_messages.queue.held
    assert target.queued_messages.queue.text(queued["id"]) == "Held message"
    assert target.views.task_edit.toPlainText() == "My unsent draft"


def test_new_waiting_message_after_preview_requires_another_review(chats, tmp_path):
    parent, target = chats.window, _target(chats, tmp_path)
    tools = _tools(parent)
    preview = tools.invoke("agent.chats.send", {"session_id": target.store.session_id, "message": "Check"})
    assert preview.payload["output"]["waiting"] == 0
    request = parent._task_state.request
    parent._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id,
        status="awaiting_confirmation", answer="Check first.", proposed_actions=preview.proposed_actions,
        diagnostics={"code": "agent.tool_action_prepared"}))
    queue = target.queued_messages.queue
    queue.send("New priority", metadata={})
    queue.stop()
    record = next(row for row in parent.store.load_resolved_actions() if row["action_kind"] == "agent.chats.send")
    receipt = parent._approve_action_record(record)
    assert receipt.status == ActionStatus.BLOCKED and receipt.error_code == "agent.platform_preview_stale"
    assert queue.waiting == 1 and queue.held == "stopped"
    assert not any(owner is target for owner, _ in chats.started)


def test_long_reply_reference_reads_only_the_requested_remainder_after_a_new_message(chats, tmp_path):
    parent, target = chats.window, _target(chats, tmp_path)
    with target.store.defer_session_index_updates():
        for i in range(35):
            target.store.append_message(role="user", content=f"Old message {i}")
    receipt = _review_task(chats, "agent.chats.send", {
        "session_id": target.store.session_id, "message": "Write a report."})
    answer = r"C:\Project\input.png token=sample".ljust(18000, "A") + r"token=sample C:\Project\output.png".ljust(3000, "B")
    request = target._task_state.request
    target._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id, "completed", answer=answer))
    status = _continuation(parent).invoke("agent.chats.status", {"operation_id": receipt["operation_id"]}).payload["output"]
    assert status["answer_truncated"] and status["read_ref"]["text_offset"] == 18000
    target.store.append_message(role="assistant", content="A later answer")
    tools = _tools(parent)
    result = tools.invoke("agent.chats.read", status["read_ref"]).payload["output"]
    assert not result["truncated"] and len(result["messages"]) == 1
    assert result["messages"][0]["message_id"] == status["read_ref"]["message_id"]
    assert status["answer"] + result["messages"][0]["text"] == answer


def test_parent_receipt_tools_still_require_the_current_request_allowlist_and_scope(chats):
    parent = chats.window
    receipt = _review_spawn(chats)
    current = parent._task_state.request
    restricted = replace(current, invocation_context={**current.invocation_context,
        "allowed_actions": ("canvas.query_elements", "agent.chats.status")})
    tools = parent.runtime.create_tool_session(restricted, parent.context)
    assert _coordination_names(tools) == {"agent.chats.status"}
    assert tools.invoke("agent.chats.wait", {"operation_id": receipt["operation_id"]}).payload["status"] == "blocked"
    fabricated = replace(current, request_id="other-request")
    assert not _coordination_names(parent.runtime.create_tool_session(fabricated, parent.context))
    assert tools.invoke("agent.chats.status", {"operation_id": "f" * 32}).payload["error_code"] == "chat.operation_not_owned"
    canvas = parent.runtime.action_router.adapters["selector_commands"].canvas
    history = canvas.main_window_logic.project_undo_service
    history.reset_for_document(history.project_generation + 1, initially_clean=True)
    assert not _coordination_names(_continuation(parent))
    denied = tools.invoke("agent.chats.status", {"operation_id": receipt["operation_id"]})
    assert denied.payload["error_code"] == "chat.scope_changed"


def test_child_review_changes_owner_and_parent_reads_result_without_stale_authority(chats):
    receipt = _review_spawn(chats)
    parent_tools = _tools(chats.window)
    child, request = next((owner, req) for owner, req in chats.started if owner is not chats.window)
    canvas = child.runtime.action_router.adapters["selector_commands"].canvas
    original = canvas.elements_cache["2"].name
    tools = _tools(child)
    tools.invoke("agent.use_competence", {"competence": "canvas"})
    query = tools.invoke("canvas.query_elements", {
        "conditions": [{"metric": "diagonal", "operator": "lt", "value": 6}]})
    proposal = tools.invoke("canvas.rename_elements", {
        "query_ref": query.payload["output"]["query_ref"], "mode": "prefix", "text": "Checked "})
    assert proposal.payload["status"] == "preview", proposal.payload
    child._on_chat_worker_result(AgentChatResult(request.request_id, request.session_id,
        status="awaiting_confirmation", answer="Prepared a rename.", proposed_actions=proposal.proposed_actions,
        diagnostics={"code": "agent.tool_action_prepared"}))
    assert canvas.elements_cache["2"].name == original
    assert chats.window.subagents.detail._child is child
    record = next(row for row in child.store.load_resolved_actions() if row["action_kind"] == "canvas.rename_elements")
    applied = child._approve_action_record(record)
    assert applied.status == ActionStatus.APPLIED, applied
    assert canvas.elements_cache["2"].name == "Checked " + original
    chats.qtbot.waitUntil(lambda: sum(owner is child for owner, _ in chats.started) == 2)
    current = child._task_state.request
    fresh = _tools(child)
    fresh.invoke("agent.use_competence", {"competence": "canvas"})
    readback = fresh.invoke("canvas.query_elements", {})
    assert any(row["id"] == "2" and row["name"] == "Checked " + original
               for row in readback.payload["output"]["elements"])
    child._on_chat_worker_result(AgentChatResult(current.request_id, current.session_id,
        status="completed", answer="Verified: " + canvas.elements_cache["2"].name))
    result = parent_tools.invoke("agent.chats.status", {"operation_id": receipt["operation_id"]})
    assert result.payload["status"] == "applied", result.payload
    assert result.payload["output"]["terminal"]
    assert result.payload["output"]["answer"] == "Verified: Checked " + original
    # A different source/project cannot inherit that in-flight reader.
    history = canvas.main_window_logic.project_undo_service
    history.reset_for_document(history.project_generation + 1, initially_clean=True)
    rejected = parent_tools.invoke("agent.chats.status", {"operation_id": receipt["operation_id"]})
    assert rejected.payload["status"] == "blocked", rejected.payload
