from PySide6.QtWidgets import QApplication

from gui import cv_settings_tab as cv_tab_module
from i18n.translation_manager import get_translation_manager


_APP = QApplication.instance() or QApplication([])


class _SettingsManagerStub:
    def get_setting(self, _key, default=None, expected_type=None):
        return default

    def set_setting(self, _key, _value):
        return True


def test_cv_settings_tab_collapses_prompt_editor_by_default(monkeypatch):
    monkeypatch.setattr(cv_tab_module, "_load_cv_subtab_class", lambda *_args: None)
    monkeypatch.setattr(cv_tab_module.CVSettingsTab, "_load_settings", lambda self: None)
    settings = _SettingsManagerStub()
    get_translation_manager(settings)

    tab = cv_tab_module.CVSettingsTab(settings)

    assert tab._prompts_section.is_expanded() is False
    assert tab._prompts_section._container.isHidden() is True

    tab._prompts_section.set_expanded(True)

    assert tab._prompts_section._container.isHidden() is False
    assert (
        tab._prompts_section._toggle_btn._arrow.arrowType()
        == cv_tab_module.Qt.ArrowType.DownArrow
    )
