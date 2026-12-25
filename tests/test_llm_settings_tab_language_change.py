from PySide6.QtWidgets import QApplication

from gui.llm_settings_tab import LLMSettingsTab
from settings_modules.settings_manager import SettingsManager

_APP = QApplication.instance() or QApplication([])


def test_llm_settings_tab_retranslate_keeps_mode_without_saving(monkeypatch):
    tab = LLMSettingsTab(settings_manager=SettingsManager.instance())
    save_calls = []

    tab._loading = True
    try:
        tab.mode_combo.setCurrentIndex(tab.mode_combo.findData("llm_only"))
    finally:
        tab._loading = False

    monkeypatch.setattr(tab, "save_settings", lambda: save_calls.append("save"))

    tab.retranslate_ui()
    tab.retranslate_ui()

    assert tab.mode_combo.currentData() == "llm_only"
    assert save_calls == []
    assert tab.providers_group.title() == "Подключения к моделям"
    assert tab.common_model_group.title() == "Модель для всех задач"
    assert tab.task_models_group.title() == "Отдельные модели по задачам"
    assert tab.profile_group.title() == "Профили подключения LiteLLM"
