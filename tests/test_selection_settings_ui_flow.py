from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from gui.main_window import MainWindow
from settings_modules.selector_settings_dialog import SelectorSettingsDialog
from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab


_APP = QApplication.instance() or QApplication([])


class _SettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


def test_selection_settings_quarantines_legacy_microphone_prewarm_values():
    tab = SelectionSettingsTab(
        _SettingsManager({"selection.voice_microphone_prewarm_mode": "selection_start"})
    )

    assert tab.microphone_prewarm_combo.count() == 1
    assert tab.microphone_prewarm_combo.currentData() == "disabled"
    assert tab.microphone_prewarm_hint.textFormat() == Qt.TextFormat.PlainText
    assert "только во время голосовой сессии" in tab.microphone_prewarm_hint.text()

    assert (
        tab.get_settings()["selection"]["voice_microphone_prewarm_mode"]
        == "disabled"
    )

    tab.deleteLater()


def test_selection_settings_controls_canvas_voice_annotation_autostart():
    tab = SelectionSettingsTab(
        _SettingsManager(
            {"selection.voice_annotation_autostart_enabled": False}
        )
    )

    assert not tab.voice_annotation_autostart_checkbox.isChecked()
    assert "Ручной запуск" in tab.voice_annotation_autostart_checkbox.toolTip()
    assert (
        tab.get_settings()["selection"][
            "voice_annotation_autostart_enabled"
        ]
        is False
    )

    tab.deleteLater()


def test_selection_settings_exposes_cursor_guide_controls_and_payload():
    tab = SelectionSettingsTab(
        _SettingsManager(
            {
                "selection.geometry.cursor_guides_enabled": True,
                "selection.geometry.cursor_guides_cursor_mode": "coupled",
                "selection.geometry.cursor_guides_color": "#123456",
                "selection.geometry.cursor_guides_width": 2.5,
                "selection.geometry.cursor_guides_opacity_percent": 40,
            }
        )
    )

    assert tab.cursor_guides_group.title() == "Направляющие курсора"
    assert tab.cursor_guides_enabled_checkbox.isChecked()
    assert tab.cursor_guides_cursor_mode_combo.currentData() == "coupled"
    assert tab.cursor_guides_horizontal_checkbox.isChecked()
    assert tab.cursor_guides_vertical_checkbox.isChecked()

    geometry = tab.get_settings()["selection"]["geometry"]
    assert geometry["cursor_guides_cursor_mode"] == "coupled"
    assert geometry["cursor_guides_color"] == "#123456"
    assert geometry["cursor_guides_width"] == 2.5
    assert geometry["cursor_guides_opacity_percent"] == 40

    tab.cursor_guides_enabled_checkbox.setChecked(False)
    assert not tab.cursor_guides_width_spin.isEnabled()
    assert not tab.cursor_guides_color_btn.isEnabled()
    assert not tab.cursor_guides_cursor_mode_combo.isEnabled()
    tab.deleteLater()


def test_selection_microphone_strategy_is_applied_to_active_selector():
    applied = []
    dialog = SimpleNamespace(
        active_element_selector=SimpleNamespace(
            canvas_view=object(),
            voice_annotation_handler=SimpleNamespace(
                apply_microphone_prewarm_mode=applied.append
            ),
        ),
        tr=lambda text: text,
    )

    SelectorSettingsDialog._apply_settings_to_active_dialog(
        dialog,
        {
            "selection": {
                "voice_microphone_prewarm_mode": "voice_ui_requested"
            }
        },
    )

    assert applied == ["voice_ui_requested"]


def test_selection_geometry_changes_refresh_active_canvas_immediately():
    updates = []
    dialog = SimpleNamespace(
        active_element_selector=SimpleNamespace(
            canvas_view=object(),
            canvas_controller=SimpleNamespace(update_view=lambda: updates.append(True)),
        ),
        tr=lambda text: text,
    )

    SelectorSettingsDialog._apply_settings_to_active_dialog(
        dialog,
        {"selection": {"geometry": {"cursor_guides_enabled": False}}},
    )

    assert updates == [True]


def test_magnifier_settings_use_current_selector_apply_boundary():
    applied = []
    dialog = SimpleNamespace(
        active_element_selector=SimpleNamespace(
            apply_magnifier_settings=applied.append,
        ),
        tr=lambda text: text,
    )
    payload = {
        "enabled": True,
        "relative_zoom": 3.0,
        "static_zoom_enabled": True,
        "static_zoom_factor": 7.5,
    }

    SelectorSettingsDialog._apply_settings_to_active_dialog(
        dialog,
        {"magnifier": payload},
    )

    assert applied == [payload]


def test_main_settings_apply_magnifier_settings_to_open_selector():
    applied = []
    committed = []
    payload = {
        "enabled": True,
        "relative_zoom": 2.75,
        "static_zoom_enabled": False,
        "static_zoom_factor": 8.0,
    }
    window = SimpleNamespace(
        settings_committed=SimpleNamespace(emit=committed.append),
        active_element_selector_provider=lambda: SimpleNamespace(
            apply_magnifier_settings=applied.append
        ),
    )

    MainWindow._on_selector_settings_committed(
        window,
        {"magnifier": payload},
    )

    assert committed == [{"magnifier": payload}]
    assert applied == [payload]
