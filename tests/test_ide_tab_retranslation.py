from PySide6.QtCore import QCoreApplication, QEvent, Signal
from PySide6.QtWidgets import QWidget

from tests.settings_test_double import MutableSettingsTestDouble


class _Settings(MutableSettingsTestDouble):
    def get_setting(self, key, default=None, expected_type=None):
        return getattr(self, "values", {}).get(key, default)


class _ConnectionCard(QWidget):
    connection_changed = Signal()
    source_selected = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)

    def retranslate_ui(self):
        pass


def test_language_change_updates_codex_and_handoff_controls(qtbot, monkeypatch):
    from gui.ide_interaction_tab import IdeInteractionTab
    from i18n import translation_manager

    monkeypatch.setattr(translation_manager, "_translation_manager", None)

    # Account discovery has its own tests; this test only owns the settings UI.
    monkeypatch.setattr(
        "llm.ui.codex_connection.CodexConnectionCard",
        _ConnectionCard,
    )
    tab = IdeInteractionTab(settings_manager=_Settings())
    qtbot.addWidget(tab)
    monkeypatch.setattr(tab, "tr", lambda source: "translated: " + source)

    QCoreApplication.sendEvent(tab, QEvent(QEvent.Type.LanguageChange))

    for widget in (
        tab.codex_cli_open_button,
        tab.codex_cli_resume_button,
        tab.projection_strategy_label,
        tab.project_file_policy_label,
        tab.ask_project_file_policy_checkbox,
        tab.retention_settled_days_label,
        tab.retention_background_checkbox,
        tab.retention_cleanup_button,
    ):
        assert widget.text().startswith("translated: ")
    tab.translation_manager.cleanup()
