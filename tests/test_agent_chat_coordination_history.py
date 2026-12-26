"""Qt navigation focuses one existing owner without borrowing its task authority."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QCoreApplication, QTranslator, Qt

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
from ai_agent.chat.workspace_store import AgentWorkspaceStore
from ai_agent.conversations.coordination import conversation_coordinator
from ai_agent.history import AgentHistoryStore
from ai_agent.ui.workspace import AgentWorkspaceWindow
from llm.core.connections import LLMConnectionService
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager
from ui_common.agent_chat.history_panel import ChatHistoryPanel


@pytest.fixture
def owners(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *a, **kw: [])
    settings = _FakeSettingsManager({"ai_agent.agent.default_backend": "custom"})
    windows = []
    coordinator = conversation_coordinator()

    def idle_before_close(window):
        window.is_chat_busy = lambda: False
        window._task_state.cancel()

    def create(store, context):
        runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
            history_path=tmp_path / (store.session_id + ".jsonl"), mirror_project_history=False))
        window = AgentWorkspaceWindow(runtime=runtime, context=context, store=store,
            state_store=AgentWorkspaceStateStore(path=store.paths.session_dir / "ui.json"))
        qtbot.addWidget(window, before_close_func=idle_before_close)
        coordinator.register(window)
        windows.append(window)
        return window

    parent_store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    context = AgentContextSnapshot("workspace", competence="canvas", project_path=str(tmp_path / "project"),
                                   session_id=parent_store.session_id)
    parent = create(parent_store, context)
    parent.store.append_message(role="user", content="Основная задача")
    child_store = AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False)
    child_store.ensure_session(parent._session_metadata())
    child = create(child_store, replace(context, session_id=child_store.session_id))
    child.store.append_message(role="user", content="Проверь локальный результат")
    parent.show()
    child.hide()
    parent.conversations.refresh()
    yield parent, child, coordinator
    for window in reversed(windows):
        idle_before_close(window)
        coordinator.unregister(window)
        window.close()


def _click(panel, identity, qtbot):
    item = next(panel.entries.item(i) for i in range(panel.entries.count())
                if panel.entries.item(i).data(Qt.ItemDataRole.UserRole) == identity)
    panel.entries.scrollToItem(item)
    qtbot.mouseClick(panel.entries.viewport(), Qt.MouseButton.LeftButton,
                     pos=panel.entries.visualItemRect(item).center())


@pytest.mark.parametrize("busy", [True, False])
def test_history_focuses_existing_chat_without_switching_or_cancelling_busy_owner(owners, qtbot, monkeypatch, busy):
    parent, child, coordinator = owners
    monkeypatch.setattr(parent, "is_chat_busy", lambda: busy)
    cancelled = Mock(wraps=parent._chat_execution.cancel)
    monkeypatch.setattr(parent._chat_execution, "cancel", cancelled)
    raised = Mock(wraps=child.raise_)
    monkeypatch.setattr(child, "raise_", raised)
    original_store, original_task = parent.store, parent._task_state
    parent.views.task_edit.setPlainText("Незавершённый черновик родителя")
    parent.conversations.refresh()
    parent.views.set_chat_input_enabled(not busy, can_stop=busy)
    panel = parent.views.history_panel
    assert panel.entries.isEnabled()
    assert panel.new_button.isEnabled() is not busy
    _click(panel, child.store.session_id, qtbot)
    qtbot.waitUntil(child.isVisible, timeout=3000)
    raised.assert_called_once()
    cancelled.assert_not_called()
    assert parent.store is original_store and parent._task_state is original_task
    assert parent.views.task_edit.toPlainText() == "Незавершённый черновик родителя"
    assert coordinator.focus(child.store.session_id, requester=parent)


def test_busy_parent_cannot_switch_to_inactive_history_or_create_dialog(owners, monkeypatch):
    parent, _, _ = owners
    inactive = AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False)
    inactive.ensure_session(parent._session_metadata())
    monkeypatch.setattr(parent, "is_chat_busy", lambda: True)
    original = parent.store
    parent.conversations.open(inactive.session_id)
    assert "Дождитесь" in parent.views.status_label.text()
    parent.conversations.new()
    assert parent.store is original


def test_denied_focus_does_not_fall_back_to_second_writer_from_stale_history_metadata(owners, monkeypatch):
    parent, target, coordinator = owners
    original = parent.store
    # Persisted history still matches the requester; the existing writer has
    # since changed live scope. A denied focus cannot authorize taking its store.
    target.context = replace(target.context, project_path=target.context.project_path + "-other")
    cancelled = Mock(wraps=parent._chat_execution.cancel)
    monkeypatch.setattr(parent._chat_execution, "cancel", cancelled)
    assert not coordinator.focus(target.store.session_id, requester=parent)
    parent.conversations.open(target.store.session_id)
    assert parent.store is original and not target.isVisible()
    assert "другим окном" in parent.views.status_label.text()
    cancelled.assert_not_called()


def test_managed_target_keeps_store_until_operation_releases_owner_then_remaps(owners, monkeypatch):
    parent, child, coordinator = owners
    inactive = AgentWorkspaceStore(sessions_root=child.store.sessions_root, mirror_project_history=False)
    inactive.ensure_session(child._session_metadata())
    original = child.store
    child._coordination_managed = True
    child.conversations.refresh()
    assert not child.views.history_panel.new_button.isEnabled()
    child.conversations.new()
    child.conversations.open(inactive.session_id)
    child.conversations._switch(inactive)
    assert child.store is original
    from ai_agent.conversations.store import ConversationStore
    binding = ConversationStore(child.store).read()
    child.conversations.select_backend("codex")
    child.conversations.select_model("unavailable-model")
    child.conversations.select_codex_source("opencodex")
    child.conversations.select_connection_model("unavailable-profile", "unavailable-model")
    assert ConversationStore(child.store).read() == binding
    del child._coordination_managed  # controlled service release after terminal + drain
    calls = []
    cancel = coordinator.cancel_descendants
    execution_cancel = child._chat_execution.cancel
    def descendants(window, **kwargs):
        calls.append("descendants")
        return cancel(window, **kwargs)
    def execution():
        calls.append("execution")
        return execution_cancel()
    monkeypatch.setattr(coordinator, "cancel_descendants", descendants)
    monkeypatch.setattr(child._chat_execution, "cancel", execution)
    child.conversations.open(inactive.session_id)
    assert child.store.session_id == inactive.session_id
    assert calls.index("descendants") < calls.index("execution")
    assert coordinator.focus(inactive.session_id, requester=parent)
    assert not coordinator.focus(original.session_id, requester=parent)
    assert AgentWorkspaceStore(sessions_root=original.sessions_root, session_id=original.session_id,
                               mirror_project_history=False).load_messages()[0]["content"] == "Проверь локальный результат"


def test_subagent_sessions_are_excluded_from_global_history_even_when_selected(owners):
    parent, target, _ = owners
    child = AgentWorkspaceStore(sessions_root=parent.store.sessions_root, mirror_project_history=False)
    child.ensure_session({**parent._session_metadata(), "parent_session_id": parent.store.session_id,
                          "root_session_id": parent.store.session_id, "label": "Subagent fixture"})
    child.append_message(role="user", content="Private child work")
    parent.conversations.refresh()
    assert child.session_id not in {row["id"] for row in parent.views.history_panel._rows}
    assert target.store.session_id in {row["id"] for row in parent.views.history_panel._rows}
    # Use the already-persisted child as the selected store, without mutating a
    # registered writer or rewriting create-once session metadata.
    from ai_agent.conversations.controller import ConversationController
    controller = ConversationController.__new__(ConversationController)
    controller.workspace = SimpleNamespace(store=child, _session_metadata=parent._session_metadata)
    assert child.session_id not in {row["id"] for row in controller.history_rows()}


def test_projectless_user_new_and_history_navigation_keep_existing_contract(owners, qtbot, tmp_path):
    parent, _, coordinator = owners
    runtime = AIAgentRuntime(settings_manager=parent.runtime.settings_manager,
        history_store=AgentHistoryStore(history_path=tmp_path / "unsaved-audit.jsonl", mirror_project_history=False))
    window = AgentWorkspaceWindow(runtime=runtime,
        context=AgentContextSnapshot("workspace", competence="canvas"),
        store=AgentWorkspaceStore(sessions_root=tmp_path / "unsaved", mirror_project_history=False),
        state_store=AgentWorkspaceStateStore(path=tmp_path / "unsaved-ui.json"))
    qtbot.addWidget(window)
    coordinator.register(window)
    try:
        original = window.store.session_id
        window.views.task_edit.setPlainText("Unsent projectless task")
        window.conversations.new("custom")
        assert window.store.session_id != original
        window.conversations.open(original)
        assert window.store.session_id == original
        assert window.views.task_edit.toPlainText() == "Unsent projectless task"
    finally:
        coordinator.unregister(window)
        window.close()


def test_shared_history_default_busy_contract_still_blocks_other_callers(qtbot):
    panel = ChatHistoryPanel()
    qtbot.addWidget(panel)
    panel.render([{"id": "first", "title": "First"}, {"id": "second", "title": "Second"}], "first")
    panel.show()
    panel.set_busy(True)
    assert not panel.entries.isEnabled() and not panel.new_button.isEnabled()
    with qtbot.assertNotEmitted(panel.conversation_selected):
        _click(panel, "second", qtbot)
    panel.set_busy(True, allow_navigation=True)
    panel.retranslate_ui()
    assert panel.entries.isEnabled() and not panel.new_button.isEnabled()
    with qtbot.waitSignal(panel.conversation_selected) as selected:
        _click(panel, "second", qtbot)
    assert selected.args == ["second"]


def test_busy_navigation_option_survives_language_change_without_translating_authored_titles(qtbot):
    panel = ChatHistoryPanel()
    qtbot.addWidget(panel)
    panel.show()
    panel.render([{"id": "first", "title": ""}, {"id": "second", "title": "Моя задача"}], "first")
    panel.set_busy(True, allow_navigation=True)
    class Translator(QTranslator):
        def isEmpty(self):
            return False
        def translate(self, context, source, disambiguation=None, n=-1):
            if context == "ChatHistoryPanel":
                return {"Новый диалог": "New conversation", "Поиск диалогов": "Search conversations"}.get(source, "")
            return ""
    translator = Translator()
    try:
        QCoreApplication.installTranslator(translator)
        qtbot.waitUntil(lambda: panel.entries.item(0).text() == "New conversation")
        assert panel.entries.item(1).text() == "Моя задача"
        assert panel.search.accessibleName() == "Search conversations"
        assert panel.entries.isEnabled() and not panel.new_button.isEnabled()
    finally:
        QCoreApplication.removeTranslator(translator)
