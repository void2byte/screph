"""The chats of Codex and Claude Code: how Screph reads their lists, names the agents by them and shows them."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QPushButton, QWidget

from ai_agent.external.activity import ExternalAgentActivity
from ai_agent.external.chat_names import ChatNames
from ai_agent.ui import own_chats_window
from ai_agent.ui.agent_messages import MessageRecipient
from runtime.agent_hosts import chats
from runtime.agent_hosts.chats import CLAUDE_CODE, CODEX, AgentChat, ChatsUnavailable
from runtime.agent_hosts.mcp_server import McpClient

NOW = datetime.now(timezone.utc)
THREAD = "01a2aa01-a211-7053-965e-ff64ac869733"


def test_claude_code_lists_its_open_chats(monkeypatch):
    row = {"sessionId": "one", "name": "Разметка\nменю", "cwd": "C:/bot", "startedAt": 1766600000000,
           "status": "idle", "pid": 12}
    monkeypatch.setattr(chats, "_claude_executable", lambda: Path("claude"))
    monkeypatch.setattr(chats.subprocess, "run", lambda command, **about: SimpleNamespace(stdout=json.dumps([row])))
    chat, = chats.claude_chats()
    assert (chat.program, chat.chat_id, chat.name, chat.folder, chat.state, chat.process) == (
        CLAUDE_CODE, "one", "Разметка меню", "C:/bot", "idle", 12)
    monkeypatch.setattr(chats.subprocess, "run", lambda command, **about: SimpleNamespace(stdout=b"Unknown command"))
    with pytest.raises(ChatsUnavailable, match="failed"):
        chats.claude_chats()


def test_codex_is_asked_for_its_index_alone_and_nobody_is_signed_out(monkeypatch, tmp_path):
    from runtime.agent_hosts.codex import account_profile, rpc

    asked, started = [], []

    class Client:
        def __init__(self, command, *, cwd, env):
            started.append((command, env["CODEX_HOME"]))

        def request(self, method, params):
            asked.append((method, params))
            page = {"id": THREAD, "name": None, "preview": "Разметь меню", "cwd": "C:/bot", "updatedAt": 1766600000}
            return {"data": [page], "nextCursor": None if params.get("cursor") else "more"}

        def notify(self, method):
            asked.append((method, None))

        def close(self):
            asked.append(("closed", None))

    monkeypatch.setattr(rpc, "CodexRpcClient", Client)
    monkeypatch.setattr(chats, "_codex_executable", lambda _settings: Path("codex"))
    monkeypatch.setattr(account_profile, "existing_account_home", lambda: tmp_path)
    assert [(chat.program, chat.name) for chat in chats.codex_chats(None)] == [(CODEX, "Разметь меню")] * 2
    assert [method for method, _params in asked] == [
        "initialize", "initialized", "thread/list", "thread/list", "closed"]
    assert all(params["useStateDbOnly"] for method, params in asked if method == "thread/list")
    (command, home), = started
    assert home == str(tmp_path) and "forced_login_method" not in " ".join(command)


def test_the_agent_gets_the_name_of_the_nearest_chat_and_a_call_is_newer_than_its_state(qtbot):
    rows = [AgentChat(CLAUDE_CODE, "outer", "внешний", "", NOW, "busy", 5),
            AgentChat(CLAUDE_CODE, "one", "боты", "", NOW, "idle", 7)]
    activity = ExternalAgentActivity()
    activity._names = ChatNames(activity._names_changed.emit, read=lambda: rows, ancestors=lambda process: (9, 7, 5))
    client = McpClient("claude-code", "a" * 32, 9)
    activity.client_signal(client, "alive")
    activity.sessions()
    qtbot.waitUntil(lambda: activity.sessions()[0].chat_name == "боты", timeout=10000)
    assert (activity.sessions()[0].chat_id, activity.sessions()[0].chat_state) == ("one", "idle")
    activity.record_call("screph_app_view", client)
    assert (activity.sessions()[0].chat_name, activity.sessions()[0].chat_state) == ("боты", "")


class Roster(own_chats_window.AgentRoster):
    def __init__(self, connected):
        super(own_chats_window.AgentRoster, self).__init__()
        self.there, self.opened = connected, []

    def schedule(self):
        pass

    watch = schedule

    def connected_chats(self):
        return self.there

    def open_connected(self, agent, window, then):
        self.opened.append(agent)


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    agents = QWidget()
    qtbot.addWidget(agents)
    rows = [AgentChat(CODEX, THREAD, "Разметка меню", str(tmp_path), NOW),
            AgentChat(CLAUDE_CODE, "one", "Проверка рамок", "C:/site", NOW - timedelta(hours=1), "busy"),
            AgentChat(CLAUDE_CODE, "two", "", "C:/other", NOW - timedelta(hours=2), "waiting")]
    monkeypatch.setattr(own_chats_window, "conversation_service",
                        lambda: SimpleNamespace(project=SimpleNamespace(path=str(tmp_path / "menu.json"))))
    agent = MessageRecipient("", "s", CLAUDE_CODE, "Проверка рамок", "", False, chat_id="one")
    shown = own_chats_window.OwnChatsWindow(agents, None, Roster({"one": agent}),
                                            read=lambda _settings: (rows, {CODEX: "failed"}))
    shown.present()
    qtbot.waitUntil(lambda: shown.tree.topLevelItemCount() == 2, timeout=10000)
    return shown


def test_the_window_offers_what_each_chat_allows(window, monkeypatch):
    here, others = (window.tree.topLevelItem(number) for number in range(2))
    assert (here.text(0), here.childCount(), others.childCount()) == ("Папка этого проекта", 1, 2)
    assert "работает · подключён к Screph · site" in others.child(0).text(0)
    assert "Без имени" in others.child(1).text(0) and "ждёт вас · не подключён" in others.child(1).text(0)
    buttons = [window.tree.itemWidget(item, 1) for item in (here.child(0), others.child(0), others.child(1))]
    assert [button.text() for button in buttons] == ["Открыть в Codex", "Написать", "Настроить подключение…"]
    assert "Codex: список чатов прочитать не удалось." in window.status.text()

    opened, asked = [], []
    monkeypatch.setattr("runtime.agent_hosts.codex.desktop.os", SimpleNamespace(
        name="nt", startfile=lambda url, _verb: opened.append(url)))
    monkeypatch.setattr(own_chats_window, "settings_window", lambda: SimpleNamespace(
        external_agent_connection_requested=SimpleNamespace(emit=lambda: asked.append(True))))
    buttons[0].click()
    buttons[2].click()
    assert opened == [f"codex://threads/{THREAD}"] and asked == [True] and window.isVisible()
    buttons[1].click()
    assert [agent.session for agent in window._roster.opened] == ["s"] and not window.isVisible()


def test_the_search_goes_over_names_and_folders(window):
    def left():
        return [group.child(place).text(0).splitlines()[0]
                for number in range(window.tree.topLevelItemCount())
                for group in [window.tree.topLevelItem(number)] if not group.isHidden()
                for place in range(group.childCount()) if not group.child(place).isHidden()]

    window.search.setText("site рамок")
    assert left() == ["Проверка рамок"]
    window.program.setCurrentIndex(1)
    assert left() == [] and "Нет совпадений." in window.status.text()
    window.search.clear()
    assert left() == ["Разметка меню"]
    assert all(not button.autoDefault() for button in window.findChildren(QPushButton))


def test_the_list_of_agents_opens_the_window(qtbot, monkeypatch):
    from ai_agent.ui.agent_list import AgentList

    monkeypatch.setattr(own_chats_window, "codex_chats", lambda _settings: [])
    monkeypatch.setattr(own_chats_window, "claude_chats", lambda: [])
    agents = QWidget()
    qtbot.addWidget(agents)
    roster = Roster({})
    roster.rows = ()
    agents.conversations = SimpleNamespace(shown=("", ""))
    shown = AgentList(agents, None, roster, agents)
    shown.chats_button.click()
    shown.chats_button.click()
    qtbot.waitUntil(lambda: "Чатов нет." in shown._chats.status.text(), timeout=10000)
    assert shown._chats.isVisible() and len(agents.findChildren(own_chats_window.OwnChatsWindow)) == 1
