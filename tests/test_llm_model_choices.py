"""Model controls must expose the route that execution will actually use."""

from ui_common.combobox import combo_item_enabled
from copy import deepcopy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent
from shiboken6 import isValid

from llm.core.access import LLMAccessStatus
from llm.core.chatgpt import ChatGPTState
from llm.core.connections import LLMAvailableModel, LLMConnectionService
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from llm.ui.role_model_selector import RoleLlmModelSelector
from test_llm_settings_profiles import _FakeSettingsManager, _build_tab


@pytest.fixture(autouse=True)
def isolated_connections(monkeypatch):
    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda *_: "")
    monkeypatch.setattr(
        "llm.core.connections.get_chatgpt_service",
        lambda *_: SimpleNamespace(snapshot=ChatGPTState()),
    )


def _profile(manager, profile_id="custom", *, model="default-model", enabled=True):
    service = LLMProfileService(manager)
    service.save_profile(LLMProfile(profile_id, profile_id, "direct", model,
                                   api_base="http://127.0.0.1:11434", enabled=enabled))
    return service


def _row(role, profile_id, model_id):
    return LLMAvailableModel(role, "fixture", profile_id, profile_id, model_id,
                             model_id, "fixture", True, True)


def test_codegen_open_codex_selection_uses_native_saved_model(monkeypatch):
    from ide_interaction.codegen.gui.ui_settings_tab import (
        current_codegen_role_selection,
        list_codegen_available_models,
    )

    manager = _FakeSettingsManager()
    manager.set_setting("codex_agent.source", "opencodex")
    manager.set_setting("codex_cli.model", "provider/native-model")
    manager.set_setting("codegen.agent_backend", "auto")
    manager.set_setting("llm.profiles", {})
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.ui_settings_tab.cached_models",
        lambda _base_url: (
            SimpleNamespace(id="provider/native-model", label="Native model"),
        ),
    )

    assert current_codegen_role_selection(manager) == (
        "opencodex", "provider/native-model"
    )
    rows = list_codegen_available_models(manager)
    assert any(
        row.profile_id == "opencodex"
        and row.model_id == "provider/native-model"
        and row.source == "opencodex"
        for row in rows
    )


def test_codegen_open_codex_model_save_never_falls_back_to_chatgpt(qtbot):
    from PySide6.QtWidgets import QComboBox, QWidget
    from ide_interaction.codegen.gui.ui_settings_tab import _save_codegen_model_selection

    manager = _FakeSettingsManager()
    manager.set_setting("codex_agent.source", "chatgpt")
    host = QWidget()
    host.settings_manager = manager
    host.codegen_model_combo = QComboBox(host)
    host.codegen_model_combo.addItem(
        "Native model",
        {"profile_id": "opencodex", "model_id": "provider/native-model", "source": "opencodex"},
    )
    host.codegen_model_combo.setCurrentIndex(0)
    qtbot.addWidget(host)

    _save_codegen_model_selection(host)

    assert manager.get_setting("codex_agent.source") == "opencodex"
    assert manager.get_setting("codex_cli.model") == "provider/native-model"
    assert manager.get_setting("llm.roles.codegen.profile_id", "") == ""


def test_custom_profiles_expose_verified_models_without_discovery(monkeypatch):
    manager = _FakeSettingsManager()
    profiles = _profile(manager)
    _profile(manager, "openai_direct", enabled=False)
    profiles._read_secret = lambda *_: "fixture-key"
    monkeypatch.setattr(
        "llm.core.catalog.LLMModelCatalogService.list_models",
        lambda *_: pytest.fail("Unexpected discovery"),
    )
    service = LLMConnectionService(profiles)
    service.record_access_status(profiles.get_profile("custom"), LLMAccessStatus(
        configured=True, authenticated=True, profile_id="custom", model="default-model",
        allowed_models=("default-model", "other-model"),
    ))
    before = deepcopy(manager.data)

    rows = service.list_available_models(role="model_training")

    custom = [row for row in rows if row.profile_id == "custom"]
    assert {row.model_id for row in custom} == {"default-model", "other-model"}
    assert all(row.authenticated for row in custom)
    assert not any(row.profile_id == "openai_direct" for row in rows)
    assert manager.data == before


def test_explicit_profile_does_not_inherit_another_connections_role_model():
    manager = _FakeSettingsManager()
    profiles = _profile(manager, "first", model="first-default")
    _profile(manager, "second", model="second-default")
    profiles.set_role_selection("agent", "first", "first-role-model")

    assert profiles.resolve_profile_and_model(feature="agent")[1] == "first-role-model"
    assert profiles.resolve_profile_and_model(
        profile_id="second", feature="agent",
    )[1] == "second-default"
    assert profiles.resolve_profile_and_model(
        profile_id="second", feature="agent", model_id="second-explicit",
    )[1] == "second-explicit"


def test_custom_model_catalog_requires_connection_credentials():
    manager = _FakeSettingsManager()
    profiles = LLMProfileService(manager)
    profiles.save_profile(LLMProfile("cloud", "Cloud", "direct", "openai/vision"))
    profiles.save_profile(LLMProfile("proxy", "Proxy", "proxy", "vision", api_base="https://proxy.invalid"))
    service = LLMConnectionService(profiles)

    assert service.list_available_models(role="agent") == []

    profiles._read_secret = lambda *_: "fixture-key"
    assert {row.profile_id for row in service.list_available_models(role="agent")} >= {"cloud", "proxy"}


def test_training_model_can_be_selected_from_custom_profile_without_changing_other_roles(monkeypatch, qtbot):
    manager = _FakeSettingsManager()
    profiles = _profile(manager)
    profiles.set_role_selection("agent", "custom", "agent-model")
    tab, _ = _build_tab(monkeypatch, manager=manager)
    qtbot.addWidget(tab)
    before = profiles.get_role_selection("agent")
    combo = tab.model_training_task_model_combo
    index = tab._find_task_model_index(combo, "custom", "default-model")
    assert index > 0

    combo.setCurrentIndex(index)
    tab.refresh_from_external_config()
    tab.retranslate_ui()

    assert profiles.resolve_profile_and_model(feature="model_training")[1] == "default-model"
    assert profiles.get_role_selection("agent") == before
    assert combo.currentData()["profile_id"] == "custom"
    assert combo.currentData()["profile_id"] == "custom"
    assert combo.accessibleName() and combo.objectName() == "llmTaskModel_model_training"


@pytest.mark.parametrize("profile_id,exists,enabled", [
    ("custom", True, True), ("chatgpt_account", True, True),
    ("missing", False, True), ("disabled", True, False),
])
def test_settings_refresh_preserves_exact_missing_selection(monkeypatch, qtbot, profile_id, exists, enabled):
    manager = _FakeSettingsManager()
    profiles = LLMProfileService(manager)
    if exists:
        kind = "chatgpt" if profile_id == "chatgpt_account" else "direct"
        profiles.save_profile(LLMProfile(profile_id, "Fixture", kind, "default-model", enabled=enabled))
    # A persisted unavailable route must remain visible, including a removed profile.
    manager.set_setting("llm.roles.agent.profile_id", profile_id)
    manager.set_setting("llm.roles.agent.model_id", "selected-model")
    tab, _ = _build_tab(monkeypatch, manager=manager)
    qtbot.addWidget(tab)
    monkeypatch.setattr(tab.connection_service, "models_by_role",
                        lambda roles: {role: [_row(role, profile_id, "default-model")] for role in roles})
    before = deepcopy(manager.data)
    task_combo = tab.agent_task_model_combo
    old_task_item = task_combo.model().item(task_combo.currentIndex())
    task_model = task_combo.model()

    tab.refresh_from_external_config()
    assert not isValid(old_task_item)
    assert task_combo.model() is task_model
    tab.retranslate_ui()
    tab.save_settings()

    combo = tab.agent_task_model_combo
    assert combo.currentData()["profile_id"] == profile_id
    assert combo.currentData()["model_id"] == "selected-model"
    assert "selected-model" in combo.currentText()
    assert not combo_item_enabled(combo, combo.currentIndex())
    assert manager.data == before


def test_profile_default_is_displayed_instead_of_first_catalog_model(monkeypatch, qtbot):
    manager = _FakeSettingsManager()
    profiles = _profile(manager)
    profiles.set_role_selection("agent", "custom", "")
    tab, _ = _build_tab(monkeypatch, manager=manager)
    qtbot.addWidget(tab)
    monkeypatch.setattr(tab.connection_service, "models_by_role", lambda roles: {role: [
        _row(role, "custom", "alphabetically-first"), _row(role, "custom", "default-model"),
    ] for role in roles})
    before = deepcopy(manager.data)

    tab._refresh_task_model_combos()

    assert tab.agent_task_model_combo.currentData()["model_id"] == ""
    assert "default-model" in tab.agent_task_model_combo.currentText()
    assert profiles.resolve_profile_and_model(feature="agent")[1] == "default-model"
    assert manager.data == before


@pytest.mark.parametrize("profile_id", ["chatgpt_account", "missing", "disabled"])
def test_shared_selector_keeps_unavailable_route_visible_and_can_clear_it(monkeypatch, qtbot, profile_id):
    manager = _FakeSettingsManager()
    if profile_id == "disabled":
        _profile(manager, profile_id, enabled=False)
    manager.set_setting("llm.roles.agent.profile_id", profile_id)
    manager.set_setting("llm.roles.agent.model_id", "selected-model")
    monkeypatch.setattr(LLMConnectionService, "list_available_models", lambda *_, **__: [])
    before = deepcopy(manager.data)
    selector = RoleLlmModelSelector(role="agent", settings_manager=manager, disable_when_empty=True)
    qtbot.addWidget(selector)

    old_item = selector.combo.model().item(selector.combo.currentIndex())
    combo_model = selector.combo.model()
    selector.refresh()
    assert not isValid(old_item)
    assert selector.combo.model() is combo_model
    old_item = selector.combo.model().item(selector.combo.currentIndex())
    selector.set_settings_manager(None)
    assert not isValid(old_item)
    assert not selector.combo.isEnabled()
    selector.set_settings_manager(manager)
    selector.changeEvent(QEvent(QEvent.Type.LanguageChange))

    assert selector.selected_profile_id() == profile_id
    assert selector.selected_model_id() == "selected-model"
    assert not combo_item_enabled(selector.combo, selector.combo.currentIndex())
    assert manager.data == before
    selector.combo.setCurrentIndex(0)
    assert LLMProfileService(manager).get_role_selection("agent").profile_id == ""


@pytest.mark.parametrize("exists", [True, False])
def test_codegen_picker_displays_profile_default_or_missing_profile_without_writes(qtbot, exists):
    from PySide6.QtWidgets import QComboBox
    from ide_interaction.codegen.gui.ui_settings_tab import (
        _populate_codegen_model_combo, current_codegen_role_selection,
    )

    manager = _FakeSettingsManager()
    if exists:
        _profile(manager)
    manager.set_setting("llm.roles.codegen.profile_id", "custom")
    manager.set_setting("llm.roles.codegen.model_id", "")
    before = deepcopy(manager.data)
    combo = QComboBox()
    qtbot.addWidget(combo)
    profile_id, model_id = current_codegen_role_selection(manager)

    _populate_codegen_model_combo(combo, rows=[_row("codegen", "custom", "default-model")],
                                  profile_id=profile_id, model_id=model_id, settings_manager=manager)

    assert combo.currentData() == {"profile_id": "custom", "model_id": "default-model" if exists else ""}
    assert combo_item_enabled(combo, combo.currentIndex()) is exists
    old_item = combo.model().item(combo.currentIndex())
    combo_model = combo.model()
    _populate_codegen_model_combo(combo, rows=[_row("codegen", "custom", "default-model")],
                                  profile_id=profile_id, model_id=model_id, settings_manager=manager)
    assert not isValid(old_item)
    assert combo.model() is combo_model
    assert combo.currentData() == {"profile_id": "custom", "model_id": "default-model" if exists else ""}
    assert combo_item_enabled(combo, combo.currentIndex()) is exists
    assert manager.data == before


def test_configured_proxy_and_manual_alias_remain_available_for_cv():
    profiles = LLMProfileService(_FakeSettingsManager(), read_secret=lambda key, *_: (
        "fixture" if key == "LLM_PROFILE_LITELLM_PROXY_API_KEY" else ""
    ))
    connections = LLMConnectionService(profiles)
    proxy = LLMProfile("litellm_proxy", "Team", "proxy", "my-alias", api_base="http://localhost:4000")
    profiles.save_profile(proxy)
    connections.record_access_status(proxy, LLMAccessStatus(
        configured=True, authenticated=True, profile_id=proxy.id, model=proxy.model,
        allowed_models=("openai/gpt-5-mini", "openai/gpt-5-mini"),
    ))
    assert not any(row.id == "litellm_proxy" for row in connections.list_definitions())
    rows = connections.list_available_models(role="cv")
    assert sorted((row.model_id, row.source) for row in rows) == [
        ("my-alias", "configured"), ("openai/gpt-5-mini", "verified"),
    ]
    profiles.save_profile(LLMProfile(proxy.id, "Team", "proxy", "my-alias", api_base="http://localhost:4001"))
    assert [row.model_id for row in connections.list_available_models(role="cv")] == ["my-alias"]


def test_ensuring_a_disabled_managed_connection_does_not_recreate_it():
    from llm.core.errors import LLMNotConfiguredError

    manager = _FakeSettingsManager()
    service = _profile(manager, "openai_direct", enabled=False)
    before = deepcopy(manager.data)
    with pytest.raises(LLMNotConfiguredError, match="disabled"):
        LLMConnectionService(service).ensure_profile_for_id("openai_direct")
    assert manager.data == before


def test_profile_choice_follows_edits_and_pinned_model_does_not(monkeypatch, qtbot):
    manager = _FakeSettingsManager()
    profiles = _profile(manager, model="ollama/one")
    tab, _ = _build_tab(monkeypatch, manager=manager)
    qtbot.addWidget(tab)
    for role, model in (("cv", ""), ("agent", "ollama/one")):
        combo = tab._task_model_combos[role]
        index = tab._find_task_model_index(combo, "custom", model)
        assert index > 0
        combo.setCurrentIndex(index)
    _profile(manager, model="ollama/two")
    tab.refresh_from_external_config()
    tab.save_settings()
    assert profiles.get_role_model_choice("agent") == ("custom", "ollama/one")
    assert profiles.get_role_selection("cv").model_id == ""
    assert profiles.get_role_model_choice("cv") == ("custom", "ollama/two")
    assert "ollama/two" in tab.cv_task_model_combo.currentText()


@pytest.mark.parametrize("saved_profile", ["missing", ""])
def test_cv_panel_never_substitutes_another_route_with_the_same_model(monkeypatch, qtbot, saved_profile):
    from PySide6.QtWidgets import QComboBox
    from screen_selector.cv.auto_tune import ui

    manager = _FakeSettingsManager()
    if saved_profile:
        manager.set_setting("llm.roles.cv.profile_id", saved_profile)
        manager.set_setting("llm.roles.cv.model_id", "shared")
    combo = QComboBox()
    qtbot.addWidget(combo)
    panel = SimpleNamespace(auto_tune_settings_manager=manager, auto_tune_model_combo=combo)
    monkeypatch.setattr(ui, "_list_panel_cv_models", lambda _: [_row("cv", "other", "shared")])
    before = deepcopy(manager.data)
    ui._sync_panel_auto_tune_model_combo(panel)
    index = combo.currentIndex()
    assert combo.itemData(index, ui._PANEL_MODEL_PROFILE_ROLE) == saved_profile
    assert combo.currentData() == ("shared" if saved_profile else "")
    assert not combo_item_enabled(combo, index)
    assert combo.isEnabled() and combo_item_enabled(combo, 0)
    assert manager.data == before
