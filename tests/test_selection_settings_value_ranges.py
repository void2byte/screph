from dataclasses import replace

import pytest
from PySide6.QtWidgets import QWidget, QVBoxLayout

from gui.cv_settings_tab import CVSettingsTab
from screen_selector.cv.settings_schema import get_cv_provider
from screen_selector.settings_schema import get_screen_selector_provider
from settings_core.stores import get_nested
from settings_modules.tabs.selection_settings_tab import SelectionSettingsTab
from settings_modules.tabs.selection_settings_view_model import SelectionSettingsViewModel


class _SettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value


@pytest.mark.parametrize(
    "values",
    [
        {
            "selection.min_width": 250,
            "selection.min_height": 180,
            "selection.geometry.vertex_handle_size": 48,
            "selection.geometry.path_hit_width": 25.125,
            "selection.geometry.close_snap_radius": 75.125,
            "selection.style.default_width": 12.125,
            "selection.style.selected_width": 13.125,
            "selection.style.highlight_width": 14.125,
            "selection.style.edge_width": 15.125,
        },
        {
            "selection.geometry.vertex_handle_size": 1,
            "selection.geometry.path_hit_width": 0.0,
            "selection.style.default_width": 0.0,
            "selection.style.selected_width": 0.125,
            "selection.style.highlight_width": 0.25,
            "selection.style.edge_width": 0.375,
        },
    ],
)
def test_selection_draft_preserves_owner_valid_numbers(qtbot, values):
    specs = {spec.key: spec for spec in get_screen_selector_provider().specs}
    for key, value in values.items():
        assert specs[key].validate(value) == value

    tab = SelectionSettingsTab(_SettingsManager(values))
    qtbot.addWidget(tab)
    # An unrelated preference must not rewrite numbers at the widget's limits
    # or display precision.
    tab.fixed_thickness_checkbox.toggle()
    payload = tab.get_settings()
    for key, value in values.items():
        assert get_nested(payload, key) == value


def test_selection_numeric_edits_replace_precise_loaded_value(qtbot):
    exact = 0.12345678901234567
    tab = SelectionSettingsTab(
        _SettingsManager(
            {
                "selection.style.default_width": exact,
                "selection.darkening_factor": exact,
                "selection.geometry.cursor_guides_width": 0.5123456789012345,
            }
        )
    )
    qtbot.addWidget(tab)
    tab.fixed_thickness_checkbox.toggle()
    assert tab.get_settings()["selection"]["style"]["default_width"] == exact
    assert tab.get_settings()["selection"]["darkening_factor"] == exact
    assert (
        tab.get_settings()["selection"]["geometry"]["cursor_guides_width"]
        == 0.5123456789012345
    )

    tab.default_width_spin.setValue(0.25)
    tab.darkening_slider.setValue(25)
    assert tab.get_settings()["selection"]["style"]["default_width"] == 0.25
    assert tab.get_settings()["selection"]["darkening_factor"] == 0.25
    assert tab.default_width_spin.sizeHint().width() < 250
    tab.default_width_spin.setValue(0.12)
    assert tab.get_settings()["selection"]["style"]["default_width"] == 0.12


def test_selection_reload_atomically_replaces_numeric_draft(qtbot):
    tab = SelectionSettingsTab(_SettingsManager())
    qtbot.addWidget(tab)
    emitted = []
    tab.settings_changed.connect(emitted.append)
    precise = 0.23456789012345678
    tab._apply_view_model(
        replace(
            SelectionSettingsViewModel(),
            min_width=250,
            min_height=180,
            default_width=precise,
        )
    )
    assert emitted == []
    assert tab.min_width_spin.value() == 250
    assert tab.min_height_spin.value() == 180
    tab.fixed_thickness_checkbox.toggle()
    assert emitted[-1]["selection"]["style"]["default_width"] == precise


@pytest.mark.parametrize("value", [64, 96, 1200, 4000])
def test_cv_preview_control_accepts_owner_valid_sizes(qtbot, value):
    spec = next(
        spec for spec in get_cv_provider().specs
        if spec.key == "cv.panel.preview_max_size"
    )
    assert spec.validate(value) == value
    host = QWidget()
    qtbot.addWidget(host)
    host.content_layout = QVBoxLayout(host)
    CVSettingsTab._create_display_group(host)
    host.cv_preview_size_spin.setValue(value)
    assert host.cv_preview_size_spin.value() == value
