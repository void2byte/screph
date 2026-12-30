from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import gui.llm_settings_tab as llm_settings_tab_module
from gui.llm_settings_tab import LLMSettingsTab
from llm.core.access import LLMAccessStatus
from llm.core.usage import LLMUsageEvent, LLMUsageStore
from settings_core.stores import get_nested, set_nested
from tests.settings_test_double import SettingsPatchTestDouble
from vision.auto_tune.config import AutoTuneConfig, TuningMode

_APP = QApplication.instance() or QApplication([])


class _FakeSettingsManager(SettingsPatchTestDouble):
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = get_nested(self.data, key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


def _build_tab(
    monkeypatch,
    *,
    manager=None,
    config_available=False,
    config=None,
    codegen_enabled=False,
):
    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda key, default="": default)
    monkeypatch.setattr("llm.core.profiles._default_delete_secret", lambda *_: True)
    monkeypatch.setattr("llm.core.profiles._default_write_secret", lambda *_: True)
    monkeypatch.setattr(
        llm_settings_tab_module,
        "is_codegen_mode_available",
        lambda: codegen_enabled,
    )
    monkeypatch.setattr(
        llm_settings_tab_module,
        "_CONFIG_AVAILABLE",
        config_available,
    )
    saved_configs = []
    if config_available:
        cfg = config or AutoTuneConfig()
        monkeypatch.setattr(
            llm_settings_tab_module, "get_config", lambda *_a, **_k: cfg
        )
        monkeypatch.setattr(
            llm_settings_tab_module,
            "set_config",
            lambda new_config, **_kwargs: saved_configs.append(new_config.to_dict()),
        )
    tab = LLMSettingsTab(settings_manager=manager)
    return tab, saved_configs


def test_llm_settings_tab_saves_profile_without_assigning_roles(monkeypatch):
    manager = _FakeSettingsManager()
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)

    try:
        tab.profile_label_edit.setText("Vision Main")
        tab.profile_id_edit.clear()
        tab._sync_profile_id_from_label()
        tab.profile_kind_combo.setCurrentIndex(
            tab.profile_kind_combo.findData("direct")
        )
        tab.profile_model_edit.setText("openai/gpt-5-mini")
        tab.profile_api_base_edit.setText("https://api.example/v1")
        tab.profile_timeout_spin.setValue(45)
        tab.profile_retry_spin.setValue(3)

        tab._save_profile()

        assert (
            get_nested(manager.data, "llm.profiles.vision-main.label") == "Vision Main"
        )
        assert get_nested(manager.data, "llm.profiles.vision-main.kind") == "direct"
        assert (
            get_nested(manager.data, "llm.profiles.vision-main.model")
            == "openai/gpt-5-mini"
        )
        assert (
            get_nested(manager.data, "llm.profiles.vision-main.api_base")
            == "https://api.example/v1"
        )
        assert not manager.data["llm"].get("roles")
        assert tab.profile_combo.currentData() == "vision-main"
        assert tab.cv_task_model_combo.currentData()["profile_id"] == ""
        assert tab.test_task_model_combo.currentData()["profile_id"] == ""
        assert tab.profile_status_label.text() == "Профиль сохранен"
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_loads_existing_profiles_and_roles(monkeypatch):
    manager = _FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "alpha": {
                        "label": "Alpha",
                        "kind": "proxy",
                        "model": "cv-alpha",
                        "api_base": "https://proxy-a.example/v1",
                    },
                    "beta": {
                        "label": "Beta",
                        "kind": "direct",
                        "model": "openai/gpt-4.1-mini",
                    },
                },
                "roles": {
                    "cv": {"profile_id": "beta"},
                    "test": {"profile_id": "alpha"},
                },
            }
        }
    )
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)

    try:
        assert tab.profile_combo.count() == 2
        assert tab.profile_label_edit.text() == "Alpha"
        assert tab.profile_model_edit.text() == "cv-alpha"
        assert tab.cv_task_model_combo.currentData()["profile_id"] == "beta"
        assert tab.test_task_model_combo.currentData()["profile_id"] == "alpha"
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_saves_cv_generation_settings_and_roles(monkeypatch):
    manager = _FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "shared": {
                        "label": "Shared",
                        "kind": "direct",
                        "model": "ollama/test",
                    }
                }
            }
        }
    )
    config = AutoTuneConfig()
    tab, saved_configs = _build_tab(
        monkeypatch,
        manager=manager,
        config_available=True,
        config=config,
    )

    try:
        tab.mode_combo.setCurrentIndex(tab.mode_combo.findData("llm_only"))
        tab.delegate_algorithm_checkbox.setChecked(True)
        tab.cv_include_full_context_checkbox.setChecked(True)
        tab.global_generation_enabled_checkbox.setChecked(True)
        tab.global_temperature_enabled_checkbox.setChecked(True)
        tab.global_temperature_spin.setValue(0.65)
        tab.global_max_tokens_enabled_checkbox.setChecked(True)
        tab.global_max_tokens_spin.setValue(3333)
        tab.custom_prompt_edit.setPlainText("Prefer clean UI segmentation.")

        for combo in (tab.cv_task_model_combo, tab.test_task_model_combo):
            index = tab._find_task_model_index(combo, "shared", "")
            assert index >= 0
            combo.setCurrentIndex(index)

        tab.save_settings()

        assert config.mode is TuningMode.LLM_ONLY
        assert config.llm.enabled is True
        assert config.llm.delegate_algorithm_selection is True
        assert config.llm.include_full_image_context is True
        assert config.llm.use_global_generation_params is True
        assert config.llm.temperature == 0.65
        assert config.llm.max_tokens == 3333
        assert config.llm.custom_prompt == "Prefer clean UI segmentation."
        assert get_nested(manager.data, "llm.roles.cv.profile_id") == "shared"
        assert get_nested(manager.data, "llm.roles.test.profile_id") == "shared"
        assert saved_configs
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_check_profile_updates_plain_text_status(monkeypatch, qtbot):
    manager = _FakeSettingsManager()
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)

    try:
        tab.profile_label_edit.setText("Managed Proxy")
        tab.profile_id_edit.setText("managed-proxy")
        tab.profile_kind_combo.setCurrentIndex(tab.profile_kind_combo.findData("proxy"))
        tab.profile_model_edit.setText("cv-managed")
        tab.profile_api_base_edit.setText("https://proxy.example/v1")

        monkeypatch.setattr(
            tab.access_service,
            "check_profile",
            lambda profile: LLMAccessStatus(
                configured=True,
                authenticated=True,
                profile_id=profile.id,
                model=profile.model,
                details="OK",
                allowed_models=("cv-managed", "cv-fallback"),
            ),
        )

        tab._check_current_profile()
        qtbot.waitUntil(
            lambda: "Доступ подтвержден" in tab.profile_status_label.text(),
            timeout=5000,
        )

        assert tab.profile_status_label.textFormat() == Qt.TextFormat.PlainText
        assert "Доступ подтвержден" in tab.profile_status_label.text()
        assert "cv-managed" in tab.profile_status_label.text()
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_shows_usage_and_proxy_limits(monkeypatch, tmp_path, qtbot):
    manager = _FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "managed": {
                        "label": "Managed",
                        "kind": "proxy",
                        "model": "cv-managed",
                        "api_base": "https://proxy.example",
                    }
                }
            }
        }
    )
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)
    tab.usage_store = LLMUsageStore(tmp_path / "usage.jsonl")
    tab.usage_store.append(
        LLMUsageEvent(
            timestamp=100,
            feature="cv",
            profile_id="managed",
            model="cv-managed",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            cost_usd=0.002,
            latency_ms=120,
            status="ok",
        )
    )

    try:
        monkeypatch.setattr(
            tab.access_service,
            "check_profile",
            lambda profile: LLMAccessStatus(
                configured=True,
                authenticated=True,
                profile_id=profile.id,
                model=profile.model,
                details="OK",
                allowed_models=("cv-managed",),
                budget={"spend": 1.5, "max_budget": 10.0},
                rate_limits={"rpm_limit": 60, "tpm_limit": 12000},
            ),
        )

        tab._refresh_usage_summary(fetch_access=True)
        qtbot.waitUntil(
            lambda: "spend: 1.5" in tab.usage_details_edit.toPlainText(),
            timeout=5000,
        )

        details = tab.usage_details_edit.toPlainText()
        assert "15" in tab.usage_status_label.text()
        assert "spend: 1.5" in details
        assert "max_budget: 10" in details
        assert "rpm_limit: 60" in details
        assert "cv-managed" in details
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_deletes_only_profile_key(monkeypatch):
    manager = _FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "demo": {
                        "label": "Demo",
                        "kind": "direct",
                        "model": "openai/gpt-5-mini",
                    }
                }
            }
        }
    )
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)

    try:
        deleted = []
        monkeypatch.setattr(
            tab.profile_service,
            "delete_api_key",
            lambda profile_id: deleted.append(profile_id),
        )

        tab._delete_profile_key()

        assert deleted == ["demo"]
        assert tab.profile_api_key_edit.text() == ""
        assert (
            get_nested(manager.data, "llm.profiles.demo.model") == "openai/gpt-5-mini"
        )
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_deletes_profile_and_clears_roles(monkeypatch):
    manager = _FakeSettingsManager(
        {
            "llm": {
                "profiles": {
                    "demo": {
                        "label": "Demo",
                        "kind": "direct",
                        "model": "openai/gpt-5-mini",
                    }
                },
                "roles": {
                    "cv": {"profile_id": "demo"},
                    "test": {"profile_id": "demo"},
                },
            }
        }
    )
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)

    try:
        assert tab.profile_combo.currentData() == "demo"

        tab._delete_profile()

        profiles = get_nested(manager.data, "llm.profiles")
        assert "demo" not in profiles
        assert get_nested(manager.data, "llm.roles.cv.profile_id") == ""
        assert get_nested(manager.data, "llm.roles.test.profile_id") == ""
        assert tab.profile_combo.findData("demo") < 0
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_starts_in_simple_mode_with_hidden_advanced(monkeypatch):
    tab, _saved_configs = _build_tab(monkeypatch, manager=_FakeSettingsManager())

    try:
        assert tab.providers_group.isHidden() is False
        assert tab.task_models_group.isHidden() is False
        assert tab.advanced_group.isCheckable()
        assert tab.advanced_group.isChecked() is False
        assert tab.advanced_content.isHidden()
        assert "openai" in tab._connection_rows
        assert "agent" in tab._task_model_combos
        assert "cv" in tab._task_model_combos
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_focuses_agent_navigation_sections(monkeypatch):
    tab, _saved_configs = _build_tab(monkeypatch, manager=_FakeSettingsManager())

    try:
        assert tab.focus_agent_section("roles", role="agent") is True
        assert tab.task_models_group.isChecked() is True
        assert tab._task_model_combos["agent"] is tab.agent_task_model_combo
        assert tab.focus_agent_section("usage") is True
        assert tab.focus_agent_section("unknown") is False
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_llm_settings_tab_persists_simple_task_model_selection(monkeypatch):
    manager = _FakeSettingsManager()
    tab, _saved_configs = _build_tab(monkeypatch, manager=manager)

    try:
        monkeypatch.setattr(
            tab.profile_service, "_read_secret",
            lambda key, default="": "fixture" if key == "LLM_PROFILE_OPENAI_DIRECT_API_KEY" else default,
        )
        tab._refresh_task_model_combos()

        combo = tab.cv_task_model_combo
        assert combo.count() >= 2
        combo.setCurrentIndex(1)

        assert get_nested(manager.data, "llm.profiles.openai_direct.label") == "OpenAI"
        assert get_nested(manager.data, "llm.roles.cv.profile_id") == "openai_direct"
        assert get_nested(manager.data, "llm.roles.cv.model_id") == "openai/gpt-5-mini"
        assert tab.cv_task_model_combo.currentData()["profile_id"] == "openai_direct"
    finally:
        tab.deleteLater()
        _APP.processEvents()


def test_access_response_after_a_key_change_is_discarded(monkeypatch, qtbot):
    from threading import Event

    manager = _FakeSettingsManager()
    tab, _ = _build_tab(monkeypatch, manager=manager)
    qtbot.addWidget(tab)
    keys = {"current": "first"}
    monkeypatch.setattr(tab.profile_service, "get_api_key", lambda _: keys["current"])
    profile = tab.connection_service.save_connection("openai")
    release = Event()

    def check(profile):
        assert release.wait(5)
        return LLMAccessStatus(
            configured=True, authenticated=True, profile_id=profile.id, model=profile.model,
            allowed_models=("stale",),
        )

    monkeypatch.setattr(tab.access_service, "check_profile", check)
    try:
        assert tab._start_access_check(profile, track_profile_form=False)
        keys["current"] = "second"
    finally:
        release.set()
    qtbot.waitUntil(lambda: not tab._access_jobs.is_running)
    assert not tab.connection_service.get_state("openai").authenticated
    assert "stale" not in tab.profile_status_label.text()
    assert not manager.data["llm"].get("roles")
