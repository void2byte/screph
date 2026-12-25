"""The page "Agents" of the settings: two switches, in what the agents differ and what a depth of reasoning means."""

import sys
from types import SimpleNamespace

import pytest

from ai_agent import settings_agents
from ai_agent.backends.contracts import CHATGPT_ACCOUNT, CODEX, CONNECTED_AGENT, OPENHANDS, SCREPH_LOOP
from ai_agent.external import activity
from ai_agent.external.access import ACCESS_KEY
from ai_agent.settings_agents import agent_facts, agent_place
from ai_agent.settings_tab import AIAgentSettingsTab
from llm.core.chatgpt import CHATGPT_PROFILE_ID, ChatGPTModel, ChatGPTState
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from runtime.agent_hosts.mcp_server import McpClient
from settings_modules.settings_manager import SettingsManager

EFFORT_KEY = "ai_agent.agent.codex_reasoning_effort"


@pytest.fixture
def account(monkeypatch):
    """The ChatGPT account of the program; no Codex process and no request."""
    service = SimpleNamespace(snapshot=ChatGPTState(), runtime_error="", executable=sys.executable)
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda settings: service)
    return service


@pytest.fixture
def keys(monkeypatch):
    """The key store of the machine is not touched."""
    stored = {}
    monkeypatch.setattr(LLMProfileService, "get_api_key", lambda self, profile_id: stored.get(profile_id, ""))
    return stored


@pytest.fixture
def live(monkeypatch):
    """An activity of its own: what other tests have connected is not on this page."""
    monkeypatch.setattr(activity, "_activity", activity.ExternalAgentActivity())
    return activity.external_agent_activity()


@pytest.fixture
def manager(tmp_path):
    return SettingsManager(str(tmp_path / "settings.json"))


@pytest.fixture
def page(qtbot, manager, account, keys, live):
    tab = AIAgentSettingsTab(manager)
    qtbot.addWidget(tab)
    tab.settings_changed.connect(manager.update_settings)
    return tab


def shown(page, qtbot):
    page.resize(900, 700)
    page.show()
    qtbot.waitExposed(page)
    return page


def efforts(page):
    combo = page.codex_reasoning_effort_combo
    return [combo.itemData(index) for index in range(combo.count())]


def test_each_agent_has_one_switch_and_neither_moves_the_other(page, manager):
    page.enabled_checkbox.click()
    assert manager.get_setting("ai_agent.enabled") is True and manager.get_setting(ACCESS_KEY) is True
    page.connected_agents.access_checkbox.click()
    assert manager.get_setting(ACCESS_KEY) is False and manager.get_setting("ai_agent.enabled") is True
    page.enabled_checkbox.click()
    page.load_config()
    assert not page.enabled_checkbox.isChecked() and not page.connected_agents.access_checkbox.isChecked()


def test_the_access_is_announced_and_shown_by_every_open_page(page, manager, live, qtbot):
    other = AIAgentSettingsTab(manager)
    qtbot.addWidget(other)
    announced = []
    live.access_changed.connect(lambda: announced.append(manager.get_setting(ACCESS_KEY)))
    page.connected_agents.access_checkbox.click()
    assert announced == [False] and not other.connected_agents.access_checkbox.isChecked()
    other.connected_agents.access_checkbox.click()
    assert announced == [False, True] and page.connected_agents.access_checkbox.isChecked()


def test_a_switch_which_could_not_be_saved_returns_and_says_so(page, manager, live, monkeypatch):
    announced = []
    live.access_changed.connect(lambda: announced.append(True))
    group = page.connected_agents
    with monkeypatch.context() as broken:
        broken.setattr(manager, "set_setting", lambda key, value: False)
        group.access_checkbox.click()
    assert group.access_checkbox.isChecked() and not group.error_label.isHidden() and not announced
    group.access_checkbox.click()
    assert manager.get_setting(ACCESS_KEY) is False and group.error_label.isHidden()


def test_the_page_names_who_is_on_the_line(page, live, monkeypatch):
    monkeypatch.setattr(activity, "CONNECTED_SECONDS", 3600)  # a loaded machine must not lose the agents
    group = page.connected_agents
    empty = group.online_status_label.text()
    sessions = [McpClient(name, code * 32) for name, code in (("claude-code", "a"), ("claude-code", "b"), ("codex", "c"))]
    for client in sessions:
        live.client_signal(client, "hello")
    page.connected_agents.refresh()
    assert "Claude Code (2)" in group.online_status_label.text() and "Codex" in group.online_status_label.text()
    for client in sessions:
        live.client_signal(client, "bye")
    page.connected_agents.refresh()
    assert group.online_status_label.text() == empty


def test_the_differences_come_from_the_descriptions(page):
    assert agent_place(SCREPH_LOOP) != agent_place(CONNECTED_AGENT)
    assert "ключ API или ваш аккаунт ChatGPT" in agent_facts(SCREPH_LOOP)
    assert "аккаунт" not in agent_facts(OPENHANDS) and "ключ API" not in agent_facts(CODEX)
    assert "сразу" in agent_facts(CODEX) and "между шагами" in agent_facts(OPENHANDS)
    assert "в приложении самого агента" in agent_facts(CONNECTED_AGENT)
    connected = page.connected_agents.facts_label.text()
    # The subagents are Screph's own agent, which a connected one can call only when it is switched on.
    assert agent_facts(CONNECTED_AGENT) in connected and "субагентам" not in connected
    differences = page.screph_agent.differences_button.popup.browser.toPlainText()
    for backend in (SCREPH_LOOP, OPENHANDS, CODEX):
        page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData(backend.id))
        shown_facts = page.screph_agent.facts_label.text()
        assert agent_facts(backend, (CHATGPT_ACCOUNT,) if backend is CODEX else ()) in shown_facts
        assert "субагентам" in shown_facts and f"{backend.title}\n{agent_facts(backend)}" in differences


@pytest.mark.parametrize("source,payer,other", [
    ("chatgpt", "аккаунт ChatGPT", "OpenCodex"), ("opencodex", "подключения OpenCodex", "аккаунт ChatGPT")])
def test_codex_names_only_the_payer_in_use(page, manager, source, payer, other):
    manager.set_setting("codex_agent.source", source)
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("codex"))
    facts = page.screph_agent.facts_label.text()
    assert payer in facts and other not in facts
    assert payer in agent_facts(CODEX) and other in agent_facts(CODEX)  # the window with the differences names both


def test_only_codex_offers_a_depth_and_low_is_the_first_choice(page, manager, qtbot):
    shown(page, qtbot)
    assert manager.get_setting(EFFORT_KEY) == "low"
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("custom"))
    assert not page.codex_reasoning_effort_combo.isVisible()
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("codex"))
    assert page.codex_reasoning_effort_combo.isVisible()
    assert efforts(page) == ["low", "medium", "high"] and page.codex_reasoning_effort_combo.currentData() == "low"
    page.codex_reasoning_effort_combo.setCurrentIndex(2)
    assert manager.get_setting(EFFORT_KEY) == "high"


def test_the_depths_are_those_of_the_model_and_a_saved_one_stays(page, manager, account):
    manager.set_setting(EFFORT_KEY, "high")
    page.load_config()
    account.snapshot = ChatGPTState("ready", "me@example.invalid", models=(
        ChatGPTModel("other", "Other", ("text",), False, ("none",)),
        ChatGPTModel("default", "Default", ("text",), True, ("minimal", "low", "xhigh", "beyond"), "low")))
    writes = []
    page.settings_changed.connect(writes.append)
    page.screph_agent.refresh()
    assert efforts(page) == ["minimal", "low", "xhigh", "beyond", "high"]
    assert page.codex_reasoning_effort_combo.currentData() == "high" and not writes
    assert page.codex_reasoning_effort_combo.itemText(3) == "beyond"  # a name this Screph does not know yet


def test_a_saved_depth_is_restored_before_codex_has_told_its_models(page, manager):
    from gui.agent_setting_bindings import register_page
    from settings_modules.control_bindings import prepare_bindings, sync_bindings

    window = SimpleNamespace()
    register_page(window, "agent_settings_tab", page)
    bindings = [window._agent_setting_bindings["agent_settings_tab"]]
    assert "xhigh" not in efforts(page)
    prepare_bindings(bindings, manager, {EFFORT_KEY: "xhigh"})
    manager.set_setting(EFFORT_KEY, "xhigh")
    sync_bindings(bindings, manager, {EFFORT_KEY: "xhigh"})
    assert page.codex_reasoning_effort_combo.currentData() == "xhigh"


def test_an_unusable_codex_profile_does_not_keep_the_page_from_opening(qtbot, manager, account, keys, live):
    LLMProfileService(manager).save_profile(
        LLMProfile(CHATGPT_PROFILE_ID, "ChatGPT", "chatgpt", "gpt", enabled=False))
    tab = AIAgentSettingsTab(manager)
    qtbot.addWidget(tab)
    assert efforts(tab) == ["low", "medium", "high"]


def test_a_connection_which_is_not_chosen_or_switched_off_is_no_failure(page, manager, caplog):
    page.screph_agent.refresh()
    assert "не выбрано" in page.screph_agent.access_label.text()
    profiles = LLMProfileService(manager)
    profiles.save_profile(LLMProfile("p", "Мой", "direct", "openai/gpt"))
    profiles.set_role_selection("agent", "p", "openai/gpt")
    profiles.save_profile(LLMProfile("p", "Мой", "direct", "openai/gpt", enabled=False))
    page.screph_agent.refresh()
    assert "отключено" in page.screph_agent.access_label.text()
    assert not [record for record in caplog.records if record.name == settings_agents.logger.name]


@pytest.mark.parametrize("backend,profile,key,expected", [
    ("openhands", LLMProfile("p", "Мой", "direct", "openai/gpt"), "", "не задан"),
    ("openhands", LLMProfile("p", "Мой", "direct", "openai/gpt"), "sk", "сохранён"),
    ("custom", LLMProfile("p", "Мой", "direct", "ollama/llama"), "", "не нужен"),
    ("custom", LLMProfile("p", "Мой", "proxy", "gpt"), "sk", "адрес сервера"),
    ("openhands", LLMProfile("p", "Мой", "chatgpt", "gpt"), "", "OpenHands работает только с ключом"),
    ("custom", LLMProfile("p", "Мой", "chatgpt", "gpt"), "", "ещё не проверялся"),
    ("codex", LLMProfile("p", "Мой", "direct", "openai/gpt"), "", "ещё не проверялся"),
])
def test_the_page_tells_whether_the_model_can_be_paid_for(page, manager, keys, backend, profile, key, expected):
    profiles = LLMProfileService(manager)
    profiles.save_profile(profile)
    profiles.set_role_selection("agent", profile.id, profile.model)
    if key:
        keys[profile.id] = key
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData(backend))
    page.screph_agent.refresh()
    assert expected in page.screph_agent.access_label.text()


def test_codex_which_is_not_installed_is_not_called_unchecked(page, account):
    account.executable = "C:/not-installed/codex.exe"
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("codex"))
    assert "не установлен" in page.screph_agent.access_label.text()


def test_the_account_of_codex_is_named_with_its_state(page, account):
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("codex"))
    account.snapshot = ChatGPTState("ready", "me@example.invalid")
    page.screph_agent.refresh()
    assert "me@example.invalid" in page.screph_agent.access_label.text()
    account.snapshot = ChatGPTState("signed_out")
    page.screph_agent.refresh()
    assert "не выполнен" in page.screph_agent.access_label.text()
    for code, expected in (("runtime_unavailable", "не установлен"), ("runtime_disabled", "отключён"),
                           ("runtime_incompatible", "не подходит")):
        account.runtime_error = code
        page.screph_agent.refresh()
        assert expected in page.screph_agent.access_label.text()


def test_a_key_store_which_fails_leaves_the_page_usable(page, monkeypatch):
    def broken(self, profile_id):
        raise RuntimeError("The key store is locked")
    monkeypatch.setattr(LLMProfileService, "resolve_profile", broken)
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("custom"))
    assert "Не удалось" in page.screph_agent.access_label.text()


def test_a_window_shows_only_the_commands_it_answers(qtbot, manager, account, keys, live):
    alone = AIAgentSettingsTab(manager)
    qtbot.addWidget(alone)
    shown(alone, qtbot)
    commands = ("external_connection_button", "voice_button")
    assert not any(getattr(alone, name).isVisible() for name in commands)
    assert not alone.screph_agent.models_button.isVisible()
    asked = []
    alone.external_connection_requested.connect(lambda: asked.append("connect"))
    alone.llm_settings_requested.connect(lambda: asked.append("models"))
    alone.voice_settings_requested.connect(lambda: asked.append("voice"))
    alone.hide()
    shown(alone, qtbot)
    for button in (alone.external_connection_button, alone.screph_agent.models_button, alone.voice_button):
        assert button.isVisible()
        button.click()
    assert asked == ["connect", "models", "voice"]


def test_a_draft_closes_nothing_until_it_is_applied(qtbot, manager, account, keys, live):
    from settings_modules.selector_settings_dialog import SelectorSettingsDialog

    dialog = SelectorSettingsDialog(manager)
    qtbot.addWidget(dialog)
    announced = []
    live.access_changed.connect(lambda: announced.append(manager.get_setting(ACCESS_KEY)))
    dialog.agent_tab.connected_agents.access_checkbox.click()
    assert announced == [True] and not dialog.agent_tab.connected_agents.access_checkbox.isChecked()
    assert dialog.apply_settings() and announced == [True, False]


def test_a_new_language_keeps_what_the_person_has_chosen(page, manager):
    page.default_backend_combo.setCurrentIndex(page.default_backend_combo.findData("codex"))
    page.codex_reasoning_effort_combo.setCurrentIndex(1)
    writes = []
    page.settings_changed.connect(writes.append)
    page.retranslate_ui()
    assert page.default_backend_combo.currentData() == "codex" and not writes
    assert page.codex_reasoning_effort_combo.currentData() == "medium"
