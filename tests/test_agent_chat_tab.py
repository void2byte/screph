"""The one chat of the Selector stands in its right panel or in a window of its own and takes the objects of a menu."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget, QMainWindow, QMenu, QWidget

from ai_agent import AIAgentRuntime
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.message_queue import MessageQueue
from ai_agent.history import AgentHistoryStore
from ai_agent.ui import agent_messages, agent_roster
from ai_agent.ui.chat_tab import install_selector_chat_tab
from feedback.store import FeedbackStore
from gui.agent_composition import configure_builtin_agent_ui
from gui.feedback.message_action import add_message_action
from gui.feedback.workspace import FeedbackWorkspace
from screen_selector.selector.ui.shell.info_dock_tabs import InfoDockTabs
from tests.test_agent_message_queue import ENTRY, picture
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager
from tests.test_feedback_agent_window import Selector
from ui_common import agent_ui_hooks
from ui_common.context_picker.objects import ObjectOwners


@pytest.fixture
def desk(qtbot, tmp_path, monkeypatch):
    """A window of the Selector with its right panel, a project of two frames and the chat in the panel."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(agent_ui_hooks, "_hooks", None)
    monkeypatch.setattr(agent_messages, "_messages", None)
    monkeypatch.setattr(agent_roster, "_roster", None)
    configure_builtin_agent_ui()
    main = QMainWindow()
    qtbot.addWidget(main)
    main.setCentralWidget(QWidget())
    dock = QDockWidget("Информация", main)
    information = QWidget()
    information.setMinimumWidth(200)
    main.info_dock_tabs = InfoDockTabs(dock, information)
    main.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    main.settings_manager = _FakeSettingsManager({"ai_agent.enabled": True})
    main.ai_agent_runtime = AIAgentRuntime(settings_manager=main.settings_manager, history_store=AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", mirror_project_history=False))

    workspace = FeedbackWorkspace(SimpleNamespace(get_setting=lambda _name, default=None, **_: default),
                                  store=FeedbackStore(tmp_path / "draft.json"))
    project = Selector(main)
    project.names = {"a": "Вход", "b": "Выход"}
    workspace.owners = ObjectOwners()
    workspace.owners.register("selector", project)
    workspace.agent_delivery.use(agent_messages.agent_messages())
    workspace.register_surface(main, "selector:test")
    workspace.picker.register_provider(main, project)
    main._feedback_binding = SimpleNamespace(workspace=workspace)

    def message(native):
        menu = QMenu(main)
        add_message_action(menu, main, ({"id": native},))
        menu.actions()[0].trigger()

    tab = install_selector_chat_tab(main)
    main.resize(1200, 900)
    main.show()
    main.info_dock_tabs.set_current("chat")
    yield SimpleNamespace(main=main, dock=dock, tabs=main.info_dock_tabs, tab=tab, chat=main.ai_agent_workspace,
                          project=project, message=message)
    main.ai_agent_workspace.close()
    workspace.cleanup()


def listed(chat):
    rows = chat.attachments.objects.list
    return [rows.item(row).text() for row in range(rows.count())]


def test_the_chat_moves_with_what_the_person_has_begun(desk, qtbot):
    chat, field = desk.chat, desk.chat.views.task_edit
    field.setPlainText("Сдвинь к краю")
    desk.message("a")
    assert desk.tab.holds_chat() and chat.isVisible()

    chat.views.place_button.click()
    assert chat.isWindow() and chat.isVisible() and not desk.tab.holds_chat()
    assert field.toPlainText() == "Сдвинь к краю" and listed(chat) == ["1: Рамка «Вход»"]

    chat.close()  # its tab is on the screen, so the chat comes back there
    qtbot.waitUntil(desk.tab.in_sight)
    assert desk.main.ai_agent_workspace is chat and chat.isVisible()
    assert field.toPlainText() == "Сдвинь к краю" and chat.attachments.isVisible()


def test_an_object_of_a_menu_goes_to_the_chat_which_the_person_sees(desk):
    desk.message("a")
    assert desk.tab.in_sight() and listed(desk.chat) == ["1: Рамка «Вход»"]

    desk.tabs.show_information()
    desk.message("b")
    assert desk.chat.isWindow() and desk.chat.isVisible() and desk.tabs.current() == "information"
    assert listed(desk.chat) == ["1: Рамка «Вход»", "2: Рамка «Выход»"]


@pytest.fixture
def connected(desk, monkeypatch):
    """An agent which has no dialogue yet is the only one in the list, and the chat is closed."""
    messages = agent_messages.agent_messages()
    monkeypatch.setattr(messages, "refresh", lambda **_options: None)
    monkeypatch.setattr(messages, "rows", (agent_messages.MessageRecipient(
        "", "s" * 32, "Claude Code", "", "", False),))
    monkeypatch.setattr(messages, "begin", lambda _agent: 900)
    desk.chat.views.place_button.click()
    desk.tabs.show_information()
    desk.chat.close()
    return messages


def test_objects_wait_for_the_dialogue_of_their_agent(desk, connected):
    desk.message("a")
    assert desk.chat.isVisible() and not listed(desk.chat)
    connected.done.emit(900, "there is no such dialogue")
    assert not listed(desk.chat)
    assert "диалог с агентом Claude Code не открылся" in desk.chat.views.status_label.text()


def test_menu_keeps_the_object_in_the_selector_while_mcp_owns_the_task(desk, connected, monkeypatch, qtbot):
    from ai_agent.conversations.coordination import conversation_coordinator
    from ai_agent.conversations.service import ConversationService
    from ai_agent.ui.workspace import AgentWorkspaceWindow

    field = desk.chat
    root = field.store.sessions_root
    service = ConversationService(root)
    monkeypatch.setattr(agent_roster, "conversation_service", lambda: service)
    monkeypatch.setattr(connected, "_service", service)
    code = service.create(session="a" * 32, agent="tester")
    session = service.session_id(code)
    store = AgentWorkspaceStore(sessions_root=root, session_id=session, mirror_project_history=False)
    task = AgentWorkspaceWindow(runtime=field.runtime, context=field.context, store=store,
                                application_control_owned=True)
    qtbot.addWidget(task)
    task._controlled_attached, task._controlled_execution = True, "external"
    coordinator = conversation_coordinator()
    coordinator.register(task)
    monkeypatch.setattr(connected, "rows", (agent_messages.MessageRecipient(
        code, "a" * 32, "tester", "Проверка", "", False),))
    try:
        desk.message("a")
        assert desk.tab.in_sight() and not task.isVisible()
        assert field.conversations.shown == (session, code)
        assert field.history_read_only and coordinator.owner_window(session, root) is task
        assert listed(field) == ["1: Рамка «Вход»"]
        discarded = []
        monkeypatch.setattr(field.runtime, "discard_tool_previews", lambda **args: discarded.append(args))
        field.conversations.show_screph()
        assert {"session_id": session} not in discarded
    finally:
        coordinator.unregister(task)
        task._controlled_attached = False
        task.close()
        service.close()


def test_a_closed_chat_is_still_the_one_written_to_last(desk, connected, monkeypatch):
    assert desk.tab.recipient.agent == "Claude Code"
    monkeypatch.setattr(type(desk.chat.queued_messages), "written_at", "2026-12-24T12:00:00+00:00")
    assert desk.tab.recipient.own
    desk.message("a")
    assert listed(desk.chat) == ["1: Рамка «Вход»"]


def test_the_chat_comes_with_the_program_which_was_minimized(desk, qtbot):
    chat, task = desk.chat, desk.chat._task_state
    chat.views.place_button.click()
    desk.main.showMinimized()
    chat.close()
    qtbot.wait(50)
    assert not desk.tab.holds_chat()
    desk.main.showNormal()
    qtbot.waitUntil(desk.tab.in_sight)

    desk.tabs.show_information()
    desk.main.showMinimized()
    task.phase = "awaiting_confirmation"
    try:
        chat._compact_chat.require_attention()
        assert desk.tab.holds_chat()
        desk.main.showNormal()
        qtbot.waitUntil(lambda: chat.isWindow() and chat.isVisible())
        assert desk.tabs.current() == "information"
    finally:
        task.phase = "idle"


def test_objects_do_not_stay_behind_when_the_text_would_go_to_codex(desk):
    chat, field = desk.chat, desk.chat.views.task_edit
    desk.message("a")
    field.setPlainText("Сдвинь к краю")
    chat.open_in_codex()
    assert "Уберите объекты" in chat.views.status_label.text()
    assert field.toPlainText() == "Сдвинь к краю" and listed(chat) == ["1: Рамка «Вход»"]


def test_a_frame_of_the_field_goes_together_with_the_pictures_of_objects(tmp_path):
    queue = MessageQueue(AgentWorkspaceStore(sessions_root=tmp_path, session_id="chat", mirror_project_history=False))
    frame = object()
    queue.send("Сравни", metadata={}, pictures=[frame], objects=[ENTRY], images=[picture("red")])
    batch = queue.next_batch()
    assert batch.pictures[0] is frame and batch.pictures[1].source["shows"] == "object" and not batch.notes
    batch = queue.next_batch(current=lambda pictures: frame not in pictures)  # it is not on the Canvas any more
    assert [item.source["shows"] for item in batch.pictures] == ["object"] and "not available" in batch.notes[0]


def test_a_message_which_cannot_go_stays_with_its_objects(desk, qtbot, monkeypatch):
    chat, field = desk.chat, desk.chat.views.task_edit
    desk.message("a")
    desk.message("b")
    field.setPlainText("Сдвинь обе")
    del desk.project.names["b"]
    chat.submit_task()
    assert "Уже нет в проекте: № 2" in chat.views.status_label.text()
    assert field.toPlainText() == "Сдвинь обе" and len(listed(chat)) == 2

    chat.attachments.remove_gone()
    sent = []

    def send(text, **options):
        sent.append((text, options["objects"]))
        if len(sent) == 1:
            raise OSError("Диск переполнен")

    monkeypatch.setattr(chat.queued_messages.queue, "send", send)
    chat.submit_task()
    qtbot.waitUntil(lambda: len(sent) == 1)
    assert chat.views.status_label.text() == "Диск переполнен"
    assert field.toPlainText() == "Сдвинь обе" and listed(chat) == ["1: Рамка «Вход»"]
    assert chat.attachments.isEnabled()

    chat.submit_task()
    qtbot.waitUntil(lambda: len(sent) == 2)
    text, objects = sent[1]
    assert text == "Сдвинь обе" and len(objects) == 1
    assert not field.toPlainText() and not chat.attachments.filled and not chat.attachments.isVisible()


def test_the_chat_does_not_widen_the_selector(desk):
    desk.message("a")
    with_chat = desk.main.minimumSizeHint().width(), desk.dock.minimumSizeHint().width()
    desk.tabs.show_information()
    assert with_chat == (desk.main.minimumSizeHint().width(), desk.dock.minimumSizeHint().width())
    assert desk.chat.minimumSizeHint().width() <= 320  # the font of a run without a screen is wider
