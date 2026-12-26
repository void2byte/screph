"""Codex retains the primary account flow; proxy setup is explicit and optional."""

from types import SimpleNamespace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget

from test_codex_windows import Settings


class AccountCard(QWidget):
    connection_changed = Signal()
    account_state = SimpleNamespace(models=())
    def __init__(self, settings, parent=None, **kwargs):
        super().__init__(parent)
    def retranslate_ui(self):
        pass


def test_chatgpt_is_primary_and_proxy_controls_do_not_install_on_selection(qtbot, monkeypatch):
    import llm.ui.codex_connection as ui
    from runtime.dependencies import codex_widget, opencodex

    settings, installs = Settings(), []
    monkeypatch.setattr(ui, "ChatGPTConnectionCard", AccountCard)
    monkeypatch.setattr(codex_widget, "discover_installation",
                        lambda *_args, **_kw: codex_widget.CodexDiscovery())
    monkeypatch.setattr(opencodex, "install", lambda **_: installs.append(True))
    card = ui.CodexConnectionCard(settings)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: not card.runtime_card.controller.jobs.is_running)
    assert card.account.isVisible() and card.opencodex.isHidden()
    assert card.source.currentData() == "chatgpt"
    qtbot.mouseClick(card.spoiler, Qt.MouseButton.LeftButton)
    assert card.opencodex.isVisible() and not installs
    card.source.setFocus()
    qtbot.keyClick(card.source, Qt.Key.Key_Down)
    assert card.source.currentData() == "opencodex"
    assert settings.get_setting("codex_agent.source") == "opencodex"
    assert card.account.isHidden() and card.opencodex.isVisible() and not installs
    assert card.runtime_card.isVisible()
    with qtbot.waitSignal(card.opencodex.jobs.idle, timeout=5000):
        qtbot.mouseClick(card.opencodex.install_button, Qt.MouseButton.LeftButton)
    assert installs == [True]


def test_source_change_keeps_existing_chat_and_creates_a_new_binding(tmp_path, monkeypatch, qt_application, qtbot):
    from ai_agent.chat.workspace_store import AgentWorkspaceStore
    from ai_agent.chat.workspace_state import AgentWorkspaceStateStore
    from ai_agent.conversations.store import ConversationStore
    from ai_agent.ui.workspace import AgentWorkspaceWindow
    from llm.core.connections import LLMConnectionService
    from test_ai_agent_workspace_actions_ui import _FakeWorkspaceActionRuntime

    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *_, **__: [])
    runtime = _FakeWorkspaceActionRuntime()
    store = AgentWorkspaceStore(sessions_root=tmp_path / "sessions", mirror_project_history=False)
    ConversationStore(store).select("codex", "gpt-fixture", profile_id="chatgpt")
    window = AgentWorkspaceWindow(runtime=runtime, store=store,
        state_store=AgentWorkspaceStateStore(path=tmp_path / "ui.json"))
    try:
        window.show()
        store.append_message(role="user", content="Existing account conversation")
        window.conversations.select_codex_source("opencodex")
        assert window.store.session_id != store.session_id
        assert ConversationStore(store).read()["profile_id"] == "chatgpt"
        assert ConversationStore(window.store).read()["profile_id"] == "opencodex"
        controls = window.views.conversation_controls
        assert not controls.provider.isVisible()
        menu = window.views.composer_menu
        menu.popup(window.views.composer_menu_button.mapToGlobal(window.views.composer_menu_button.rect().topLeft()))
        menu.setActiveAction(controls.options_menu.menuAction())
        qtbot.keyClick(menu, Qt.Key.Key_Right)
        qtbot.waitUntil(controls.provider.isVisible)
        assert controls.connection_button.isVisible()
        controls.options_menu.close()
        menu.close()
    finally:
        window.close()


def test_model_refresh_preserves_explicit_model_and_provider_filter(qtbot, monkeypatch):
    from ai_agent.model_access import ModelAccess
    from ai_agent.ui.conversation_controls import ConversationControls
    import runtime.agent_hosts.opencodex.client as client

    monkeypatch.setattr(client, "cached_models", lambda _: client.parse_models({"data": [
        {"id": "kimi/k2"}, {"id": "qwen/qwen3"}]}))
    parent = QWidget()
    qtbot.addWidget(parent)
    controls = ConversationControls(Settings(), parent)
    assert controls.backend.objectName() == "agentBackend"
    assert controls.model.objectName() == "agentCodexModel"
    assert controls.provider.objectName() == "agentCodexProvider"
    assert controls.backend.accessibleName() == "Исполнитель агента"
    assert "Смена исполнителя агента" in controls.backend.toolTip()
    controls.render({"backend_id": "codex", "model_id": "kimi/k2", "profile_id": "opencodex"},
                    ModelAccess("ready", ""))
    controls.provider.setCurrentIndex(controls.provider.findData("qwen"))
    controls.provider.activated.emit(controls.provider.currentIndex())
    assert controls.model.currentData() == "kimi/k2"
    assert controls.model.findData("qwen/qwen3") >= 0


def test_accounts_setup_does_not_require_a_working_model_catalog(qtbot, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from llm.ui.opencodex_connection import OpenCodexConnectionPanel
    from runtime.agent_hosts.opencodex.client import OpenCodexConnection

    settings, opened = Settings(), []
    settings.set_setting("codex_agent.opencodex.mode", "external")
    settings.set_setting("codex_agent.opencodex.base_url", "https://proxy.example/v1")
    monkeypatch.setattr(OpenCodexConnection, "check_health", lambda *_, **__: None)
    monkeypatch.setattr(OpenCodexConnection, "discover", lambda *_, **__: (_ for _ in ()).throw(AssertionError("Catalog is not configured yet")))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    panel = OpenCodexConnectionPanel(settings)
    qtbot.addWidget(panel)
    panel.show()
    with qtbot.waitSignal(panel.jobs.idle, timeout=5000):
        qtbot.mouseClick(panel.accounts_button, Qt.MouseButton.LeftButton)
    assert opened == ["https://proxy.example/"]
