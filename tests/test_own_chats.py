"""The chats of Codex and Claude Code: how Screph reads their lists, names the agents by them and shows them."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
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
    monkeypatch.setattr(chats, "claude_executable", lambda: Path("claude"))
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
    monkeypatch.setattr(chats, "codex_executable", lambda _settings: Path("codex"))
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
    def __init__(self, known):
        super(own_chats_window.AgentRoster, self).__init__()
        self.known, self.opened = known, []

    def schedule(self):
        pass

    watch = schedule

    def known_chats(self):
        return self.known

    def open_connected(self, agent, window, then):
        self.opened.append(agent)


class Connector(QObject):
    changed = Signal()

    def __init__(self, chats, problems, project):
        super().__init__()
        self.chats, self.problems, self.project_path, self.reading = chats, problems, project, False
        self.connected = []

    def refresh(self, settings, *, again=False):
        pass

    def connect_chat(self, window, settings, chat, known):
        self.connected.append((chat.chat_id, known.conversation_id if known else ""))


@pytest.fixture
def window(qtbot, tmp_path):
    agents = QWidget()
    qtbot.addWidget(agents)
    rows = [AgentChat(CODEX, THREAD, "Разметка меню", str(tmp_path), NOW),
            AgentChat(CLAUDE_CODE, "one", "Проверка рамок", "C:/site", NOW - timedelta(hours=1), "busy", 7),
            AgentChat(CLAUDE_CODE, "two", "", "C:/other", NOW - timedelta(hours=2), "waiting", 8)]
    there = MessageRecipient("", "s", CLAUDE_CODE, "Проверка рамок", "", False, chat_id="one", state="free")
    gone = MessageRecipient("k7m2q9", "old", CLAUDE_CODE, "Закрытый чат", "", True, chat_id="three", state="away",
                            chat_name="Закрытый чат", chat_folder="C:/site", written_at=NOW.isoformat())
    shown = own_chats_window.OwnChatsWindow(
        agents, None, Roster({"three": gone, "one": there}),
        connector=Connector(rows, {CODEX: "failed"}, str(tmp_path / "menu.json")))
    shown.present()
    return shown


def test_chats_of_the_project_come_first_and_each_connects_with_one_press(window):
    earlier, here, others = (window.tree.topLevelItem(number) for number in range(3))
    assert [group.text(0) for group in (earlier, here, others)] == [
        "Подключались к этому проекту", "Папка этого проекта", "Другие чаты"]
    items = [earlier.child(0), earlier.child(1), here.child(0), others.child(0)]
    assert [item.text(0).splitlines()[0] for item in items] == [
        "Проверка рамок", "Закрытый чат", "Разметка меню", "Без имени"]
    assert [item.font(0).bold() for item in items] == [True, True, False, False]
    assert "на связи · site" in items[0].text(0) and "открыт, ждёт вас" in items[3].text(0)
    buttons = [window.tree.itemWidget(item, 1) for item in items]
    assert [button.text() for button in buttons] == ["Написать", "Подключить", "Подключить", "Подключить"]
    assert "Codex: список чатов прочитать не удалось." in window.status.text()
    for button in buttons:
        window.show()
        button.click()
        assert not window.isVisible()
    assert [agent.session for agent in window._roster.opened] == ["s"]
    assert window._connector.connected == [("three", "k7m2q9"), (THREAD, ""), ("two", "")]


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


def test_the_agents_window_keeps_one_window_of_chats(qtbot, monkeypatch):
    monkeypatch.setattr(own_chats_window, "chat_connector", lambda: Connector([], {}, ""))
    agents = QWidget()
    qtbot.addWidget(agents)
    roster = Roster({})
    for _ in range(2):
        own_chats_window.show_own_chats(agents, None, roster)
    window, = agents.findChildren(own_chats_window.OwnChatsWindow)
    assert window.isVisible() and "Чатов нет." in window.status.text()
