from dataclasses import asdict

import pytest
from pathlib import Path

from PySide6.QtCore import QCoreApplication, Qt, QTranslator, Signal
from PySide6.QtWidgets import QWidget

from llm.core.adapters.codegen import get_codegen_status
from llm.core.contracts import LLMProfile
from tests.test_codegen_optional_boundaries import DummySettingsManager, DummyTranslationManager


def settings_for(profile_id="", model="openai/test", kind="direct", enabled=True):
    profiles = {"chatgpt_account": asdict(LLMProfile("chatgpt_account", "ChatGPT", "chatgpt", "gpt-6-astra"))}
    if profile_id and profile_id != "chatgpt_account":
        profiles[profile_id] = asdict(LLMProfile(profile_id, profile_id, kind, model, enabled=enabled))
    settings = DummySettingsManager({"llm.profiles": profiles,
        "llm.roles.codegen.profile_id": profile_id, "llm.roles.codegen.model_id": model,
        "code.mode": "pearai", "ide.selected_ide": "trae"})
    return settings


@pytest.mark.parametrize("profile_id,model,kind,key,enabled,available", [
    ("", "", "direct", "", True, False),
    ("chatgpt_account", "gpt-6-astra", "chatgpt", "", True, True),
    ("openai_api", "openai/test", "direct", "", True, False),
    ("openai_api", "openai/test", "direct", "test-key", True, True),
    ("openai_api", "openai/test", "direct", "test-key", False, False),
    ("ollama_local", "ollama/test", "direct", "", True, True),
    ("proxy", "openai/test", "proxy", "", True, False),
])
def test_codegen_connection_checks_selected_role_without_discovery(monkeypatch, profile_id, model, kind, key, enabled, available):
    settings = settings_for(profile_id, model, kind, enabled)
    monkeypatch.setattr("llm.core.catalog.LLMModelCatalogService.list_models",
                        lambda *_: pytest.fail("Selection must not start model discovery or inference"))
    status = get_codegen_status(lambda *_: key, settings_manager=settings, discover_models=False)
    assert status["available"] is available


def test_codegen_saved_backend_override_is_explicit_and_not_rerouted():
    settings = settings_for("openai_api", "openai/test", "direct")
    settings.values["codegen.agent_backend"] = "codex"
    status = get_codegen_status(lambda *_: "test-key", settings_manager=settings, discover_models=False)
    assert status["available"] is False
    assert status["backend"] == "codex"
    assert status["error_code"] == "codegen_codex_profile_required"

    settings = settings_for("chatgpt_account", "gpt-6-astra", "chatgpt")
    settings.values["codegen.agent_backend"] = "openhands"
    status = get_codegen_status(settings_manager=settings, discover_models=False)
    assert status["available"] is False
    assert status["error_code"] == "chatgpt_unsupported"


def test_codegen_status_without_settings_is_unavailable():
    status = get_codegen_status(settings_manager=None, discover_models=False)
    assert status["available"] is False
    assert status["backend"] == "unavailable"


@pytest.fixture
def ide_tab(qtbot, monkeypatch):
    import gui.ide_interaction_tab as module
    class _FakeCodexConnectionCard(QWidget):
        connection_changed = Signal()
        source_selected = Signal(str)

        def __init__(self, _settings, parent=None):
            super().__init__(parent)

        @property
        def account_state(self):
            return None

        def retranslate_ui(self):
            pass

    monkeypatch.setattr("llm.ui.codex_connection.CodexConnectionCard", _FakeCodexConnectionCard)
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args, **_kwargs: DummyTranslationManager())
    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda *_: "")
    monkeypatch.setattr("llm.core.catalog.LLMModelCatalogService.list_models",
                        lambda *_: pytest.fail("No network discovery in the settings interaction"))
    settings = settings_for()
    tab = module.IdeInteractionTab(settings)
    qtbot.addWidget(tab)
    return tab, settings


@pytest.mark.parametrize("combo_name,key,previous", [
    ("code_mode_combo", "code.mode", "pearai"),
    ("ide_combo", "ide.selected_ide", "trae"),
])
def test_unavailable_openhands_is_not_persisted_and_offers_explicit_alternatives(ide_tab, qtbot, tmp_path, combo_name, key, previous):
    tab, settings = ide_tab
    combo = getattr(tab, combo_name)
    before = dict(settings.values)
    combo.setCurrentIndex(combo.findData("codegen"))
    dialog = tab._codegen_connection_dialog
    assert combo.currentData() == previous and settings.values == before
    assert dialog.isVisible() and dialog.windowModality() == Qt.WindowModality.NonModal
    assert "OpenHands" in dialog.message.text()
    assert "ChatGPT" in dialog.message.text() and "OpenCodex" in dialog.message.text()
    assert dialog.grab().save(str(tmp_path / "openhands-requirements.png"))
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible() and settings.values == before

    combo.setCurrentIndex(combo.findData("codegen"))
    assert tab._codegen_connection_dialog is dialog
    with qtbot.waitSignal(tab.llm_settings_requested):
        qtbot.mouseClick(dialog.configure_button, Qt.MouseButton.LeftButton)
    assert settings.values == before and not dialog.isVisible()

    combo.setCurrentIndex(combo.findData("codegen"))
    qtbot.mouseClick(dialog.codex_button, Qt.MouseButton.LeftButton)
    assert combo.currentData() == "codex_cli" and settings.values[key] == "codex_cli"
    assert settings.values["llm.roles.codegen.profile_id"] == ""
    assert not dialog.isVisible()


def test_configuring_local_model_allows_next_openhands_selection_without_restart(ide_tab):
    tab, settings = ide_tab
    combo = tab.code_mode_combo
    combo.setCurrentIndex(combo.findData("codegen"))
    tab._codegen_connection_dialog.reject()
    settings.values.update(settings_for("ollama_local", "ollama/test").values)
    combo.setCurrentIndex(combo.findData("codegen"))
    assert combo.currentData() == "codegen" and settings.values["code.mode"] == "codegen"
    assert not tab._codegen_connection_dialog.isVisible()


@pytest.mark.parametrize("locale,button_text", [("en_US", "Select Codex Desktop"), ("zh_CN", "选择 Codex Desktop")])
def test_connection_guidance_retranslates_without_changing_dialog_actions(qapp, qtbot, locale, button_text):
    from llm.ui.codegen_connection import CodegenConnectionDialog
    dialog = CodegenConnectionDialog()
    qtbot.addWidget(dialog)
    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
    qapp.installTranslator(translator)
    try:
        QCoreApplication.processEvents()
        assert dialog.codex_button.text() == button_text
        assert "ChatGPT" in dialog.message.text() and "Screph Code" in dialog.message.text()
        assert dialog.codex_button.objectName() == "selectCodexInstead"
    finally:
        qapp.removeTranslator(translator)
