"""The shared interaction preference has one persisted, live settings source."""

import pytest
from PySide6.QtCore import Qt

from settings_core import SettingsScope, SettingsValidationError
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_registry import build_settings_registry
from ui_common.interaction_policy import is_simplified_mode


def test_simplified_mode_provider_default_validation_and_round_trip(tmp_path):
    spec = build_settings_registry().get("general.simplified_mode")
    assert spec.owner == "gui"
    assert spec.scope == SettingsScope.USER
    assert spec.default is False
    with pytest.raises(SettingsValidationError):
        spec.validate("unsupported-mode")

    path = str(tmp_path / "settings.json")
    manager = SettingsManager(path)
    assert is_simplified_mode(manager) is False
    assert manager.set_setting("general.simplified_mode", True)
    assert is_simplified_mode(manager) is True
    reloaded = SettingsManager(path)
    assert is_simplified_mode(reloaded) is True
    assert reloaded.reset_to_defaults()
    assert is_simplified_mode(reloaded) is False


def test_application_policy_reads_current_host_and_injection_wins(qapp, tmp_path, monkeypatch):
    assert is_simplified_mode(object()) is False
    host = SettingsManager(str(tmp_path / "host.json"))
    other = SettingsManager(str(tmp_path / "other.json"))
    monkeypatch.setattr(qapp, "_screph_settings_manager", host, raising=False)
    assert is_simplified_mode() is False
    host.set_setting("general.simplified_mode", True)
    assert is_simplified_mode() is True
    assert is_simplified_mode(other) is False
    host.set_setting("general.simplified_mode", False)
    assert is_simplified_mode() is False
    monkeypatch.delattr(qapp, "_screph_settings_manager")
    assert is_simplified_mode() is False


def test_general_checkbox_applies_live_and_projection_does_not_write(qtbot, tmp_path, monkeypatch):
    from gui.agent_settings_bindings.application import GeneralBinding
    from gui.settings_tab import SettingsTab
    from i18n.translation_manager import TranslationManager

    manager = SettingsManager(str(tmp_path / "settings.json"))
    translation = TranslationManager(manager)
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda *_args: translation)
    monkeypatch.setattr("gui.settings_tab.get_translation_manager", lambda *_args: translation)
    page = SettingsTab(manager)
    qtbot.addWidget(page)
    page.show()
    checkbox = page.simplified_mode_checkbox
    assert checkbox.objectName() == "general_simplified_mode"
    assert not checkbox.isChecked()
    try:
        with qtbot.waitSignal(page.simplified_mode_changed) as signal:
            qtbot.keyClick(checkbox, Qt.Key.Key_Space)
        assert signal.args == [True]
        assert is_simplified_mode(manager) is True
        qtbot.keyClick(checkbox, Qt.Key.Key_Space)
        assert is_simplified_mode(manager) is False

        binding = GeneralBinding(page)
        assert binding.target("general.simplified_mode") is checkbox
        manager.set_setting("general.simplified_mode", True)
        writes = []
        monkeypatch.setattr(manager, "set_setting", lambda *args: writes.append(args))
        with qtbot.waitSignal(page.simplified_mode_changed) as signal:
            binding.sync({"general.simplified_mode": True})
        assert signal.args == [True]
        assert checkbox.isChecked()
        assert binding.values()["general.simplified_mode"] is True
        page.retranslate_ui()
        assert checkbox.isChecked()
        assert writes == []

        info = page.simplified_mode_info
        assert info.objectName() == "generalSimplifiedModeInfo"
        assert info.accessibleName()
        assert checkbox.toolTip() == ""
        assert info.parentWidget() is checkbox.parentWidget()
        info.click()
        assert info.popup.isVisible()
        assert checkbox.isVisibleTo(page)
        assert "Ручная настройка" in info.popup.browser.toPlainText()
        monkeypatch.setattr(page, "tr", lambda text: "translated: " + text)
        page.retranslate_ui()
        assert info.popup.isVisible()
        assert info.popup.browser.toPlainText().startswith("translated: ")
        assert checkbox.isChecked()
        assert writes == []
        info.popup.hide()
    finally:
        translation.cleanup()
