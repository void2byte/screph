from ui_common.combobox import combo_item_enabled
from copy import deepcopy

import pytest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from gui.cv_settings_tab import CVSettingsTab
from llm.core.connections import LLMAvailableModel
from settings_core.stores import get_nested, set_nested
from tests.settings_test_double import SettingsPatchTestDouble
from vision.auto_tune.config import AutoTuneConfig


_APP = QApplication.instance() or QApplication([])


class _Settings(SettingsPatchTestDouble):
    def __init__(self):
        self._values = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self._values, key, self._values.get(key, default))
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self._values, key, value)


def _profile(manager, profile_id, *, kind="direct", model=""):
    manager.set_setting(
        f"llm.profiles.{profile_id}",
        {
            "label": profile_id,
            "kind": kind,
            "model": model,
            "api_base": None,
            "timeout_seconds": 60.0,
            "retry_count": 2,
            "enabled": True,
        },
    )


def _tab(monkeypatch, manager, qtbot):
    monkeypatch.setattr("gui.cv_settings_tab._load_cv_subtab_class", lambda *_: None)
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda: type(
        "T", (), {"language_changed": type("S", (), {"connect": lambda *_: None})()}
    )())
    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda *_: "")
    monkeypatch.setattr("gui.cv_settings_tab.get_config", lambda *_a, **_kw: AutoTuneConfig())
    monkeypatch.setattr("gui.cv_settings_tab.set_config", lambda *_a, **_kw: None)
    monkeypatch.setattr("gui.cv_settings_tab.notifications.critical",
                        lambda *args: pytest.fail(f"Unexpected settings error: {args[-1]}"))
    tab = CVSettingsTab(manager)
    qtbot.addWidget(tab)
    return tab


def test_empty_cv_role_stays_unconfigured_with_an_available_profile(monkeypatch, qtbot):
    manager = _Settings()
    _profile(manager, "available", model="local/model")
    tab = _tab(monkeypatch, manager, qtbot)
    assert tab.cv_llm_provider_combo.count() > 1
    tab.cv_autotune_timeout_spin.setValue(45)
    tab._save_cv_settings()
    assert tab.cv_llm_provider_combo.currentData() == ""
    assert tab.cv_llm_model_combo.currentData() == ""
    assert manager.get_setting("llm.roles.cv.profile_id", "") == ""


@pytest.mark.parametrize("disabled", [False, True])
def test_unavailable_cv_assignment_remains_visible_and_does_not_block_other_settings(monkeypatch, qtbot, disabled):
    manager = _Settings()
    _profile(manager, "available", model="local/model")
    if disabled:
        _profile(manager, "removed-profile", model="vendor/old-model")
        manager.set_setting("llm.profiles.removed-profile.enabled", False)
    manager.set_setting("llm.roles.cv.profile_id", "removed-profile")
    manager.set_setting("llm.roles.cv.model_id", "vendor/old-model")
    before = deepcopy(manager.get_setting("llm.roles.cv"))
    tab = _tab(monkeypatch, manager, qtbot)
    tab.cv_autotune_timeout_spin.setValue(45)
    tab._save_cv_settings()

    assert tab.cv_llm_provider_combo.currentData() == "removed-profile"
    assert tab.cv_llm_model_combo.currentData() == "vendor/old-model"
    assert "источник" in tab.cv_llm_model_status_label.text()
    assert not combo_item_enabled(tab.cv_llm_model_combo, tab.cv_llm_model_combo.currentIndex())
    assert manager.get_setting("llm.roles.cv") == before


def test_chatgpt_profile_model_is_not_fallback_catalog(monkeypatch, qtbot):
    manager = _Settings()
    _profile(manager, "chatgpt_account", kind="chatgpt", model="gpt-4o")
    tab = _tab(monkeypatch, manager, qtbot)
    assert tab.cv_llm_provider_combo.findData("chatgpt_account") == -1

    manager.set_setting("llm.roles.cv.profile_id", "chatgpt_account")
    tab.refresh_from_external_settings()
    assert tab.cv_llm_provider_combo.currentData() == "chatgpt_account"
    assert not combo_item_enabled(tab.cv_llm_provider_combo, tab.cv_llm_provider_combo.currentIndex())
    assert tab.cv_llm_model_combo.currentData() == "gpt-4o"
    assert not combo_item_enabled(tab.cv_llm_model_combo, tab.cv_llm_model_combo.currentIndex())


def test_cv_refresh_retires_native_items_and_preserves_unavailable_assignment(monkeypatch, qtbot):
    manager = _Settings()
    manager.set_setting("llm.roles.cv.profile_id", "missing-profile")
    manager.set_setting("llm.roles.cv.model_id", "vendor/retired-model")
    before = deepcopy(manager.get_setting("llm.roles.cv"))
    tab = _tab(monkeypatch, manager, qtbot)
    provider_combo, model_combo = tab.cv_llm_provider_combo, tab.cv_llm_model_combo
    models = provider_combo.model(), model_combo.model()
    retired = [combo.model().item(combo.currentIndex())
               for combo in (provider_combo, model_combo)]
    assert all(isValid(item) for item in retired)

    tab.refresh_from_external_settings()

    assert all(not isValid(item) for item in retired)
    assert (provider_combo.model(), model_combo.model()) == models
    assert provider_combo.currentData() == "missing-profile"
    assert model_combo.currentData() == "vendor/retired-model"
    assert all(not combo_item_enabled(combo, combo.currentIndex())
               for combo in (provider_combo, model_combo))
    assert manager.get_setting("llm.roles.cv") == before


def test_external_role_clear_does_not_restore_the_previously_displayed_profile(monkeypatch, qtbot):
    manager = _Settings()
    _profile(manager, "available", model="local/model")
    manager.set_setting("llm.roles.cv.profile_id", "available")
    manager.set_setting("llm.roles.cv.model_id", "local/model")
    tab = _tab(monkeypatch, manager, qtbot)
    manager.set_setting("llm.roles.cv.profile_id", "")
    manager.set_setting("llm.roles.cv.model_id", "")

    tab._load_autotune_runtime_settings()
    tab._save_cv_settings()

    assert tab.cv_llm_provider_combo.currentData() == ""
    assert tab.cv_llm_model_combo.currentData() == ""
    assert manager.get_setting("llm.roles.cv.profile_id") == ""


def test_cv_profile_default_wins_over_catalog_order_and_remains_inherited(monkeypatch, qtbot):
    manager = _Settings()
    _profile(manager, "available", model="local/default")
    manager.set_setting("llm.roles.cv.profile_id", "available")
    manager.set_setting("llm.roles.cv.model_id", "")
    tab = _tab(monkeypatch, manager, qtbot)
    tab._cv_available_models = [
        LLMAvailableModel("cv", "fixture", "Local", "available", model,
                          model, "fixture", True, True)
        for model in ("local/first", "local/default")
    ]

    tab._populate_cv_llm_models("available")
    tab.cv_autotune_timeout_spin.setValue(45)
    tab._save_cv_settings()

    assert tab.cv_llm_model_combo.currentData() == "local/default"
    assert manager.get_setting("llm.roles.cv.model_id") == ""


def test_cv_empty_model_does_not_select_first_account_catalog_entry(monkeypatch, qtbot):
    manager = _Settings()
    _profile(manager, "chatgpt_account", kind="chatgpt")
    manager.set_setting("llm.roles.cv.profile_id", "chatgpt_account")
    manager.set_setting("llm.roles.cv.model_id", "")
    tab = _tab(monkeypatch, manager, qtbot)
    tab._cv_available_models = [
        LLMAvailableModel("cv", "fixture", "ChatGPT", "chatgpt_account", "gpt-5.5",
                          "gpt-5.5", "fixture", True, True)
    ]

    tab._populate_cv_llm_models("chatgpt_account")
    tab.cv_autotune_timeout_spin.setValue(45)
    tab._save_cv_settings()

    assert tab.cv_llm_model_combo.currentData() == ""
    assert manager.get_setting("llm.roles.cv.model_id") == ""


def test_only_explicit_cv_model_edits_change_the_role(monkeypatch, qtbot):
    manager = _Settings()
    _profile(manager, "one", model="local/a")
    _profile(manager, "two", model="local/b")
    tab = _tab(monkeypatch, manager, qtbot)
    tab.cv_llm_provider_combo.setCurrentIndex(tab.cv_llm_provider_combo.findData("one"))
    assert tab.cv_llm_model_combo.isEnabled()
    assert manager.get_setting("llm.roles.cv.profile_id") == "one"
    assert manager.get_setting("llm.roles.cv.model_id") == "local/a"
    manager.set_setting("llm.roles.cv.profile_id", "two")
    manager.set_setting("llm.roles.cv.model_id", "local/b")
    tab.cv_autotune_timeout_spin.setValue(45)
    tab._save_cv_settings()
    assert manager.get_setting("llm.roles.cv.profile_id") == "two"
    assert manager.get_setting("llm.roles.cv.model_id") == "local/b"


def test_agent_can_follow_a_profile_then_pin_without_a_spurious_draft(monkeypatch, qtbot):
    from gui.agent_settings_bindings.vision import bind_cv_routing

    manager = _Settings()
    _profile(manager, "one", model="local/one")
    _profile(manager, "two", model="local/two")
    profile_key, model_key = "llm.roles.cv.profile_id", "llm.roles.cv.model_id"
    manager.set_setting(profile_key, "one")
    manager.set_setting(model_key, "local/one")
    tab = _tab(monkeypatch, manager, qtbot)
    binding = bind_cv_routing(tab)
    for patch in ({model_key: ""}, {profile_key: "two"}, {model_key: "local/manual"}):
        assert binding.values() == binding.baseline
        binding.validate_projection(patch)
        for key, value in patch.items():
            manager.set_setting(key, value)
        binding.sync(patch)
        assert binding.values() == {key: manager.get_setting(key) for key in (model_key, profile_key)}
        assert tab.cv_llm_model_combo.currentData() == (
            manager.get_setting(model_key) or "local/" + manager.get_setting(profile_key)
        )
