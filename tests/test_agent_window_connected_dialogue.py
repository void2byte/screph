"""The agent window shows dialogues of connected agents next to its own and never starts a model in them."""

from threading import Event
from types import SimpleNamespace

import pytest

from ai_agent.chat.contracts import AgentChatResult
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations import controller
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.conversations.service import ConversationService, conversation_service
from ai_agent.external.activity import ExternalAgentActivity
from ai_agent.ui import connected_agent_chat, selector_integration as selector_ui
from ai_agent.ui.agent_messages import AgentMessages
from ai_agent.ui.workspace import AgentWorkspaceWindow
from tests.test_agent_conversation_subject import chat
from tests.test_ai_agent_element_commands import commands

WAIT = 100_000


@pytest.fixture
def connected(chat, monkeypatch):
    activity = ExternalAgentActivity()
    service = ConversationService(chat.window.store.sessions_root, connected=activity.connected)
    service.project = conversation_service().project
    messages = AgentMessages(service, activity)
    monkeypatch.setattr(connected_agent_chat, "agent_messages", lambda: messages)
    monkeypatch.setattr(selector_ui, "conversation_service", lambda: service)
    code = service.create(session="1" * 32, agent="claude-code")
    service.send(code, "Сдвинь рамку")
    yield SimpleNamespace(service=service, code=code, session_id=service.session_id(code))
    service.close()


def test_dialogue_of_a_connected_agent_opens_in_the_window_and_starts_no_model(chat, connected, qtbot):
    window, own = chat.window, chat.window.store.session_id
    window.views.task_edit.setPlainText("Черновик для агента Screph")

    selector_ui.open_agent_conversation(chat.host, connected.code)

    page = window.views.connected_chat
    assert page.isVisible() and not window.views.task_edit.isVisible() and window.views.usage_button.isHidden()
    rows = {row["id"]: row for row in window.conversations.history_rows()}
    assert rows[connected.session_id]["subtitle"] == "Claude Code" and rows[connected.session_id]["title"] == "Сдвинь рамку"
    qtbot.waitUntil(lambda: bool(page._state), timeout=WAIT)
    page.field.setPlainText("И подпиши её")
    page.send_button.click()
    qtbot.waitUntil(lambda: not page.field.toPlainText(), timeout=WAIT)
    assert [row["content"] for row in connected.service.state(connected.code)["rows"]] == ["Сдвинь рамку", "И подпиши её"]
    assert not chat.sent

    window.submit_initial_task("Что это?")  # a button of the program asks the Screph agent
    qtbot.waitUntil(lambda: bool(chat.sent) and not window.is_chat_busy(), timeout=WAIT)
    assert window.views.task_edit.isVisible() and window.store.session_id not in (own, connected.session_id)
    assert len(connected.service.state(connected.code)["rows"]) == 2
    assert window.conversations.shows(connected.code) is False
    window.conversations.open(own)
    assert window.views.task_edit.toPlainText() == "Черновик для агента Screph"
    window.conversations.open(connected.session_id)
    window.conversations.show_screph()
    assert (window.store.session_id, window.views.task_edit.toPlainText()) == (own, "Черновик для агента Screph")


def test_archived_message_search_restores_mcp_controls_and_keeps_both_drafts(chat, connected, qtbot):
    from PySide6.QtCore import Qt
    from runtime.agent_hosts.mcp_server import McpClient
    from tests.test_agent_session_archive import age_connected, one_pass

    window, service = chat.window, connected.service
    client = McpClient("claude-code", "1" * 32)
    service.inbox(client, conversation_id=connected.code)
    service.reply(client, key="done", outcome="done", conversation_id=connected.code,
                  message_id=f"{connected.code}-1", text="Сдвинул на восемь пикселей")
    store = age_connected(service, connected.code, 100, qtbot)
    one_pass(store.sessions_root)
    assert not store.paths.session_dir.exists()
    views = window.views
    views.task_edit.setPlainText("Мой черновик")
    own = window.store.session_id
    window.conversations.refresh()
    panel = views.history_panel
    panel.archive_button.click()
    panel.search.setText("восемь пикселей")
    qtbot.waitUntil(lambda: panel.entries.count() == 1, timeout=WAIT)
    item = panel.entries.item(0)
    assert item.data(Qt.ItemDataRole.UserRole) == connected.session_id
    assert "Claude Code" in item.text() and not store.paths.session_dir.exists()
    qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                     pos=panel.entries.visualItemRect(item).center())
    qtbot.waitUntil(lambda: window.connected_dialogue == connected.code, timeout=WAIT)
    page = views.connected_chat
    qtbot.waitUntil(lambda: page.recipient is not None, timeout=WAIT)
    assert views.title_label.text() == "Агент MCP" and "Claude Code" in page.recipient_label.text()
    assert page.isVisible() and not views.composer_frame.isVisible() and views.codex_desktop_btn.isHidden()
    panel.search.clear()
    panel.archive_button.click()
    page.field.setPlainText("Ещё левее")
    page.send_button.click()
    qtbot.waitUntil(lambda: not page.field.toPlainText(), timeout=WAIT)
    assert service.state(connected.code)["rows"][-1]["content"] == "Ещё левее"
    qtbot.waitUntil(lambda: page.phrase_button.isVisible() or page.footer.more.isVisible(), timeout=WAIT)
    assert any(item["state"] == "queued" for item in page._state["messages"].values())
    page.field.setPlainText("Черновик MCP")
    window.conversations.open(own)
    assert views.task_edit.isVisible() and views.task_edit.toPlainText() == "Мой черновик"
    window.conversations.open(connected.session_id)
    assert page.isVisible() and page.field.toPlainText() == "Черновик MCP"
    assert not chat.sent


def test_the_next_start_returns_to_the_connected_agent(chat, connected, qtbot):
    window, own = chat.window, chat.window.store.session_id
    window.conversations.show_screph()
    window.conversations.open(connected.session_id)
    state = window.state_store.load()
    assert (state.selected_session_id, state.connected_session_id) == (own, connected.session_id)
    window.conversations.show_screph()
    assert not window.state_store.load().connected_session_id

    window.state_store.save(state)
    again = AgentWorkspaceWindow(
        runtime=chat.runtime, context=window.context, state_store=window.state_store, parent=chat.host,
        store=AgentWorkspaceStore(sessions_root=window.store.sessions_root, mirror_project_history=False))
    qtbot.addWidget(again)
    assert again.connected_dialogue == connected.code


def test_an_action_beside_its_task_is_decided_in_the_window_of_the_task(chat, connected, qtbot, monkeypatch):
    window, coordinator, brought = chat.window, conversation_coordinator(), []
    window.conversations.open(connected.session_id)
    window.views.tabs.setCurrentWidget(window.views.actions_scroll)
    window.store.append_action_record({
        "action_kind": "canvas.rename_elements", "status": "preview",
        "metadata": {"phase": "proposed_action", "action_request": {
            "kind": "canvas.rename_elements", "preview_token_digest": "1" * 64}}})
    shown = []
    monkeypatch.setattr(window.views.actions_list, "set_records", shown.append)
    window._refresh_action_cards()
    assert shown[-1][0]["status"] == "blocked"  # no window can apply it any more

    monkeypatch.setattr(coordinator, "owner_window", lambda *_dialogue: object())
    monkeypatch.setattr(coordinator, "focus", lambda session_id, requester: not brought.append(session_id))
    window._refresh_action_cards()
    assert shown[-1][0]["status"] == "preview"
    assert window._approve_action_record(shown[-1][0]) is None
    window._reject_action_record(shown[-1][0])
    window.conversations.open(connected.session_id)
    assert brought == [connected.session_id] * 3
    assert len(window.store.load_actions()) == 1


def test_the_page_of_actions_follows_the_work_of_the_agent(chat, connected, qtbot):
    window = chat.window
    window.conversations.open(connected.session_id)
    window.views.tabs.setCurrentWidget(window.views.actions_scroll)
    cards = window.views.actions_list._cards
    assert not cards
    window.store.append_action_record({"action_kind": "capture.seek_frame", "status": "applied"})  # by the task
    connected.service.send(connected.code, "Дальше")
    qtbot.waitUntil(lambda: len(window.views.actions_list._cards) == 1, timeout=WAIT)


def test_a_window_with_an_unsent_text_shows_it_instead_of_closing(chat, connected, qtbot, monkeypatch):
    window = chat.window
    monkeypatch.setattr(controller, "conversation_service", lambda: connected.service)
    monkeypatch.setattr(window, "_application_control_owned", True, raising=False)
    window.conversations.open(connected.session_id)
    window.views.connected_chat.field.setPlainText("Подпиши рамку")
    window.conversations.show_screph()
    assert window.views.task_edit.isVisible()

    assert window.close() is False
    assert window.connected_dialogue == connected.code
    assert window.views.connected_chat.isVisible()
    assert window.views.connected_chat.field.toPlainText() == "Подпиши рамку"
    window.views.connected_chat.field.clear()


def test_question_of_a_connected_agent_is_reachable_while_the_screph_agent_works(chat, connected, qtbot, monkeypatch):
    begun, end = Event(), Event()

    def answer(request, **_):
        begun.set()
        end.wait(WAIT / 1000)
        return AgentChatResult(request.request_id, request.session_id, "completed", answer="Готово")

    monkeypatch.setattr(chat.runtime, "run_chat_request", answer)
    window, own = chat.window, chat.window.store.session_id
    window.submit_task_text("Что это?")
    qtbot.waitUntil(begun.is_set, timeout=WAIT)

    window.conversations.open(connected.session_id)

    page = window.views.connected_chat
    assert page.isVisible() and window.store.session_id == own and window.is_chat_busy()
    assert window.conversations.shows(connected.code)
    end.set()
    qtbot.waitUntil(lambda: not window.is_chat_busy(), timeout=WAIT)
    assert page.isVisible()  # the end of that work does not take the page away
    window.set_initial_task("Ещё вопрос")
    assert window.views.task_edit.isVisible() and window.store.session_id == own
    assert [row["content"] for row in window.store.load_messages()][-1] == "Готово"
