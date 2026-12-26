"""The window of a connected agent's task while Screph's own agent is switched off, and both at work together."""

from threading import Event
from types import SimpleNamespace
import json

import pytest

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.contracts import ActionResult, ActionStatus
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.external.access import set_connected_agents_access
from ai_agent.external.session import ExternalAgentSession
from ai_agent.ui.workspace import AgentWorkspaceWindow
from ui_common.application_shutdown import ApplicationShutdownBarrier
from tests.test_agent_external_session import drain, isolated_external_environment, remote
from tests.test_ai_agent_canvas_frames import frame_owner
from tests.test_ai_agent_element_commands import commands

SWITCH = "ai_agent.enabled"
ACCESS = "ai_agent.connected_agents.enabled"


@pytest.fixture
def open_window(commands, frame_owner, tmp_path, qtbot, monkeypatch):
    # The task's server only relays to ``session.call``, which the tests call themselves.
    monkeypatch.setattr(ExternalAgentSession, "open", lambda self, root: None)
    commands.settings.set_setting("ai_agent.agent.default_backend", "custom")
    commands.settings.set_setting("codex_agent.permission_mode", "full_access")
    # pytest-qt closes the owner's window before the task is stopped here: the person answers "Stay".
    monkeypatch.setattr(ApplicationShutdownBarrier, "_ask_task_confirmation", lambda *_args: False)
    windows = []

    def build(name, session_id=""):
        window = AgentWorkspaceWindow(runtime=commands.runtime, context=commands.context,
            store=AgentWorkspaceStore(sessions_root=tmp_path / name, session_id=session_id or None,
                                      mirror_project_history=False),
            state_store=AgentWorkspaceStateStore(tmp_path / f"{name}-{len(windows)}.json"))
        windows.append(window)  # Not qtbot: it would close the window before its task is stopped.
        return window

    yield build
    for window in windows:
        session = window._chat_execution.external
        window.stop_task()
        if session is not None:
            drain(qtbot, session)
        qtbot.waitUntil(lambda: window._chat_execution.drained, timeout=60000)
        window.views.task_edit.clear()
        window.close()
        window.deleteLater()


def say(qtbot, window, tool, arguments=None):
    session = window._chat_execution.external
    result = remote(qtbot, lambda: session.call(tool, arguments or {}))
    return result if isinstance(result, dict) else json.loads(result.content[0]["text"])


def call(qtbot, window, kind, arguments):
    return say(qtbot, window, "screph_call", {"name": kind, "arguments": arguments})


def rename(qtbot, window, text):
    query = call(qtbot, window, "canvas.query_elements", {})
    assert query["status"] == "applied", query
    return call(qtbot, window, "canvas.rename_elements", {
        "query_ref": query["output"]["query_ref"], "mode": "replace", "text": text})


def next_turn(qtbot, window, act):
    """Do what ends the agent's turn and wait until its task goes on."""
    session = window._chat_execution.external
    turn = session._generation
    act()
    qtbot.waitUntil(lambda: session._generation > turn and session.waiting
                    and window._task_state.phase == "running", timeout=60000)


def edit(qtbot, window, text):
    def propose():
        assert rename(qtbot, window, text)["status"] == "preview"

    next_turn(qtbot, window, propose)  # A delegated edit is applied without the person.


def names(commands):
    return {element.name for element in commands.canvas.elements_cache.values()}


def start(window, execution="external", mode="delegated"):
    return window.start_controlled_task("Work on the elements", execution=execution, mode=mode,
                                        artifact_consent=execution == "external")


def test_a_connected_agent_works_with_the_switch_off(commands, open_window, qtbot):
    commands.settings.set_setting(SWITCH, False)
    window = open_window("external")
    assert start(window)["status"] == "running"

    context = window._chat_execution.external
    delivered = remote(qtbot, lambda: context.call("screph_context", {}))
    assert [item["type"] for item in delivered.content] == ["text", "image"]

    edit(qtbot, window, "Changed")
    assert names(commands) == {"Changed"}

    tools = say(qtbot, window, "screph_catalog")["tools"]
    assert "agent.request_user_input" not in {tool["name"] for tool in tools}
    refused = call(qtbot, window, "agent.request_user_input", {"questions": [{"id": "name", "question": "Which name?"}]})
    assert refused["status"] == "blocked" and window._task_interaction._dialog is None
    assert "agent.use_competence" not in refused["message"]
    edit(qtbot, window, "Continued")
    assert names(commands) == {"Continued"}


def test_connected_agent_can_ask_in_review_mode_with_the_switch_off(commands, open_window, qtbot):
    commands.settings.set_setting(SWITCH, False)
    window = open_window("review")
    assert start(window, mode="manual")["status"] == "running"
    asked = call(qtbot, window, "agent.request_user_input", {"questions": [{"id": "name", "question": "Which name?"}]})
    assert asked["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_interaction._active is not None, timeout=60000)
    dialog = window._task_interaction._dialog
    token = window._pending_preview_tokens[window._task_interaction._active["id"]][0]
    next_turn(qtbot, window, lambda: dialog.answers_submitted.emit(token, {"name": "Answered"}))
    assert window._task_state.decisions[-1]["output"]["answers"] == {"name": "Answered"}
    assert rename(qtbot, window, "Answered")["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=60000)
    assert "Answered" not in names(commands)


def test_a_connected_agent_waits_for_its_background_job_with_the_switch_off(commands, open_window, qtbot, monkeypatch):
    commands.settings.set_setting(SWITCH, False)
    window = open_window("external")
    start(window)
    adapters = commands.runtime.action_router.adapters
    spec = commands.runtime.action_router.registry.get("cv.run_status")
    states = ["running", "completed"]
    monkeypatch.setitem(adapters, spec.adapter_key, SimpleNamespace(
        apply=lambda request, spec: ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
            competence=spec.competence, output_payload={"state": states.pop(0), "job_id": "job"}),
        cancel_owned_run=lambda job_id: None))
    finished, failed = [], []
    waiter = window._delegated_execution.waiter
    waiter.completed.connect(finished.append)
    waiter.failed.connect(failed.append)
    waiter.start("cv.run_status", {"job_id": "job"})
    waiter._poll()
    waiter._poll()
    assert not failed and finished[0]["output"]["state"] == "completed"


def test_screphs_agent_refuses_with_the_switch_off_and_names_it(commands, open_window):
    commands.settings.set_setting(SWITCH, False)
    window = open_window("embedded")
    state = start(window, execution="embedded")
    assert (state["status"], state["error_code"]) == ("blocked", "agent.disabled")
    assert "Screph's own agent" in state["message"] and "person" in state["next"]
    assert "«Агенты»" in window.views.status_label.text()


def test_screphs_agent_and_a_connected_one_do_not_share_the_switch(commands, open_window, qtbot, monkeypatch):
    """The person switches Screph's agent off while it and a connected agent both work in one program."""
    switched, results = Event(), []

    def embedded_turn(request, *, tool_dispatcher=None, **_):
        assert switched.wait(120)
        results.append(tool_dispatcher.invoke("canvas.query_elements", {}).payload)
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Stopped")

    monkeypatch.setattr(commands.runtime, "run_chat_request", embedded_turn)
    embedded, external = open_window("embedded"), open_window("external")
    assert start(embedded, execution="embedded", mode="manual")["status"] == "running"
    assert start(external)["status"] == "running"
    commands.settings.set_setting(SWITCH, False)
    switched.set()
    qtbot.waitUntil(lambda: bool(results), timeout=60000)
    assert (results[0]["status"], results[0]["error_code"]) == ("blocked", "agent.disabled")
    edit(qtbot, external, "External")
    assert names(commands) == {"External"}

    commands.settings.set_setting(SWITCH, True)
    commands.settings.set_setting(ACCESS, False)
    refused = rename(qtbot, external, "Closed")
    assert (refused["status"], refused["error_code"]) == ("blocked", "agent.connected_agents_disabled")
    assert names(commands) == {"External"}
    qtbot.waitUntil(lambda: not embedded.is_chat_busy(), timeout=60000)
    embedded.submit_task_text("Another turn")
    qtbot.waitUntil(lambda: len(results) == 2, timeout=60000)
    assert results[1]["status"] == "applied"


def test_a_dialogue_moved_to_codex_and_back_changes_its_runner(commands, open_window, qtbot, monkeypatch):
    monkeypatch.setattr(commands.runtime, "run_chat_request", lambda request, **_: AgentChatResult(
        request.request_id, request.session_id, "completed", answer="Done"))
    window = open_window("chat")
    commands.settings.set_setting(SWITCH, False)
    window.views.task_mode_combo.setCurrentIndex(window.views.task_mode_combo.findData("manual"))
    window.views.task_edit.setPlainText("Rename the elements")
    window.open_in_codex()
    assert rename(qtbot, window, "From Codex")["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=60000)
    record = next(row for row in window.store.load_recoverable_actions()
                  if row["action_kind"] == "canvas.rename_elements")
    next_turn(qtbot, window, lambda: window._approve_action_record(record))  # The person confirms the edit.
    assert names(commands) == {"From Codex"}

    session = window._chat_execution.external
    window.stop_task()  # The way back is closed while the connection waits for its agent.
    drain(qtbot, session)
    qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=60000)
    window.open_in_codex()  # Back to Screph: its own agent needs the switch again.
    commands.settings.set_setting(ACCESS, False)
    window.submit_task_text("Rename again")
    qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=60000)
    assert window.context.connected_agent is False

    window.views.task_edit.setPlainText("Rename once more")
    messages = len(window.store.load_messages())
    window.open_in_codex()
    assert window._chat_execution.external is None and len(window.store.load_messages()) == messages
    assert "подключённых агентов" in window.views.status_label.text()
    assert window.views.task_edit.toPlainText() == "Rename once more"


def test_closing_the_access_stops_a_turn_moved_to_codex_and_not_the_agent_of_screph(
        commands, open_window, qtbot, monkeypatch):
    leave = Event()

    def embedded_turn(request, **_):
        assert leave.wait(120)
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Done")

    monkeypatch.setattr(commands.runtime, "run_chat_request", embedded_turn)
    commands.settings.set_setting(SWITCH, True)
    embedded, moved = open_window("embedded"), open_window("chat")
    start(embedded, execution="embedded", mode="manual")
    moved.views.task_edit.setPlainText("Rename the elements")
    moved.open_in_codex()
    assert moved._chat_execution.external is not None
    assert set_connected_agents_access(commands.settings, False)
    assert moved._chat_execution.external is None and "подключённых агентов" in moved.views.status_label.text()
    assert embedded.is_chat_busy()
    leave.set()
    qtbot.waitUntil(lambda: not embedded.is_chat_busy(), timeout=60000)


def test_an_old_proposal_keeps_who_made_it(commands, open_window, qtbot):
    """After a restart the person repeats the card of a connected agent: no model of Screph is needed."""
    commands.settings.set_setting(SWITCH, False)
    window = open_window("external")
    start(window, mode="manual")
    assert rename(qtbot, window, "Repeated")["status"] == "preview"
    qtbot.waitUntil(lambda: window._task_state.phase == "awaiting_confirmation", timeout=60000)

    conversation_coordinator().unregister(window)  # The closed program holds its dialogue no longer.
    restarted = open_window("external", session_id=window.store.session_id)
    assert restarted.context.connected_agent is False
    window._discard_all_pending_preview_tokens()  # The previews of the closed program are gone.
    record = next(row for row in restarted.store.load_recoverable_actions()
                  if row["action_kind"] == "canvas.rename_elements")
    restarted._repreview_action_record(record)
    repeated = restarted.store.load_actions()[-1]
    assert repeated["status"] == "preview", repeated
    restarted._approve_action_record(repeated)
    qtbot.waitUntil(lambda: names(commands) == {"Repeated"}, timeout=60000)
