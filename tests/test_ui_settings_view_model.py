from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QTranslator
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.canvas_zoom import CANVAS_ZOOM
from screen_selector.selector.ui.shell.main_window_setup import (
    _magnifier_zoom_settings,
)
from settings_modules.tabs.ui_settings_tab import UISettingsTab
from settings_modules.tabs.ui_settings_view_model import UiSettingsViewModel


class _FakeSettingsManager:
    def __init__(self, values):
        self.values = dict(values)
        self.calls = []

    def get_setting(self, key, default=None, expected_type=None):
        self.calls.append((key, default, expected_type))
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_ui_settings_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "ui.highlight_color": "#112233",
            "ui.selection_border_width": "4",
            "ui.auto_save_path": "C:/Screens",
            "ui.remember_last_save_location": False,
            "magnifier.enabled": True,
            "magnifier.relative_zoom": "3.5",
            "magnifier.static_zoom_enabled": True,
            "magnifier.static_zoom_factor": "6.5",
        }
    )

    view_model = UiSettingsViewModel.load(manager)

    assert view_model.highlight_color == "#112233"
    assert view_model.selection_border_width == 4
    assert view_model.auto_save_path == "C:/Screens"
    assert view_model.remember_last_save_location is False
    assert view_model.magnifier_enabled is True
    assert view_model.magnifier_relative_zoom == 3.5
    assert view_model.magnifier_static_zoom_enabled is True
    assert view_model.magnifier_static_zoom_factor == 6.5
    assert view_model.to_settings_dict() == {
        "ui": {
            "highlight_color": "#112233",
            "selection_border_width": 4,
            "auto_save_path": "C:/Screens",
            "remember_last_save_location": False,
        },
        "magnifier": {
            "enabled": True,
            "relative_zoom": 3.5,
            "static_zoom_enabled": True,
            "static_zoom_factor": 6.5,
        },
    }
    assert manager.calls[0] == ("ui.highlight_color", "#FF0000", str)


def test_ui_settings_tab_switches_between_relative_and_static_zoom(qtbot):
    tab = UISettingsTab(_FakeSettingsManager({}))
    qtbot.addWidget(tab)

    assert tab.magnifier_relative_zoom_spin.objectName() == (
        "selectorMagnifierRelativeZoomSpin"
    )
    assert tab.magnifier_static_zoom_check.objectName() == (
        "selectorMagnifierStaticZoomEnabledCheck"
    )
    assert tab.magnifier_static_zoom_spin.objectName() == (
        "selectorMagnifierStaticZoomSpin"
    )
    assert tab.magnifier_static_zoom_spin.maximum() == CANVAS_ZOOM.maximum
    assert tab.magnifier_relative_zoom_spin.isEnabled() is True
    assert tab.magnifier_static_zoom_spin.isEnabled() is False

    tab.magnifier_static_zoom_check.setChecked(True)

    assert tab.magnifier_relative_zoom_spin.isEnabled() is False
    assert tab.magnifier_static_zoom_spin.isEnabled() is True


def test_ui_settings_tab_retranslates_new_magnifier_controls(qtbot):
    app = QApplication.instance()
    translator = QTranslator()
    assert translator.load(str(_PROJECT_ROOT / "i18n" / "en_US_auto.qm"))
    app.installTranslator(translator)
    try:
        tab = UISettingsTab(_FakeSettingsManager({}))
        qtbot.addWidget(tab)
        tab.retranslate_ui()

        assert tab.magnifier_relative_zoom_label.text() == "Relative zoom:"
        assert tab.magnifier_static_zoom_check.text() == "Use static zoom"
        assert tab.magnifier_static_zoom_label.text() == "Static zoom:"
        # Catalog updates are a separate translation task; new source text must
        # still use this widget's translation context after a language change.
        assert tab.magnifier_relative_zoom_spin.toolTip() == tab.tr(
            "Увеличение относительно текущего масштаба Canvas. "
            "В режиме «Детали» значение 4× делает пиксели в лупе "
            "вчетверо крупнее, в том числе при максимальном зуме Canvas."
        )
    finally:
        app.removeTranslator(translator)


def test_selector_startup_reads_typed_magnifier_zoom_settings():
    settings = _magnifier_zoom_settings(
        SimpleNamespace(
            settings_manager=_FakeSettingsManager(
                {
                    "magnifier.relative_zoom": 2.5,
                    "magnifier.static_zoom_enabled": True,
                    "magnifier.static_zoom_factor": 7.0,
                }
            )
        )
    )

    assert settings.relative_zoom == 2.5
    assert settings.static_zoom_enabled is True
    assert settings.static_zoom_factor == 7.0
