from PySide6.QtWidgets import QApplication, QWidget

from gui.llm_settings_tab import LLMSettingsTab
from ide_interaction.codegen.gui import ui_settings_tab as ui_settings_tab_module
from ide_interaction.codegen.gui.ui_settings_tab import (
    refresh_codegen_llm_section,
    setup_settings_tab,
)


_APP = QApplication.instance() or QApplication([])


class _DummyCodegenWidget(QWidget):
    def __getattr__(self, name):
        if name.startswith("_"):
            return lambda *args, **kwargs: None
        raise AttributeError(name)


class _Settings:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def test_llm_settings_tab_does_not_save_on_init(monkeypatch):
    calls = []

    original_save = LLMSettingsTab.save_settings

    def _spy_save(self):
        calls.append("save")
        return original_save(self)

    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda *_: "")
    monkeypatch.setattr(LLMSettingsTab, "save_settings", _spy_save)

    tab = LLMSettingsTab(settings_manager=_Settings())

    assert tab is not None
    assert calls == []


def test_codegen_embedded_llm_settings_are_lazy_loaded():
    host = _DummyCodegenWidget()
    container = QWidget()

    setup_settings_tab(
        host,
        container,
        default_projects_dir="C:/tmp/projects",
        embedded=True,
    )

    assert getattr(host, "llm_group", None) is not None
    assert getattr(host, "codegen_model_combo", None) is not None
    assert getattr(host, "refresh_codegen_models_btn", None) is not None
    assert getattr(host, "open_shared_llm_settings_btn", None) is not None
    assert getattr(host, "editor_group", None) is not None
    assert host.editor_theme_combo.findData("auto") >= 0
    assert host.editor_theme_combo.findData("high_contrast") >= 0
    assert host.editor_font_size_spin.minimum() == 10
    assert host.editor_font_size_spin.maximum() == 32
    assert host.editor_tab_size_spin.minimum() == 1
    assert host.editor_tab_size_spin.maximum() == 8
    assert host.editor_word_wrap_combo.findData("bounded") >= 0
    assert host.editor_render_whitespace_combo.findData("all") >= 0
    assert getattr(host, "language_services_status_label", None) is not None
    assert getattr(host, "openhands_group", None) is not None
    assert host.openhands_workspace_mode_combo.findData("local") >= 0
    assert host.openhands_workspace_mode_combo.findData("remote_shared") >= 0
    assert host.openhands_remote_timeout_spin.minimum() == 30
    assert host.openhands_remote_timeout_spin.maximum() == 3600
    assert getattr(host, "openhands_workspace_status_label", None) is not None
    assert "_ensure_embedded_llm_settings_widget" not in host.__dict__


def test_codegen_settings_tab_populates_shared_model_picker(monkeypatch):
    host = _DummyCodegenWidget()
    container = QWidget()

    monkeypatch.setattr(
        ui_settings_tab_module,
        "current_codegen_role_selection",
        lambda settings_manager=None: ("openai_direct", "openai/gpt-5-mini"),
    )
    monkeypatch.setattr(
        ui_settings_tab_module,
        "list_codegen_available_models",
        lambda settings_manager=None: [
            type(
                "Row",
                (),
                {
                    "profile_id": "openai_direct",
                    "model_id": "openai/gpt-5-mini",
                    "display_label": "gpt-5-mini · OpenAI",
                },
            )()
        ],
    )
    monkeypatch.setattr(
        ui_settings_tab_module,
        "describe_codegen_selection",
        lambda settings_manager=None: ("Codegen: openai/gpt-5-mini · OpenAI", "#2e7d32"),
    )
    monkeypatch.setattr(
        ui_settings_tab_module,
        "_format_codegen_usage_summary",
        lambda settings_manager=None: "Events: 1 · Tokens: 42",
    )

    setup_settings_tab(
        host,
        container,
        default_projects_dir="C:/tmp/projects",
        embedded=True,
    )
    refresh_codegen_llm_section(host, reload_models=True)

    payload = host.codegen_model_combo.currentData()
    assert isinstance(payload, dict)
    assert payload["profile_id"] == "openai_direct"
    assert payload["model_id"] == "openai/gpt-5-mini"
    assert host.codegen_llm_status_label.text() == "Codegen: openai/gpt-5-mini · OpenAI"
    assert host.codegen_llm_usage_label.text() == "Events: 1 · Tokens: 42"


def test_codegen_usage_summary_handles_unknown_cost(monkeypatch):
    from llm.core.usage import LLMUsageSummary

    monkeypatch.setattr(
        ui_settings_tab_module,
        "current_codegen_role_selection",
        lambda settings_manager=None: ("profile", "model"),
    )
    monkeypatch.setattr(
        ui_settings_tab_module,
        "LLMUsageStore",
        lambda: type("Store", (), {"summarize": lambda self, **_kw: LLMUsageSummary(
            event_count=1, total_tokens=42, cost_usd=None,
        )})(),
    )
    summary = ui_settings_tab_module._format_codegen_usage_summary()
    assert "42" in summary
    assert "$" not in summary
