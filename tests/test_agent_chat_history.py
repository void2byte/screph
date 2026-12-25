import os
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QTextEdit, QWidget

from ui_common.agent_chat.history_panel import ChatHistoryPanel


ROWS = [
    {"id": "first", "title": "Проверить обработку изображения", "subtitle": "Codex", "date": "2026-10-01"},
    {"id": "second", "title": "Подготовить документацию", "subtitle": "OpenHands", "date": "2026-09-30"},
]


def test_history_search_selection_and_new_use_public_controls(qtbot):
    panel = ChatHistoryPanel()
    qtbot.addWidget(panel)
    panel.resize(260, 500)
    panel.show()
    with qtbot.assertNotEmitted(panel.conversation_selected):
        panel.render(ROWS, "first")
    assert panel.entries.currentItem().data(Qt.ItemDataRole.UserRole) == "first"
    with qtbot.waitSignal(panel.conversation_selected) as signal:
        item = panel.entries.item(1)
        qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=panel.entries.visualItemRect(item).center())
    assert signal.args == ["second"]
    panel.search.setText("openhands")
    assert panel.entries.count() == 1
    assert "Подготовить документацию" in panel.entries.item(0).text()
    with qtbot.waitSignal(panel.new_requested):
        qtbot.mouseClick(panel.new_button, Qt.MouseButton.LeftButton)
    panel.search.setText("неизвестный")
    assert panel.entries.count() == 0
    assert panel.status.text() == "Нет совпадений."


def test_image_processing_history_is_separate_and_collapsed_until_clicked(qtbot):
    panel = ChatHistoryPanel()
    qtbot.addWidget(panel)
    panel.resize(340, 600)
    panel.show()
    rows = ROWS + [{"id": "roi-A", "title": "Площадь пластин", "category": "image_processing"}]
    with qtbot.assertNotEmitted(panel.conversation_selected):
        panel.render(rows, "first")
    assert panel.entries.count() == 2
    assert panel.image_entries.count() == 1
    assert panel.image_group.isVisible()
    assert not panel.image_group.isChecked()
    assert panel.image_entries.isHidden()
    qtbot.mouseClick(panel.image_group, Qt.MouseButton.LeftButton)
    assert panel.image_entries.isVisible()
    with qtbot.waitSignal(panel.conversation_selected) as signal:
        item = panel.image_entries.item(0)
        qtbot.mouseClick(panel.image_entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=panel.image_entries.visualItemRect(item).center())
    assert signal.args == ["roi-A"]
    panel.render(rows, "roi-A")
    panel.retranslate_ui()
    assert panel.image_group.isChecked()
    assert panel.image_entries.currentItem().data(Qt.ItemDataRole.UserRole) == "roi-A"
    assert panel.image_group.font().bold()
    panel.set_busy(True)
    assert not panel.image_entries.isEnabled()
    assert panel.image_group.isEnabled()


def test_search_finds_processing_history_without_implicitly_expanding(qtbot):
    panel = ChatHistoryPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.render(ROWS + [{"id": "roi-A", "title": "Пластины", "category": "image_processing"}], "roi-A")
    panel.search.setText("пластины")
    assert panel.entries.isHidden()
    assert panel.image_group.isVisible()
    assert panel.image_entries.count() == 1
    assert panel.image_entries.isHidden()
    assert panel.status.isHidden()
    panel.search.setText("ничего подобного")
    assert panel.image_group.isHidden()
    assert panel.status.text() == "Нет совпадений."


def test_busy_blocks_navigation_but_history_toggle_stays_available(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    layout = QHBoxLayout(host)
    splitter = QSplitter(host)
    layout.addWidget(splitter)
    panel = ChatHistoryPanel(splitter)
    chat = QTextEdit(splitter)
    splitter.addWidget(panel)
    splitter.addWidget(chat)
    splitter.setSizes([240, 560])
    host.resize(850, 500)
    host.show()
    panel.render(ROWS, "first")
    panel.set_busy(True)
    assert not panel.new_button.isEnabled()
    assert not panel.entries.isEnabled()
    assert panel.toggle_button.isEnabled()
    with qtbot.assertNotEmitted(panel.new_requested), qtbot.assertNotEmitted(panel.conversation_selected):
        qtbot.mouseClick(panel.new_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=panel.entries.visualItemRect(panel.entries.item(1)).center())
    previous_chat_width = chat.width()
    qtbot.mouseClick(panel.toggle_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not panel.body.isVisible())
    assert panel.width() < 60
    assert chat.width() > previous_chat_width
    assert panel.toggle_button.accessibleName() == "Показать историю"
    qtbot.mouseClick(panel.toggle_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(panel.body.isVisible)
    assert panel.width() >= 180
    panel.set_busy(False)
    assert panel.new_button.isEnabled() and panel.entries.isEnabled()


def test_workspace_history_preserves_backend_and_native_bindings(qtbot, tmp_path, monkeypatch):
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
    from ai_agent.conversations.store import ConversationStore
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime
    import llm.core.chatgpt
    from llm.core.chatgpt import ChatGPTState

    monkeypatch.setattr(llm.core.chatgpt, "get_chatgpt_service", lambda _: SimpleNamespace(
        snapshot=ChatGPTState(), runtime_error="runtime_unavailable", executable=""))
    runtime = _FakeWorkspaceActionRuntime()
    runtime.action_router = SimpleNamespace(adapters={})
    runtime.settings_manager.set_setting("ai_agent.agent.default_backend", "openhands")
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    window = AgentWorkspaceWindow(runtime=runtime, store=store,
                                  state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    qtbot.addWidget(window)
    window.show()
    panel = window.views.history_panel
    first = window.store.session_id
    window.store.append_message(role="user", content="Проверить первый проект")
    window.conversations.new("codex")
    second = window.store.session_id
    window.store.append_message(role="user", content="Настроить второй проект")
    binding = ConversationStore(window.store)
    data = binding.read()
    binding.write({**data, "native_thread_id": "native-fixture"})
    window.conversations.refresh()
    assert any("Проверить первый проект" in panel.entries.item(i).text() for i in range(panel.entries.count()))
    window.skills_controller._use({"name": "fixture", "path": "C:/skills/fixture/SKILL.md"}, window.skills_controller._current_scope())
    with qtbot.waitSignal(panel.conversation_selected):
        item = next(panel.entries.item(i) for i in range(panel.entries.count())
                    if panel.entries.item(i).data(Qt.ItemDataRole.UserRole) == first)
        qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                         pos=panel.entries.visualItemRect(item).center())
    assert window.store.session_id == first
    assert ConversationStore(window.store).read()["backend_id"] == "openhands"
    assert window.skills_controller.selected_paths("$fixture") == ()
    item = next(panel.entries.item(i) for i in range(panel.entries.count())
                if panel.entries.item(i).data(Qt.ItemDataRole.UserRole) == second)
    qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                     pos=panel.entries.visualItemRect(item).center())
    qtbot.waitUntil(lambda: window.store.session_id == second)
    assert ConversationStore(window.store).read()["native_thread_id"] == "native-fixture"
    assert window.views.conversation_controls.backend.currentData() == "codex"
    assert window.skills_controller.button.isEnabled()
    output = os.environ.get("SCREPH_AGENT_HISTORY_UI_PREVIEW")
    if output:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        assert window.grab().save(str(target))
    window.views.set_chat_input_enabled(False, can_stop=True)
    assert not panel.new_button.isEnabled() and panel.entries.isEnabled()  # other dialogues stay open to the person
    window.close()


def test_history_component_preview(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    layout = QHBoxLayout(host)
    splitter = QSplitter(host)
    layout.addWidget(splitter)
    panel = ChatHistoryPanel(splitter)
    chat = QTextEdit(splitter)
    chat.setPlainText("Проверить обработку изображения\n\nCodex\nНастроим схему и проверим результат обработки.")
    panel.render(ROWS, "first")
    splitter.setSizes([250, 600])
    host.resize(900, 520)
    host.show()
    panel.retranslate_ui()
    assert panel.search.accessibleName() == "Поиск диалогов"
    assert panel.entries.currentItem().data(Qt.ItemDataRole.UserRole) == "first"
    output = os.environ.get("SCREPH_HISTORY_UI_PREVIEW")
    if output:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        assert host.grab().save(str(target))


def test_conversation_scope_precedes_visible_limit_and_keeps_selected():
    from ai_agent.conversations.controller import ConversationController

    metadata = {"project_path": "owned", "competence": "canvas"}
    indexed = [{"session_id": f"foreign-{i}", "metadata": {**metadata, "project_path": "foreign"}} for i in range(150)]
    indexed.extend({"session_id": f"owned-{i}", "metadata": metadata} for i in range(110))
    indexed.append({"session_id": "wrong-competence", "metadata": {**metadata, "competence": "model_training"}})
    calls = []

    def list_sessions(*, limit, archived=False):
        calls.append(limit)
        return indexed[:limit]

    controller = ConversationController.__new__(ConversationController)
    controller.workspace = SimpleNamespace(
        _session_metadata=lambda: metadata,
        store=SimpleNamespace(session_id="owned-109", list_sessions=list_sessions),
    )
    visible = controller.rows()
    assert visible[0]["session_id"] == "owned-109"
    assert len(visible) == 101
    assert all(row["metadata"] == metadata for row in visible)
    assert calls == [10_000]
    assert "owned-109" in {row["session_id"] for row in controller.rows(limit=10_000)}
