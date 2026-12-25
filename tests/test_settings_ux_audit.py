"""Focused interaction checks for settings UI audit findings."""

from pathlib import Path

from PySide6.QtCore import QTranslator
from PySide6.QtGui import QAccessible

from settings_modules.tabs.ui_settings_tab import UISettingsTab


class Settings:
    def get_setting(self, key, default=None, expected_type=None):
        return default


def test_ui_settings_live_language_change(qtbot, qapp):
    tab = UISettingsTab(Settings())
    qtbot.addWidget(tab)
    tab.show()
    changes = []
    tab.settings_changed.connect(changes.append)
    before = tab.get_settings()
    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n/en_US_auto.qm"))
    qapp.installTranslator(translator)
    try:
        qtbot.waitUntil(lambda: tab.magnifier_relative_zoom_label.text() == "Relative zoom:")
        assert tab.color_button.accessibleName() == tab.tr("Выбрать цвет выделения")
        assert tab.get_settings() == before
        assert changes == []
    finally:
        qapp.removeTranslator(translator)
    qtbot.waitUntil(lambda: tab.magnifier_relative_zoom_label.text() == "Относительный зум:")
    assert tab.get_settings() == before
    assert changes == []


def test_ui_settings_color_button_has_accessible_name(qtbot):
    tab = UISettingsTab(Settings())
    qtbot.addWidget(tab)
    interface = QAccessible.queryAccessibleInterface(tab.color_button)
    assert interface.text(QAccessible.Text.Name) == tab.tr("Выбрать цвет выделения")
