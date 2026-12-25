from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

import gui.llm_settings_tab as settings_ui
from llm.core.chatgpt import ChatGPTState
from llm.core.connections import LLMAvailableModel, LLMConnectionService
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from settings_core.stores import set_nested
from test_llm_settings_profiles import _FakeSettingsManager, _build_tab


class _ConnectionCard(QWidget):
    connection_changed = Signal()
    account_state = ChatGPTState()

    def __init__(self, _settings, parent=None):
        super().__init__(parent)

    def retranslate_ui(self):
        pass


class _BatchSettings(_FakeSettingsManager):
    def apply_settings_patch(self, patch, expected_values):
        if any(
            self.get_setting(key, "") != value
            for key, value in expected_values.items()
        ):
            return False
        updated = deepcopy(self.data)
        for key, value in patch.items():
            set_nested(updated, key, value)
        self.data = updated
        return True


def _row(role, model="common", profile="alpha"):
    return LLMAvailableModel(
        role=role, connection_id="fixture", provider_label=profile,
        profile_id=profile, model_id=model, display_label=f"{model} · {profile}",
        source="fixture", authenticated=True, configured=True,
    )


@pytest.fixture
def build_common_tab(monkeypatch, qtbot):
    monkeypatch.setattr(settings_ui, "CodexConnectionCard", _ConnectionCard)
    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda *_: "")
    monkeypatch.setattr(
        "llm.core.connections.get_chatgpt_service",
        lambda *_: SimpleNamespace(snapshot=ChatGPTState()),
    )
    monkeypatch.setattr(
        LLMConnectionService, "list_available_models",
        lambda _, *, role, **_kwargs: [
            _row(role),
            *([_row(role, "text-only", "beta")] if role != "cv" else []),
        ],
    )

    def build(manager=None, *, codegen_enabled=True):
        manager = manager or _BatchSettings()
        service = LLMProfileService(manager)
        if not service.list_profiles():
            for profile in ("alpha", "beta"):
                service.save_profile(LLMProfile(
                    profile, profile, "direct", "common",
                    api_base="http://127.0.0.1:11434",
                ))
        tab, _ = _build_tab(
            monkeypatch, manager=manager, codegen_enabled=codegen_enabled,
        )
        qtbot.addWidget(tab)
        return tab, manager
    return build


def test_common_model_applies_all_displayed_roles_only_on_explicit_action(build_common_tab):
    manager = _BatchSettings({
        "codex_agent": {"use_desktop_ui": True, "source": "opencodex"},
        "codegen": {"agent_backend": "openhands"},
        "active_chat": {"model": "pinned-model"},
    })
    tab, manager = build_common_tab(manager)
    before = deepcopy(manager.data)
    index = tab._find_task_model_index(tab.common_model_combo, "alpha", "common")
    assert index > 0
    assert tab._find_task_model_index(tab.common_model_combo, "beta", "text-only") == -1
    tab.common_model_combo.setCurrentIndex(index)
    assert manager.data == before
    emitted = []
    tab.settings_changed.connect(lambda: emitted.append(True))

    tab.apply_common_model_btn.click()

    for role in tab._task_model_combos:
        selection = tab.profile_service.get_role_selection(role)
        assert (selection.profile_id, selection.model_id) == ("alpha", "common")
    assert "codegen" in tab._task_model_combos
    assert manager.data["codex_agent"] == before["codex_agent"]
    assert manager.data["codegen"] == before["codegen"]
    assert manager.data["active_chat"] == before["active_chat"]
    assert emitted == [True]


def test_individual_override_survives_refresh_reopen_and_retranslation(build_common_tab):
    tab, manager = build_common_tab()
    tab.common_model_combo.setCurrentIndex(1)
    tab.apply_common_model_btn.click()
    role_combo = tab.agent_task_model_combo
    role_combo.setCurrentIndex(tab._find_task_model_index(role_combo, "beta", "text-only"))
    before = deepcopy(manager.data)

    tab.refresh_from_external_config()
    tab.retranslate_ui()
    reopened, _ = build_common_tab(manager)

    assert reopened.common_model_combo.currentData() is None
    assert reopened.task_models_group.isChecked()
    assert reopened.agent_task_model_combo.currentData()["model_id"] == "text-only"
    for role in ("cv", "codegen", "test", "semantic_selection", "model_training"):
        assert reopened.profile_service.get_role_model_id(role) == "common"
    assert manager.data == before


def test_common_model_revalidates_all_role_catalogs_before_writing(build_common_tab, monkeypatch):
    tab, manager = build_common_tab()
    tab.common_model_combo.setCurrentIndex(1)
    before = deepcopy(manager.data)
    errors = []
    monkeypatch.setattr(settings_ui.notifications, "critical", lambda *_args: errors.append(_args))
    monkeypatch.setattr(
        tab.connection_service, "list_available_models",
        lambda *, role, **_kwargs: [] if role == "cv" else [_row(role)],
    )

    tab.apply_common_model_btn.click()

    assert errors
    assert manager.data == before
    assert not tab.apply_common_model_btn.isEnabled()


def test_common_model_keeps_unavailable_uniform_selection_visible(build_common_tab, monkeypatch):
    tab, manager = build_common_tab()
    for role in tab._task_model_combos:
        manager.set_setting(f"llm.roles.{role}.profile_id", "removed-profile")
        manager.set_setting(f"llm.roles.{role}.model_id", "saved-model")
    monkeypatch.setattr(tab.connection_service, "list_available_models", lambda **_: [])
    before = deepcopy(manager.data)

    tab.refresh_from_external_config()
    tab.retranslate_ui()

    assert tab.common_model_combo.currentData() == {
        "profile_id": "removed-profile", "model_id": "saved-model",
    }
    assert "saved-model" in tab.common_model_combo.currentText()
    assert not tab.apply_common_model_btn.isEnabled()
    assert manager.data == before


def test_common_model_reports_failed_batch_without_partial_role_changes(build_common_tab, monkeypatch):
    tab, manager = build_common_tab()
    tab.common_model_combo.setCurrentIndex(1)
    before = deepcopy(manager.data)
    errors = []
    monkeypatch.setattr(settings_ui.notifications, "critical", lambda *_args: errors.append(_args))
    monkeypatch.setattr(manager, "apply_settings_patch", lambda *_args, **_kwargs: False)

    tab.apply_common_model_btn.click()

    assert errors
    assert manager.data == before


def test_connections_and_common_model_precede_accessible_advanced_controls(build_common_tab):
    tab, _ = build_common_tab()
    layout = tab.scroll_area.widget().layout()
    surfaces = (
        tab.chatgpt_card, tab.providers_group, tab.common_model_group,
        tab.task_models_group, tab.usage_group, tab.advanced_group,
    )
    assert [layout.indexOf(widget) for widget in surfaces] == sorted(
        layout.indexOf(widget) for widget in surfaces
    )
    assert tab.advanced_content.isHidden()
    assert tab.mode_group.parentWidget() is tab.advanced_content
    assert tab.global_generation_group.parentWidget() is tab.advanced_content
    assert tab.prompt_group.parentWidget() is tab.advanced_content
    assert tab.common_model_label.buddy() is tab.common_model_combo
    assert tab.common_model_combo.accessibleName()
    assert tab.focus_agent_section("roles", role="agent")
    assert not tab.task_models_content.isHidden()
    assert tab.focus_agent_section("profiles")
    assert not tab.advanced_content.isHidden()


def test_common_model_pending_survives_refresh_translation_and_advanced_toggle(build_common_tab):
    tab, manager = build_common_tab()
    before = deepcopy(manager.data)
    tab.common_model_combo.setCurrentIndex(1)
    pending = tab.common_model_combo.currentData()
    assert tab.common_model_status_label.property("selectionState") == "pending"

    tab.refresh_from_external_config()
    tab.retranslate_ui()
    tab.advanced_group.setChecked(True)
    tab.advanced_group.setChecked(False)

    assert tab.common_model_combo.currentData() == pending
    assert tab.common_model_status_label.property("selectionState") == "pending"
    assert tab.apply_common_model_btn.isEnabled()
    assert manager.data == before

    tab.apply_common_model_btn.click()
    assert tab.common_model_status_label.property("selectionState") == "applied"
    assert not tab.apply_common_model_btn.isEnabled()
    assert "6" in tab.common_model_status_label.text()
    combo = tab.agent_task_model_combo
    combo.setCurrentIndex(tab._find_task_model_index(combo, "beta", "text-only"))
    assert tab.common_model_status_label.property("selectionState") == "mixed"


def test_common_model_invalid_pending_remains_visible(build_common_tab, monkeypatch):
    tab, manager = build_common_tab()
    tab.common_model_combo.setCurrentIndex(1)
    pending = tab.common_model_combo.currentData()
    before = deepcopy(manager.data)
    monkeypatch.setattr(tab.connection_service, "list_available_models", lambda **_: [])

    tab.refresh_from_external_config()
    tab.retranslate_ui()

    assert tab.common_model_combo.currentData() == pending
    assert "недоступна" in tab.common_model_combo.currentText()
    assert tab.common_model_status_label.property("selectionState") == "invalid"
    assert not tab.apply_common_model_btn.isEnabled()
    assert manager.data == before


def test_common_model_distinguishes_no_catalog_from_no_common_model(build_common_tab, monkeypatch):
    tab, _ = build_common_tab()
    monkeypatch.setattr(tab.connection_service, "list_available_models", lambda **_: [])
    tab._refresh_task_model_combos()
    assert tab.common_model_status_label.property("selectionState") == "empty"
    assert "Нет доступных моделей" in tab.common_model_status_label.text()
    assert tab.common_model_roles_btn.isHidden()

    monkeypatch.setattr(
        tab.connection_service, "list_available_models",
        lambda *, role, **_: [_row(role, model=f"model-{role}")],
    )
    tab._refresh_task_model_combos()
    assert tab.common_model_status_label.property("selectionState") == "no_common"
    assert "Нет модели для всех задач" in tab.common_model_status_label.text()
    assert not tab.common_model_roles_btn.isHidden()
    tab.common_model_roles_btn.click()
    assert tab.task_models_group.isChecked()


def test_connection_refresh_preserves_each_dirty_field_and_updates_clean_fields(build_common_tab, monkeypatch):
    tab, manager = build_common_tab()
    custom = tab._connection_rows["custom_openai_compat"]
    api = tab._connection_rows["openai"]
    custom.api_key_edit.setText("custom-draft")
    custom.endpoint_edit.setText("http://127.0.0.1:3999/v1")
    api.api_key_edit.setText("api-draft")
    keys = {"custom_openai_compat": "stored-old", "openai": "stored-api", "anthropic": "stored-new"}
    monkeypatch.setattr(tab.connection_service, "get_api_key", lambda connection_id: keys.get(connection_id, ""))
    before = deepcopy(manager.data)

    tab._refresh_connection_rows()
    tab.retranslate_ui()

    assert custom.api_key_edit.text() == "custom-draft"
    assert custom.endpoint_edit.text() == "http://127.0.0.1:3999/v1"
    assert api.api_key_edit.text() == "api-draft"
    assert tab._connection_rows["anthropic"].api_key_edit.text() == "stored-new"
    assert manager.data == before


def test_profile_refresh_preserves_dirty_fields_and_new_profile_draft(build_common_tab):
    tab, manager = build_common_tab()
    tab.profile_model_edit.setText("draft-model")
    tab.profile_api_base_edit.setText("http://127.0.0.1:3999/v1")
    tab.profile_api_key_edit.setText("draft-key")
    manager.set_setting("llm.profiles.alpha.label", "Updated label")
    before = deepcopy(manager.data)

    tab._on_chatgpt_changed()
    tab.retranslate_ui()

    assert tab.profile_model_edit.text() == "draft-model"
    assert tab.profile_api_base_edit.text() == "http://127.0.0.1:3999/v1"
    assert tab.profile_api_key_edit.text() == "draft-key"
    assert tab.profile_label_edit.text() == "Updated label"
    assert manager.data == before

    tab._new_profile()
    tab.profile_id_edit.setText("new-provider")
    tab.profile_model_edit.setText("exact-server-model")
    tab._on_chatgpt_changed()
    assert tab.profile_combo.currentIndex() == -1
    assert tab.profile_id_edit.text() == "new-provider"
    assert tab.profile_model_edit.text() == "exact-server-model"
    assert manager.data == before

    tab.profile_combo.setCurrentIndex(tab.profile_combo.findData("alpha"))
    assert tab.profile_id_edit.text() == "alpha"
    assert tab.profile_model_edit.text() == "common"


@pytest.mark.parametrize("connection_id", ["ollama", "lmstudio", "custom_openai_compat"])
def test_local_model_action_prepares_exact_profile_without_save_or_network(build_common_tab, monkeypatch, connection_id):
    tab, manager = build_common_tab()
    row = tab._connection_rows[connection_id]
    row.endpoint_edit.setText("http://127.0.0.1:3999/v1")
    row.api_key_edit.setText("local-draft-key")
    before = deepcopy(manager.data)
    monkeypatch.setattr(tab.access_service, "check_profile", lambda *_: pytest.fail("unexpected network check"))
    monkeypatch.setattr(tab.connection_service, "save_connection", lambda *_a, **_k: pytest.fail("unexpected save"))

    row.edit_model_btn.click()

    assert tab.advanced_group.isChecked()
    assert tab.profile_id_edit.text() == row.definition.profile_id
    assert tab.profile_kind_combo.currentData() == "direct"
    assert tab.profile_model_edit.text() == ""
    assert tab.profile_api_base_edit.text() == "http://127.0.0.1:3999/v1"
    assert tab.profile_api_key_edit.text() == "local-draft-key"
    assert row.edit_model_btn.parentWidget() is not row.save_btn.parentWidget()
    assert "необязательно" in row.api_key_edit.placeholderText()
    assert "необязательно" in row.api_key_edit.accessibleName()
    assert manager.data == before


def test_local_model_action_opens_existing_profile_and_preserves_exact_model(build_common_tab):
    tab, manager = build_common_tab()
    tab.profile_service.save_profile(LLMProfile(
        "ollama_local", "Ollama", "direct", "ollama/exact-model:custom",
        api_base="http://127.0.0.1:11434",
    ))
    tab._refresh_profile_combos()
    before = deepcopy(manager.data)

    tab._connection_rows["ollama"].edit_model_btn.click()

    assert tab.profile_combo.currentData() == "ollama_local"
    assert tab.profile_model_edit.text() == "ollama/exact-model:custom"
    assert manager.data == before


def test_explicit_connection_save_accepts_only_its_draft_baseline(build_common_tab, monkeypatch):
    from llm.core.profiles import profile_secret_key

    tab, manager = build_common_tab()
    secrets = {}
    tab.profile_service._read_secret = lambda key, default="": secrets.get(key, default)
    tab.profile_service._write_secret = lambda key, value: secrets.__setitem__(key, value) or True
    monkeypatch.setattr(tab, "_start_access_check", lambda *_a, **_k: False)
    row = tab._connection_rows["custom_openai_compat"]
    other = tab._connection_rows["openai"]
    row.api_key_edit.setText("saved-key")
    row.endpoint_edit.setText("http://127.0.0.1:3999/v1")
    other.api_key_edit.setText("other-draft")
    assert row.save_btn.text() == "Подключить"

    tab._save_connection_row("custom_openai_compat")

    assert row.save_btn.text() == "Проверить"
    assert row.api_key_edit.text() == "saved-key"
    assert row.endpoint_edit.text() == "http://127.0.0.1:3999/v1"
    assert other.api_key_edit.text() == "other-draft"
    secrets[profile_secret_key("custom_openai_compat")] = "rotated-key"
    manager.set_setting("llm.profiles.custom_openai_compat.api_base", "http://127.0.0.1:4999/v1")

    tab._refresh_connection_rows()

    assert row.api_key_edit.text() == "rotated-key"
    assert row.endpoint_edit.text() == "http://127.0.0.1:4999/v1"
    assert other.api_key_edit.text() == "other-draft"


def test_profile_projection_matching_store_accepts_the_new_baseline(build_common_tab):
    tab, manager = build_common_tab()
    tab.profile_model_edit.setText("projected-model")
    manager.set_setting("llm.profiles.alpha.model", "projected-model")
    tab._refresh_profile_combos()
    manager.set_setting("llm.profiles.alpha.model", "next-model")

    tab._refresh_profile_combos()

    assert tab.profile_model_edit.text() == "next-model"


def test_connected_endpoint_without_catalog_models_has_clear_status(build_common_tab, monkeypatch):
    tab, _ = build_common_tab()
    get_state = tab.connection_service.get_state
    monkeypatch.setattr(
        tab.connection_service, "get_state",
        lambda connection_id: replace(
            get_state(connection_id), configured=True, authenticated=True, model_count=0,
        ),
    )

    tab._refresh_connection_rows()

    row = tab._connection_rows["custom_openai_compat"]
    assert "сервер не вернул моделей" in row.status_label.text()
    assert "Укажите модель вручную" in row.status_label.text()
    assert row.save_btn.text() == "Проверить"
