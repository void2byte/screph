"""Application task identity survives reuse, cleanup, and actual Qt close."""
from copy import deepcopy
from datetime import datetime
import json
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.external.bootstrap import ApplicationControl
from ai_agent.external.client import ScrephClient
from ai_agent.external.control_tasks import terminal_receipt, MAX_TERMINAL_RECEIPT_BYTES
from ai_agent.ui.chat_execution import AgentChatExecution
from runtime.agent_hosts.mcp_server import McpCall, McpClient
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, remote, payload

AGENT = McpCall(McpClient("Codex", "a" * 32))
OTHER = McpCall(McpClient("claude-code", "b" * 32))


@pytest.fixture
def broker(commands, qtbot, tmp_path, monkeypatch, qapp):
    import ai_agent.ui.selector_integration as integration
    from ai_agent.ui import agent_messages

    # Each broker uses a separate configuration directory and conversation service.
    monkeypatch.setattr(agent_messages, "_messages", None)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    monkeypatch.setattr(commands.runtime, "run_chat_request", lambda request, **_: AgentChatResult(
        request.request_id, request.session_id, "completed", answer="Saved result"))
    application = QObject()
    application.app, application.settings_manager = qapp, commands.settings
    directory = tmp_path / "control"
    directory.mkdir()
    control = ApplicationControl(application, directory)
    control.mark_ready()
    owner = object()
    monkeypatch.setattr(control, "_selector", lambda: owner)
    monkeypatch.setattr(integration, "ensure_selector_agent_runtime", lambda _: commands.runtime)
    monkeypatch.setattr(integration, "build_selector_context", lambda _: commands.context)
    yield control
    windows = [shown.window for shown in control._windows]
    control.close()
    qtbot.waitUntil(lambda: not control._cleanup.is_alive(), timeout=20000)
    for window in windows:
        window.stop_task()
        qtbot.waitUntil(lambda: window.controlled_workspace_ready()["drained"], timeout=20000)
        window.views.task_edit.clear()  # Explicit test-fixture draft disposal after assertions.
        window.views.frame_attachment.clear()
        window.close()


def ask(broker, qtbot, operation, received=AGENT, **arguments):
    """A call of an agent, as the server makes it: outside of the GUI thread."""
    return remote(qtbot, lambda: broker.call(operation, arguments, received))


def admit(broker, qtbot, key, received=AGENT, **extra):
    return ask(broker, qtbot, "screph_app_open_task", received, **{
        "idempotency_key": key, "objective": "Inspect " + key, "execution": "embedded", "mode": "manual",
        "artifact_consent": False, **extra})


def stop(broker, state):
    return broker.call("screph_app_cancel_task", {"task_id": state["control_task_id"]}, AGENT)


def connected(qtbot, window):
    """The session of the task, once an agent can call it."""
    session = window._chat_execution.external
    qtbot.waitUntil(lambda: session.bundle is not None and session.server._server.started, timeout=60000)
    return session


def finished(broker, qtbot, state):
    task_id = state["control_task_id"]
    qtbot.waitUntil(lambda: broker._tasks[task_id].terminal is not None, timeout=20000)
    return broker._execute("screph_app_task_status", {"task_id": task_id})


def test_stop_during_history_read_cannot_resume_a_controlled_turn(broker, commands, qtbot, monkeypatch):
    from ai_agent.chat import request_builder
    from ai_agent.external.client import ScrephClient

    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    task = admit(broker, qtbot, "cancel-history", execution="external", mode="delegated")
    window = broker._tasks[task["control_task_id"]].window
    external = window._chat_execution.external
    qtbot.waitUntil(lambda: external.bundle is not None, timeout=30000)
    original_request = external.request.request_id
    entered, release = Event(), Event()
    read = request_builder.read_workspace_chat_history

    def wait_for_release(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return read(*args, **kwargs)

    monkeypatch.setattr(request_builder, "read_workspace_chat_history", wait_for_release)
    client = ScrephClient(external.bundle.connection_path)
    result = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {})))
    try:
        rename = payload(remote(qtbot, lambda: client.call("canvas.rename_elements", {
            "query_ref": result["output"]["query_ref"], "mode": "replace", "text": "Updated"})))
        assert rename["status"] == "preview"
        qtbot.waitUntil(entered.is_set, timeout=10000)
        stop(broker, task)
        assert external.closed.is_set()
        qtbot.waitUntil(lambda: window._task_state.phase == "cancelled", timeout=10000)
    finally:
        release.set()
    assert finished(broker, qtbot, task)["status"] == "cancelled"
    assert external.request.request_id == original_request


def test_sequential_tasks_reuse_view_with_independent_history_and_frozen_old_ids(broker, qtbot):
    first = admit(broker, qtbot, "one")
    window = broker._tasks[first["control_task_id"]].window
    old = finished(broker, qtbot, first)
    saved = deepcopy(old["task"])
    second = admit(broker, qtbot, "two")
    assert broker._tasks[second["control_task_id"]].window is window
    assert first["session_id"] != second["session_id"] and first["conversation_id"] == second["conversation_id"]
    # Two dialogues of the Screph agent and that of the connected agent which asked for them.
    assert len(window.store.list_sessions()) == 3
    assert window.store.sessions_root == broker._conversations.root
    assert window.store.mirror_project_history is False
    again = admit(broker, qtbot, "one")
    assert again["status"] == "completed" and again["task"] == saved
    assert again["session_id"] == first["session_id"]
    assert stop(broker, first)["status"] == "completed"
    receipt = broker._execute("screph_app_close_task", {"task_id": first["control_task_id"]})
    assert receipt["status"] == "completed" and receipt["view"]["state"] == "detached"
    assert window.store.session_id == second["session_id"]
    current = finished(broker, qtbot, second)
    assert current["status"] == "completed" and current["task"]["task_id"] != saved["task_id"]
    summaries = broker._execute("screph_app_list_tasks", {}, client=AGENT.client)["tasks"]
    assert len(summaries) == 2 and all("result" not in item for item in summaries)


def test_a_draft_of_the_person_lets_the_next_task_open_and_keeps_the_window(broker, qtbot):
    state = admit(broker, qtbot, "busy", execution="external")
    window = broker._tasks[state["control_task_id"]].window
    dialogue = window.store.session_id
    window.conversations.new()
    assert window.store.session_id == dialogue
    # Review between external turns is not worker-busy; it still owns the store.
    window._chat_execution.external.waiting = False
    window._task_state.phase = "awaiting_confirmation"
    window.conversations.new()
    assert window.store.session_id == dialogue
    closing = {"task_id": state["control_task_id"]}
    assert admit(broker, qtbot, "next")["error_code"] == "agent.control.task_active"
    assert ask(broker, qtbot, "screph_app_close_task", **closing)["error_code"] == "agent.control.task_active"
    stop(broker, state)
    finished(broker, qtbot, state)
    field = window.views.connected_chat.field
    field.setPlainText("Unsent words")
    refused = ask(broker, qtbot, "screph_app_close_task", **closing)
    assert refused["error_code"] == "agent.control.workspace_draft_pending"
    assert "draft" in refused["message"] and refused["next"]
    following = admit(broker, qtbot, "next", execution="external")
    assert following["status"] == "running" and following["session_id"] == dialogue
    assert broker._tasks[following["control_task_id"]].window is window
    assert field.toPlainText() == "Unsent words"
    stop(broker, following)
    finished(broker, qtbot, following)
    # The dialogue of another agent does not take the window away from the draft.
    foreign = admit(broker, qtbot, "foreign", OTHER, execution="external")
    assert broker._tasks[foreign["control_task_id"]].window is not window
    assert window.store.session_id == dialogue and field.toPlainText() == "Unsent words"
    broker.call("screph_app_cancel_task", {"task_id": foreign["control_task_id"]}, OTHER)
    finished(broker, qtbot, foreign)
    field.clear()


def test_refusal_names_the_task_in_the_way_and_the_next_step(broker, qtbot):
    holder, waiting = ScrephClient(broker.descriptor), ScrephClient(broker.descriptor)
    holder.client_name, waiting.client_name = "Codex", "claude-code"
    holder.session, waiting.session = AGENT.client.session, OTHER.client.session

    def open_task(client, key):
        return payload(remote(qtbot, lambda: client.tool("screph_app_open_task", {
            "idempotency_key": key, "objective": "Mark  the buttons", "execution": "external",
            "mode": "delegated", "artifact_consent": False})))

    state = open_task(holder, "first")
    refused = open_task(waiting, "second")
    assert refused["error_code"] == "agent.control.task_active"
    task = refused["active_task"]
    assert (task["agent"], task["status"]) == ("Codex", "running")
    assert datetime.fromisoformat(task["started_at"]).tzinfo is not None
    assert all(part in refused["message"] for part in ("Codex", task["started_at"]))
    assert refused["next"]
    assert "Mark the buttons" not in json.dumps(refused)  # what another agent does is not told
    assert open_task(holder, "third")["active_task"]["objective"] == "Mark the buttons"
    window = broker._tasks[state["control_task_id"]].window
    window._chat_execution.external.waiting = False
    window._task_state.phase = "awaiting_confirmation"
    review = open_task(waiting, "second")
    assert review["active_task"]["status"] == "awaiting_person"
    text = json.dumps([refused, review])
    for private in (state["control_task_id"], state["task_id"], state["session_id"], "connection.json"):
        assert private not in text
    stop(broker, state)
    finished(broker, qtbot, state)


def test_rejected_action_ends_the_relayed_task_with_an_explanation(broker, qtbot):
    conversations = broker._conversations
    code = conversations.create(session=AGENT.client.session, agent=AGENT.client.name)
    message = conversations.send(code, "Remove the buttons")
    cursor = conversations.inbox(AGENT.client)["cursor"]
    state = admit(broker, qtbot, "rejected", execution="external", mode="manual", message_id=message)
    task_id = state["control_task_id"]
    window = broker._tasks[task_id].window
    connected(qtbot, window)
    client = ScrephClient(broker.descriptor)

    def relay(tool, arguments):
        return payload(remote(qtbot, lambda: client.tool("screph_app_task_tool", {
            "task_id": task_id, "tool": "screph_call", "arguments": {"name": tool, "arguments": arguments}})))

    query = relay("canvas.query_elements", {})["output"]
    assert relay("canvas.delete_elements", {"query_ref": query["query_ref"]})["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=20000)
    assert relay("canvas.query_elements", {})["status"] == "awaiting_review"
    window._reject_action_record(next(record for record in window.store.load_actions()
                                      if record.get("metadata", {}).get("phase") == "proposed_action"))
    refused = relay("canvas.query_elements", {})
    assert refused["error_code"] == "agent.control.task_inactive"
    assert "rejected" in refused["message"] and "Do not repeat" in refused["next"]
    assert "screph_app_reply" in refused["next"] and "your own chat" not in refused["next"]
    receipt = finished(broker, qtbot, state)
    assert receipt["status"] == "cancelled" and receipt["message"] == refused["message"]
    assert "screph_app_reply" in receipt["next"]
    # The agent learns the decision from its messages, and the message itself is over.
    qtbot.waitUntil(lambda: conversations.state(code)["task_id"] == "", timeout=20000)
    events = conversations.inbox(AGENT.client, cursor=cursor)["events"]
    assert [event["decision"] for event in events if event["event"] == "decision"] == ["rejected"]
    assert conversations.state(code)["messages"][message]["state"] == "withdrawn"


def rename(broker, qtbot, task, text):
    """A change which the agent of an external task proposes; the answer of the tool."""
    def call(tool, arguments):
        answer = ask(broker, qtbot, "screph_app_task_tool", task_id=task["control_task_id"], tool="screph_call",
                     arguments={"name": tool, "arguments": arguments})
        return json.loads(answer.content[0]["text"])

    query = call("canvas.query_elements", {})["output"]
    return call("canvas.rename_elements", {"query_ref": query["query_ref"], "mode": "replace", "text": text})


def last_proposal(window):
    return [record for record in window.store.load_actions()
            if record.get("metadata", {}).get("phase") == "proposed_action"][-1]


def test_an_applied_change_and_its_decision_stay_in_the_dialogue(broker, commands, qtbot):
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    conversations = broker._conversations
    code = conversations.create(session=AGENT.client.session, agent=AGENT.client.name)
    message = conversations.send(code, "Rename the short element")
    conversations.inbox(AGENT.client)

    def changes():
        return conversations.inbox(AGENT.client)["events"][0]["tasks"][-1]["changes"]

    delegated = admit(broker, qtbot, "delegated", execution="external", mode="delegated", message_id=message)
    window = broker._tasks[delegated["control_task_id"]].window
    connected(qtbot, window)
    assert rename(broker, qtbot, delegated, "Allowed by the task")["status"] == "preview"
    qtbot.waitUntil(lambda: changes() == [{"action": "canvas.rename_elements", "status": "applied", "count": 1}],
                    timeout=30000)
    assert not [event for event in conversations.inbox(AGENT.client)["events"] if event["event"] == "decision"]
    stop(broker, delegated)
    finished(broker, qtbot, delegated)

    manual = admit(broker, qtbot, "manual", execution="external", mode="manual", message_id=message)
    connected(qtbot, window)
    assert rename(broker, qtbot, manual, "Allowed by the person")["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=30000)
    window._approve_action_record(last_proposal(window))
    qtbot.waitUntil(lambda: changes() == [{"action": "canvas.rename_elements", "status": "applied", "count": 1}],
                    timeout=30000)
    assert [event["decision"] for event in conversations.inbox(AGENT.client)["events"]
            if event["event"] == "decision"] == ["applied"]
    stop(broker, manual)
    finished(broker, qtbot, manual)


def test_selector_badge_reviews_the_live_external_proposal_with_its_original_owner(broker, commands, qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QDockWidget, QMainWindow, QWidget
    from ai_agent.ui.chat_tab import install_selector_chat_tab
    from ai_agent.ui.workspace import shared_agent_workspace
    from screen_selector.selector.ui.shell.info_dock_tabs import InfoDockTabs

    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    main = QMainWindow()
    qtbot.addWidget(main)
    dock = QDockWidget(main)
    main.info_dock_tabs = InfoDockTabs(dock, QWidget())
    main.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    main.settings_manager = commands.settings
    main.ai_agent_runtime = commands.runtime
    tab = install_selector_chat_tab(main)
    chat = shared_agent_workspace(main, runtime=commands.runtime, context=commands.context)
    main.resize(1200, 900)
    main.show()
    state = admit(broker, qtbot, "selector-review", execution="external")
    owner = broker._tasks[state["control_task_id"]].window
    connected(qtbot, owner)
    try:
        assert rename(broker, qtbot, state, "Reviewed in the panel")["status"] == "preview"
        qtbot.waitUntil(lambda: owner._task_state.phase == "awaiting_confirmation", timeout=20000)
        chat.views.task_edit.setPlainText("Keep this draft")
        assert not tab.open_waiting()
        assert chat.views.task_edit.toPlainText() == "Keep this draft"
        chat.views.task_edit.clear()
        assert tab.open_waiting()
        assert tab.in_sight() and chat.history_read_only
        assert tab.task_window(chat.store.session_id) is owner
        assert chat.views.continue_edits_btn.isVisible()
        assert chat.views.tabs.currentIndex() == 0 and chat.views.tabs.tabBar().isHidden()  # inside the chat
        card, = chat.views.decisions.cards._cards
        assert card.apply_btn.isVisible() and card.explain_btn.isVisible()
        assert card.record()["id"] in owner._pending_preview_tokens
        assert not chat._pending_preview_tokens
        card.apply_btn.click()
        qtbot.waitUntil(lambda: bool(owner._task_state.decisions), timeout=20000)
        assert owner._task_state.decisions[-1]["status"] == "applied"
        assert not owner._pending_preview_tokens
        assert not chat.views.continue_edits_btn.isVisible()
        qtbot.waitUntil(lambda: not chat.views.decisions.isVisible())
        assert commands.history.stack.count() == 1
    finally:
        stop(broker, state)
        finished(broker, qtbot, state)
        chat.close()


def test_an_action_allowed_after_a_withdrawal_is_not_applied_and_the_task_goes_on(broker, commands, qtbot):
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    conversations = broker._conversations
    code = conversations.create(session=AGENT.client.session, agent=AGENT.client.name)
    message = conversations.send(code, "Rename the short element")
    read = conversations.inbox(AGENT.client)
    state = admit(broker, qtbot, "manual", execution="external", mode="manual", message_id=message)
    window = broker._tasks[state["control_task_id"]].window
    connected(qtbot, window)
    before = [element.name for element in commands.canvas.graph_manager.elements.values()]
    assert rename(broker, qtbot, state, "Too early")["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=30000)
    second = conversations.send(code, "And the colour")
    read = conversations.inbox(AGENT.client, cursor=read["cursor"])
    conversations.withdraw(code, second)
    refused = window._approve_action_record(last_proposal(window))
    assert refused.error_code == "agent.control.message_withdrawn"
    assert [element.name for element in commands.canvas.graph_manager.elements.values()] == before

    qtbot.waitUntil(lambda: window._task_state.phase == "running", timeout=30000)
    read = conversations.inbox(AGENT.client, cursor=read["cursor"])
    conversations.inbox(AGENT.client, cursor=read["cursor"])  # now the agent knows
    assert rename(broker, qtbot, state, "Once more")["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=30000)
    assert window._approve_action_record(last_proposal(window)).status == "applied"
    stop(broker, state)
    finished(broker, qtbot, state)


def test_stopping_the_model_of_screph_stops_the_agent_which_gave_it_the_task(broker, commands, qtbot, monkeypatch):
    begun, end = Event(), Event()

    def model(request, **_options):
        begun.set()
        end.wait(60)
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Too late")

    monkeypatch.setattr(commands.runtime, "run_chat_request", model)
    conversations = broker._conversations
    code = conversations.create(session=AGENT.client.session, agent=AGENT.client.name)
    message = conversations.send(code, "Find the buttons")
    conversations.inbox(AGENT.client)
    state = admit(broker, qtbot, "embedded", message_id=message)
    try:
        qtbot.waitUntil(begun.is_set, timeout=30000)
        broker._tasks[state["control_task_id"]].window.views.stop_btn.click()
    finally:
        end.set()
    assert finished(broker, qtbot, state)["status"] == "cancelled"
    qtbot.waitUntil(lambda: conversations.state(code)["stopped"], timeout=20000)
    assert conversations.state(code)["messages"][message]["state"] == "withdrawn"
    assert admit(broker, qtbot, "own idea")["error_code"] == "agent.control.agent_stopped"


def test_a_blocked_task_ends_when_the_person_closes_its_window(broker, qtbot):
    state = admit(broker, qtbot, "blocked", execution="external")
    window = broker._tasks[state["control_task_id"]].window
    connected(qtbot, window)
    window.show()
    window._chat_execution.external.waiting = False
    window._task_state.phase = "blocked"
    broker._refresh_tasks()
    assert broker._tasks[state["control_task_id"]].terminal is None  # its agent can still go on
    window.close()
    assert finished(broker, qtbot, state)["status"] == "blocked"
    following = admit(broker, qtbot, "next")
    assert following["status"] == "running" and broker._tasks[following["control_task_id"]].window is not window
    finished(broker, qtbot, following)


def test_a_change_of_the_model_of_screph_is_told_to_the_agent_which_asked_for_it(
        broker, commands, qtbot, monkeypatch):
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    conversations = broker._conversations
    code = conversations.create(session=AGENT.client.session, agent=AGENT.client.name)
    message = conversations.send(code, "Rename the short element")
    conversations.inbox(AGENT.client)
    turns = []

    def model(request, *, tool_dispatcher, **_options):
        turns.append(request.request_id)
        if len(turns) > 1:
            return AgentChatResult(request.request_id, request.session_id, "completed", answer="Renamed")
        query = tool_dispatcher.invoke("canvas.query_elements", {}).payload["output"]
        proposal = tool_dispatcher.invoke("canvas.rename_elements", {
            "query_ref": query["query_ref"], "mode": "replace", "text": "Named by the model"})
        return AgentChatResult(request.request_id, request.session_id, "awaiting_confirmation", answer="Rename",
                               proposed_actions=proposal.proposed_actions,
                               diagnostics={"code": "agent.tool_action_prepared"})

    monkeypatch.setattr(commands.runtime, "run_chat_request", model)
    state = admit(broker, qtbot, "embedded", mode="delegated", message_id=message)
    assert finished(broker, qtbot, state)["status"] == "completed" and len(turns) == 2
    qtbot.waitUntil(lambda: conversations.state(code)["task_id"] == "", timeout=20000)
    assert conversations.inbox(AGENT.client)["events"][0]["tasks"][-1]["changes"] == [
        {"action": "canvas.rename_elements", "status": "applied", "count": 1}]


@pytest.mark.parametrize("reason", ["agent.disabled", "agent.control.admission_failed"])
def test_a_start_which_the_window_refused_can_be_repeated(broker, commands, qtbot, monkeypatch, reason):
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    with monkeypatch.context() as broken:
        if reason == "agent.disabled":
            commands.settings.set_setting("ai_agent.enabled", False)
        else:
            broken.setattr(AgentWorkspaceWindow, "_submit_task", lambda *_args, **_options: 1 / 0)
        refused = admit(broker, qtbot, "same")
    assert (refused["status"], refused["error_code"]) == ("blocked", reason)
    commands.settings.set_setting("ai_agent.enabled", True)
    repeated = admit(broker, qtbot, "same")
    assert repeated["control_task_id"] != refused["control_task_id"]
    assert finished(broker, qtbot, repeated)["status"] == "completed"


@pytest.mark.parametrize("end", ["stop", "finish"])
def test_the_dialogue_of_a_connected_agent_goes_on_after_its_task(broker, commands, qtbot, monkeypatch, end):
    monkeypatch.setattr(commands.runtime, "run_chat_request",
                        lambda *_args, **_options: pytest.fail("No model of Screph answers in this dialogue"))
    state = admit(broker, qtbot, "own-" + end, execution="external")
    window, code = broker._tasks[state["control_task_id"]].window, state["conversation_id"]
    window.show()
    session, views, chat = connected(qtbot, window), window.views, window.views.connected_chat
    views.tabs.setCurrentIndex(0)
    assert window.connected_dialogue == code and window.connected_task
    qtbot.waitUntil(lambda: views.title_label.text() == "Codex", timeout=20000)
    assert window.windowTitle() == "Агенты"
    assert chat.isVisible() and not views.composer_frame.isVisible() and views.history_panel.isVisible()
    assert window.submit_task_text("Do not start a model here") is False

    def write(text):
        chat.field.setPlainText(text)
        qtbot.waitUntil(chat.send_button.isEnabled, timeout=20000)
        chat.send_button.click()
        # A previous message can still be in the inbox. Wait for this send to finish.
        qtbot.waitUntil(lambda: not chat.field.toPlainText(), timeout=20000)
        qtbot.waitUntil(lambda: broker._conversations.pending(AGENT.client).get("new", 0) > 0, timeout=20000)
        events = broker._conversations.inbox(AGENT.client)["events"]
        return next(event["text"] for event in reversed(events) if event["event"] == "message")
    assert write("The labels too") == "The labels too"

    if end == "stop":
        qtbot.waitUntil(lambda: chat.stop_button.isVisible(), timeout=20000)
        chat.stop_button.click()
    else:
        client = ScrephClient(session.bundle.connection_path)
        client.client_name, client.session = AGENT.client.name, AGENT.client.session
        read = payload(remote(qtbot, lambda: client.call("canvas.query_elements", {})))
        assert read["status"] == "applied"
        qtbot.waitUntil(lambda: any(event["kind"] == "mcp_request" for event in window.store.load_timeline()))
        entry = next(event["metadata"] for event in window.store.load_timeline() if event["kind"] == "mcp_request")
        assert entry["tool"] == "canvas.query_elements" and entry["elapsed_ms"] >= 0
        assert "arguments" not in entry and "output" not in entry
        views.tabs.setCurrentWidget(views.timeline_view)
        qtbot.waitUntil(lambda: "canvas.query_elements" in views.timeline_view.toPlainText(), timeout=20000)
        reply = payload(remote(qtbot, lambda: client.tool("screph_finish", {"answer": "Twelve valves are found."})))
        assert reply["status"] == "completed"
    terminal = finished(broker, qtbot, state)
    assert terminal["status"] == ("cancelled" if end == "stop" else "completed")
    assert session.closed.is_set() and window._chat_execution.drained and not window.connected_task
    # The task is over, the dialogue is not: its field still writes to the same agent.
    views.tabs.setCurrentIndex(0)
    assert window.store.session_id == state["session_id"] and chat.isVisible()
    assert window.submit_task_text("Do not start a model here") is False
    assert write("And the frames") == "And the frames"
    if end == "finish":
        assert "Twelve valves are found." in window.store.paths.messages_jsonl.read_text(encoding="utf-8")

    window.conversations.new()
    assert not window.connected_dialogue and views.composer_frame.isVisible() and not chat.isVisible()
    window.conversations.open(state["session_id"])
    assert window.connected_dialogue == code and chat.isVisible()


def test_close_receipt_observes_qt_close_and_preserves_completed_history(broker, qtbot):
    state = admit(broker, qtbot, "close")
    receipt = finished(broker, qtbot, state)
    window = broker._tasks[state["control_task_id"]].window
    path = window.store.paths.messages_jsonl
    window.show()
    assert path.exists()
    result = broker._execute("screph_app_close_task", {"task_id": state["control_task_id"]})
    qtbot.waitUntil(lambda: broker._execute("screph_app_task_status", {
        "task_id": state["control_task_id"]})["view"]["closed"], timeout=10000)
    closed = broker._execute("screph_app_task_status", {"task_id": state["control_task_id"]})
    assert closed["status"] == "completed" and closed["task"] == receipt["task"]
    assert closed["view"]["close_outcome"] == "closed" and not closed["view"]["visible"]
    assert path.exists() and "Saved result" in path.read_text(encoding="utf-8")


def test_saved_conversation_remains_openable_in_its_project_history(broker, commands, qtbot, tmp_path):
    from ai_agent.conversations.coordination import conversation_coordinator
    from ai_agent.conversations.service import conversation_service
    from ai_agent.conversations.store import ConversationStore

    state = admit(broker, qtbot, "saved-history")
    finished(broker, qtbot, state)
    window = broker._tasks[state["control_task_id"]].window
    store = window.store
    path = tmp_path / "saved-project.json"
    path.write_text("{}", encoding="utf-8")
    commands.canvas.current_project_file_path = saved_path = str(path)
    conversation_coordinator().project_saved(conversation_service().project, saved_path, whole=True)
    assert store.load_session_index()["metadata"]["project_path"] == saved_path
    window.conversations.new()
    assert window.store.session_id != state["session_id"]
    assert state["session_id"] in {row["session_id"] for row in window.conversations.rows()}
    window.conversations.open(state["session_id"])
    assert window.store.session_id == state["session_id"]
    assert "Saved result" in window.store.paths.messages_jsonl.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="agent.session_project_changed"):
        ConversationStore(store).accept_project_save("unrelated-project", saved_path)
    assert store.load_session_index()["metadata"]["project_path"] == saved_path


@pytest.mark.parametrize("kind", ["text", "attachment", "sequence"])
def test_manual_close_preserves_broker_draft_before_any_owner_cleanup(broker, qtbot, monkeypatch, kind):
    from unittest.mock import Mock
    import application_plugins.workspace_host as host
    from ai_agent.chat.transient_images import AgentTransientImage
    state = admit(broker, qtbot, "draft-close-" + kind)
    finished(broker, qtbot, state)
    window = broker._tasks[state["control_task_id"]].window
    assert window._controlled_attached is False  # Ownership guard survives terminal detach.
    attachment = AgentTransientImage("draft", 1, 1, b"\x00\x00\x00\xff")
    frames = window.views.frame_attachment
    if kind == "text":
        window.views.task_edit.setPlainText("Do not lose this draft")
    elif kind == "attachment":
        frames.restore_draft((attachment,))
    else:
        frames._sequence_loading = True
        frames._sequence_cancelled = Event()
    original_plugins = host.close_workspace_plugins
    plugins = Mock(wraps=original_plugins)
    revoke = Mock(wraps=window._delegated_execution.revoke)
    monkeypatch.setattr(host, "close_workspace_plugins", plugins)
    monkeypatch.setattr(window._delegated_execution, "revoke", revoke)
    assert window.close() is False
    assert not window._controlled_window_closed
    plugins.assert_not_called()
    revoke.assert_not_called()
    if kind == "text":
        assert window.views.task_edit.toPlainText() == "Do not lose this draft"
    elif kind == "attachment":
        assert frames.snapshot_draft() == (attachment,)
    else:
        assert frames._sequence_loading and not frames._sequence_cancelled.is_set()
    assert "Черновик" in window.views.status_label.text()
    window.views.task_edit.clear()  # Explicit user/test decision, never automatic reuse disposal.
    frames.clear()
    receipt = broker._execute("screph_app_close_task", {"task_id": state["control_task_id"]})
    qtbot.waitUntil(lambda: broker._execute("screph_app_task_status", {
        "task_id": state["control_task_id"]})["view"]["closed"])
    assert receipt["status"] == "completed"


def test_closed_receipts_free_live_slots_and_stay_readable(broker, qtbot, monkeypatch):
    import ai_agent.external.bootstrap as module
    monkeypatch.setattr(module, "MAX_CONTROL_TASKS", 1)
    first = admit(broker, qtbot, "retained")
    task_id = first["control_task_id"]
    done = finished(broker, qtbot, first)
    # A terminal receipt whose view is still attached is not evicted.
    assert admit(broker, qtbot, "overflow")["error_code"] == "agent.control.task_receipt_limit"
    assert admit(broker, qtbot, "retained")["control_task_id"] == task_id
    broker._execute("screph_app_close_task", {"task_id": task_id})
    qtbot.waitUntil(lambda: broker._execute("screph_app_task_status", {
        "task_id": task_id})["view"]["closed"], timeout=20000)
    second = admit(broker, qtbot, "overflow")
    assert task_id not in broker._tasks and list(broker._tasks) == [second["control_task_id"]]
    archived = broker._execute("screph_app_task_status", {"task_id": task_id})
    assert archived["archived"] is True and archived["status"] == done["status"] == "completed"
    assert archived["session_id"] == first["session_id"] and archived["view"]["closed"] is True
    assert "connection" not in archived
    # Idempotent replay, cancel and close answer from the archive without effect.
    assert admit(broker, qtbot, "retained") == archived
    assert stop(broker, first) == archived
    assert broker._execute("screph_app_close_task", {"task_id": task_id}) == archived
    with pytest.raises(ValueError, match="task_inactive"):
        broker._execute("screph_app_task_tool", {"task_id": task_id, "tool": "screph_context",
                                                 "arguments": {}})
    listed = broker._execute("screph_app_list_tasks", {}, client=AGENT.client)
    assert listed["archived_task_count"] == 1 and listed["recent_archived_task_ids"] == [task_id]
    finished(broker, qtbot, second)


def test_archive_keeps_newest_receipts_and_forgets_their_keys(broker, monkeypatch):
    import ai_agent.external.bootstrap as module
    from ai_agent.external.control_tasks import ControlledTaskRecord
    monkeypatch.setattr(module, "MAX_CONTROL_TASKS", 2)
    monkeypatch.setattr(module, "MAX_ARCHIVED_TASK_RECEIPTS", 2)
    for index in range(4):
        terminal = {"status": "completed", "task_id": f"t{index}", "session_id": f"s{index}",
                    "history_ref": f"h{index}", "connection": {"secret": True}}
        broker._tasks[f"c{index}"] = ControlledTaskRecord(None, "selector", "k7m2q9", terminal=terminal,
                                                         view_state="closed", close_requested=True)
        broker._keys[f"k{index}"] = (f"c{index}", "digest")
    running = SimpleNamespace(controlled_task_status=lambda: {"busy": True, "status": "running"})
    broker._tasks["live"] = ControlledTaskRecord(running, "selector", "k7m2q9")
    try:
        broker._archive_viewless_tasks()
        # Oldest first until a slot is free; the running task is never evicted.
        assert list(broker._tasks) == ["live"]
        assert list(broker._archived_tasks) == ["c2", "c3"]
        assert set(broker._keys) == {"k2", "k3"}
        assert "connection" not in broker._archived_tasks["c2"]
        assert broker._archived_tasks["c3"]["history_ref"] == "h3"
    finally:
        broker._tasks.pop("live")


def test_a_window_whose_connection_still_closes_is_not_reused(broker, qtbot):
    state = admit(broker, qtbot, "cleanup")
    finished(broker, qtbot, state)
    window = broker._tasks[state["control_task_id"]].window
    session = CleanupSession()
    window._chat_execution.external = session
    window._chat_execution.cancel()
    try:
        second = admit(broker, qtbot, "after-cleanup")
        assert broker._tasks[second["control_task_id"]].window is not window
        assert window.store.session_id == state["session_id"] != second["session_id"]
    finally:
        session.release.set()
    qtbot.waitUntil(lambda: window._chat_execution.drained)
    finished(broker, qtbot, second)


def test_close_ack_waits_for_owner_close_admission(broker, qtbot, monkeypatch):
    import application_plugins.workspace_host as host
    state = admit(broker, qtbot, "deferred-close")
    finished(broker, qtbot, state)
    admitted = [False]
    original = host.close_workspace_plugins
    def close(owner, event):
        if not admitted[0]:
            event.ignore()
            return False
        return original(owner, event)
    monkeypatch.setattr(host, "close_workspace_plugins", close)
    receipt = broker._execute("screph_app_close_task", {"task_id": state["control_task_id"]})
    assert receipt["view"]["state"] == "closing" and not receipt["view"]["closed"]
    admitted[0] = True
    qtbot.waitUntil(lambda: broker._execute("screph_app_task_status", {
        "task_id": state["control_task_id"]})["view"]["closed"])


def test_reused_external_task_gets_new_grant_and_old_cancel_cannot_revoke_it(broker, commands, qtbot):
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    first = admit(broker, qtbot, "grant-one", execution="external", mode="delegated")
    window = broker._tasks[first["control_task_id"]].window
    old_grant = window._delegated_execution.grant
    assert old_grant is not None
    stop(broker, first)
    finished(broker, qtbot, first)
    assert not window.views.draft_pending()  # The words of the agent are no draft of the person.
    second = admit(broker, qtbot, "grant-two", execution="external", mode="delegated")
    assert second["session_id"] == first["session_id"]
    new_grant = window._delegated_execution.grant
    assert new_grant is not None and new_grant is not old_grant
    assert new_grant.task_id != old_grant.task_id and old_grant.revoked_reason
    assert not new_grant.revoked_reason
    stop(broker, first)
    assert not new_grant.revoked_reason and window.store.session_id == second["session_id"]
    stop(broker, second)
    finished(broker, qtbot, second)


def test_terminal_transport_summary_is_bounded_without_losing_history_reference():
    state = {"status": "failed", "session_id": "session", "task_id": "request",
             "task": {"task_id": "request", "phase": "failed", "goal_and_constraints": "x" * 100000},
             "result": {"answer": "y" * 100000, "status": "failed"},
             "history_ref": {"session_id": "session", "session_dir": "saved"}}
    snapshot = terminal_receipt(state)
    import json
    assert len(json.dumps(snapshot).encode()) < MAX_TERMINAL_RECEIPT_BYTES
    assert snapshot["status"] == "failed" and snapshot["receipt_truncated"] is True
    assert snapshot["history_ref"] == state["history_ref"]
    assert len(state["result"]["answer"]) == 100000


class CleanupSession(QObject):
    result = Signal(object)
    idle = Signal(str)

    def __init__(self):
        super().__init__()
        self.waiting = False
        self.request = None
        self.closed = Event()
        self.release = Event()
        self._cleanup_thread = None

    def cancel(self):
        if not self.closed.is_set():
            self.closed.set()
            self._cleanup_thread = Thread(target=self.release.wait, daemon=True)
            self._cleanup_thread.start()


def test_revoked_external_cleanup_is_retained_and_late_signals_are_ignored(qtbot):
    execution = AgentChatExecution(SimpleNamespace())
    session = CleanupSession()
    execution.external = session
    session.result.connect(execution._external_result)
    session.idle.connect(execution._external_idle)
    results, idle = [], []
    execution.result.connect(results.append)
    execution.idle.connect(idle.append)
    execution.cancel()
    assert not execution.busy and not execution.drained
    assert execution._draining_external[id(session)] is session
    session.result.emit(object())
    session.idle.emit("stale")
    assert results == idle == []
    session.release.set()
    qtbot.waitUntil(lambda: execution.drained)
    assert not execution._draining_external
