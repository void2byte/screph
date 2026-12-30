"""One press opens a chat of Claude Code or Codex which comes to its dialogue in Screph."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QComboBox, QMessageBox, QWidget

from ai_agent.conversations.service import ConversationProject, ConversationService
from ai_agent.external import chat_launch
from ai_agent.external.activity import ExternalAgentActivity
from ai_agent.external.chat_launch import ChatLaunch, ChatNotOpened, check_launch, open_chat
from ai_agent.ui import chat_connector, responder_choice
from ai_agent.ui.agent_messages import AgentMessages
from ai_agent.ui.chat_connector import ChatConnector
from ai_agent.ui.responder_choice import ResponderMenu
from runtime.agent_hosts.chats import CLAUDE_CODE, CODEX, AgentChat
from runtime.agent_hosts.mcp_server import McpClient
from runtime.agent_hosts.programs import APPLICATION, TERMINAL, AgentProgram

COMMAND = {"command": r"C:\Py\python.exe", "args": ["client.py", "--stdio"]}
OLD = AgentChat(CLAUDE_CODE, "old", "Прежний чат", "", datetime.now(timezone.utc))
PROGRAMS = (AgentProgram(CLAUDE_CODE, (APPLICATION, TERMINAL), Path("claude")),
            AgentProgram(CODEX, (TERMINAL,), Path("codex")))


@pytest.fixture
def started(monkeypatch, tmp_path):
    """The commands which would open a window; no program starts and no settings of the person are read."""
    commands = []
    monkeypatch.setattr(chat_launch, "open_terminal", lambda command, folder: commands.append((command, folder)))
    monkeypatch.setattr(chat_launch, "publish_client_config", lambda _command: tmp_path / "claude-code.json")
    monkeypatch.setattr(chat_launch, "prepare_codex_workspace", lambda _command: tmp_path)
    monkeypatch.setattr(chat_launch, "settings_path", lambda: tmp_path / ".claude.json")
    monkeypatch.setattr(chat_launch, "find_command", lambda _settings: COMMAND)
    monkeypatch.setattr(chat_launch, "claude_chats", lambda: [AgentChat(
        CLAUDE_CODE, "open", "", "", OLD.changed, "idle", 7)])
    return commands


def test_a_chat_in_a_terminal_gets_the_server_with_its_start(started, tmp_path):
    claude, codex = PROGRAMS
    for launch in (ChatLaunch(claude, TERMINAL, title="Screph"), ChatLaunch(claude, TERMINAL, OLD),
                   ChatLaunch(claude, TERMINAL, AgentChat(CLAUDE_CODE, "open", "", "", OLD.changed)),
                   ChatLaunch(codex, TERMINAL),
                   ChatLaunch(codex, TERMINAL, AgentChat(CODEX, "t", "", "", OLD.changed))):
        open_chat(None, launch, check_launch(None, launch), "Привет")
    new, former, copy, codex_new, codex_former = (command for command, _folder in started)
    config = ["--mcp-config", str(tmp_path / "claude-code.json"), "--allowedTools", "mcp__screph"]
    assert new == ["claude", "Привет", *config, "--name", "Screph"]
    assert former == ["claude", "Привет", *config, "--resume", "old"]
    assert copy == [*former[:-1], "open", "--fork-session"]  # it is open in another window
    assert r'mcp_servers.screph.command="C:\\Py\\python.exe"' in codex_new
    assert codex_new[-1] == "Привет" and codex_former[-3:] == ["resume", "t", "Привет"]
    assert not (tmp_path / ".claude.json").exists()


def test_the_application_gets_an_entry_only_after_the_yes_of_the_person(started, monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(chat_launch, "open_claude_application", lambda folder, prompt: opened.append(prompt))
    settings = tmp_path / ".claude.json"
    settings.write_text('{"theme": "dark"}', encoding="utf-8")
    launch = ChatLaunch(PROGRAMS[0], APPLICATION)
    with pytest.raises(ChatNotOpened) as refused:
        check_launch(None, launch)
    assert (refused.value.code, refused.value.detail) == ("asked", "absent")
    assert settings.read_text(encoding="utf-8") == '{"theme": "dark"}'
    allowed = ChatLaunch(PROGRAMS[0], APPLICATION, entry_allowed=True)
    open_chat(None, allowed, check_launch(None, allowed), "Привет")
    assert opened == ["Привет"] and "client.py" in settings.read_text(encoding="utf-8")
    assert check_launch(None, launch) == COMMAND  # and nobody is asked again


@pytest.fixture
def desk(qtbot, monkeypatch, tmp_path):
    activity = ExternalAgentActivity()
    service = ConversationService(tmp_path / "sessions", connected=activity.connected)
    service.project = ConversationProject(path=str(tmp_path / "menu.json"))
    messages = AgentMessages(service, activity)
    prompts = []
    monkeypatch.setattr(chat_connector, "conversation_service", lambda: service)
    monkeypatch.setattr(chat_connector, "check_launch", lambda _settings, _launch: COMMAND)
    monkeypatch.setattr(chat_connector, "open_chat", lambda _s, launch, _c, prompt: prompts.append((launch, prompt)))
    monkeypatch.setattr(chat_connector, "AIAgentSettingsAccess", lambda _settings: SimpleNamespace(
        connected_agents_enabled=lambda: True))
    connector = ChatConnector(messages, read=lambda _settings: ([OLD], {}), programs=lambda _settings: PROGRAMS)
    connector.programs = PROGRAMS
    window = QWidget()
    qtbot.addWidget(window)
    window.opened = []
    window.views = SimpleNamespace(say=lambda _text: None, shows_connected=False,
                                   conversation_controls=SimpleNamespace(backend=QComboBox(window)))
    window.begun = []
    window.dialogue_context = lambda: "the selection"
    window.conversations = SimpleNamespace(
        open=window.opened.append, locked=False, default_backend=lambda: "openhands",
        new=lambda backend, *, context: window.begun.append((backend, context)))
    window.focus_field = lambda: None
    window._agent_settings_manager = lambda: None
    window.recipient = None
    yield SimpleNamespace(service=service, activity=activity, messages=messages, connector=connector, window=window,
                          prompts=prompts)
    service.close()


def test_the_dialogue_opens_at_once_and_the_same_chat_comes_back_to_it(qtbot, desk):
    desk.connector.connect_chat(desk.window, None, OLD)
    qtbot.waitUntil(lambda: bool(desk.prompts) and bool(desk.window.opened), timeout=10000)
    (launch, prompt), = desk.prompts
    row, = desk.messages._recipients()
    assert row.conversation_id in prompt and "Screph «menu»" in prompt and launch.place == TERMINAL
    assert row.invited and row.asleep and (row.chat_id, row.chat_name) == ("old", "Прежний чат")
    assert desk.window.opened == [desk.service.session_id(row.conversation_id)]

    # The chat names the dialogue once; with its next connection it need not.
    for session in ("1" * 32, "2" * 32):
        client = McpClient("claude-code", session, 9)
        desk.activity._names.find = lambda wanted, _process: SimpleNamespace(chat=OLD, read_at=0.0)
        desk.activity.client_signal(client, "alive")
        if session[0] == "1":
            desk.service.inbox(client, conversation_id=row.conversation_id)
        back, = desk.messages._recipients()
        assert (back.conversation_id, back.session, back.invited) == (row.conversation_id, session, False)
        desk.activity.client_signal(client, "bye")
    gone, = desk.messages._recipients()
    assert gone.state == "away" and gone.chat_id == "old"

    qtbot.waitUntil(lambda: not desk.connector._launch_job.is_running, timeout=10000)
    desk.connector.again(desk.window, None, gone)
    qtbot.waitUntil(lambda: len(desk.prompts) == 2, timeout=10000)
    assert row.conversation_id in desk.prompts[1][1] and len(desk.service.conversations()) == 1


def test_a_closed_access_is_opened_only_by_the_person(qtbot, desk, monkeypatch):
    allowed = []
    monkeypatch.setattr(chat_connector, "AIAgentSettingsAccess", lambda _settings: SimpleNamespace(
        connected_agents_enabled=lambda: bool(allowed)))
    monkeypatch.setattr(chat_connector, "set_connected_agents_access", lambda _settings, value: allowed.append(value))
    desk.connector.begin(desk.window, None, PROGRAMS[0], TERMINAL)
    question, = desk.window.findChildren(QMessageBox)
    assert not desk.prompts and not desk.service.conversations()
    next(button for button in question.buttons() if "Открыть доступ" in button.text()).click()
    qtbot.waitUntil(lambda: bool(desk.prompts), timeout=10000)
    assert allowed == [True]


def test_the_menu_shows_programs_and_puts_the_chats_of_the_project_first(qtbot, desk, monkeypatch):
    class Roster(QObject):
        changed = Signal()

        def connected_agents(self):
            return ()

        def known_chats(self):
            return {agent.chat_id: agent for agent in desk.messages._recipients() if agent.chat_id}

    code = desk.service.create(session="", agent=CLAUDE_CODE)
    desk.service.remember_chat(code, {"program": CLAUDE_CODE, "id": "closed", "name": "Разметка & меню"})
    monkeypatch.setattr(responder_choice, "settings_window", lambda: None)
    monkeypatch.setattr(desk.connector, "refresh", lambda _settings: None)
    desk.connector.chats = [OLD]
    menu = ResponderMenu(desk.window, connector=desk.connector, roster=Roster())
    menu.open_at(desk.window, begin=True)
    names = [action.text() for action in menu.actions()]
    assert names == ["Агент Screph", "Screph", "OpenHands", "Codex внутри Screph",
                     "Подключить по MCP", CLAUDE_CODE, CODEX, "Другой агент или настройки…"]
    assert menu.activeAction().text() == "OpenHands"  # the usual one: Enter is enough
    menu.activeAction().trigger()
    assert desk.window.begun == [("openhands", "the selection")]
    claude = [action.text() for action in menu._programs[CLAUDE_CODE].actions()]
    assert claude[:4] == ["Новый чат в приложении", "Новый чат в терминале", "Подключались к этому проекту",
                          "Разметка && меню"]
    assert claude[4] == "Другие чаты" and claude[5].startswith("Прежний чат\t")
    former = menu._programs[CLAUDE_CODE].actions()[3]
    assert former.font().bold() and not former.icon().isNull()
    assert "Новый чат в приложении" not in [action.text() for action in menu._programs[CODEX].actions()]
    former.trigger()
    qtbot.waitUntil(lambda: bool(desk.prompts), timeout=10000)
    desk.window.conversations.locked = True
    menu.open_at(desk.window, begin=True)
    # The work of this window goes on, and a chat of another program can begin beside it.
    assert [action.isEnabled() for action in menu.actions()[1:4]] == [False] * 3 and menu.actions()[5].isEnabled()
    assert code in desk.prompts[0][1] and desk.prompts[0][0].chat.chat_id == "closed"
    menu.close()


def test_a_dialogue_with_codex_is_paid_by_the_source_of_its_models():
    from ai_agent.conversations.controller import payment

    settings = SimpleNamespace(get_setting=lambda _name, default=None: default)
    assert [payment(settings, "codex", source) for source in ("", "chatgpt", "opencodex")] == [
        "chatgpt", "chatgpt", "opencodex"]
