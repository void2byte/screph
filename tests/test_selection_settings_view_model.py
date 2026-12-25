from settings_modules.tabs.selection_settings_view_model import (
    SelectionSettingsViewModel,
)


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


def test_selection_settings_view_model_loads_typed_values_and_exports_payload():
    manager = _FakeSettingsManager(
        {
            "selection.voice_annotation_autostart_enabled": False,
            "selection.voice_microphone_prewarm_mode": "unsupported_mode",
            "selection.min_width": "12",
            "selection.min_height": "14",
            "selection.link_min_sizes": False,
            "selection.darkening_factor": "0.35",
            "selection.style.fixed_thickness": False,
            "selection.style.default_width": "1.2",
            "selection.style.selected_width": "2.4",
            "selection.style.highlight_width": "3.6",
            "selection.style.edge_width": "1.8",
            "selection.style.dash_len_ratio": "4.0",
            "selection.style.dash_gap_ratio": "2.5",
            "selection.style.default_color": "#111111",
            "selection.style.selected_color": "#222222",
            "selection.style.highlight_color": "#333333",
            "selection.style.edge_color": "#444444",
            "selection.geometry.vertex_handle_size": "10",
            "selection.geometry.path_hit_width": "5.5",
            "selection.geometry.close_snap_radius": "9.0",
            "selection.geometry.cursor_guides_enabled": False,
            "selection.geometry.cursor_guides_cursor_mode": "coupled",
            "selection.geometry.cursor_guides_horizontal": True,
            "selection.geometry.cursor_guides_vertical": False,
            "selection.geometry.cursor_guides_color": "#123456",
            "selection.geometry.cursor_guides_width": "2.5",
            "selection.geometry.cursor_guides_opacity_percent": "40",
            "selection.geometry.cursor_guides_dashed": False,
            "selection.geometry.auto_pan_enabled": False,
            "selection.geometry.auto_pan_speed_percent": "175",
        }
    )

    view_model = SelectionSettingsViewModel.load(manager)
    payload = view_model.to_settings_dict()

    assert view_model.min_width == 12
    assert view_model.darkening_factor == 0.35
    assert view_model.default_width == 1.2
    assert view_model.vertex_handle_size == 10
    assert payload["selector"]["canvas"]["cursor_hints_enabled"] is True
    assert "auto_start_screen_selectors" not in payload["selection"]
    assert payload["selection"]["voice_annotation_autostart_enabled"] is False
    assert (
        payload["selection"]["voice_microphone_prewarm_mode"]
        == "disabled"
    )
    assert payload["selection"]["style"]["edge_color"] == "#444444"
    assert payload["selection"]["geometry"]["cursor_guides_enabled"] is False
    assert (
        payload["selection"]["geometry"]["cursor_guides_cursor_mode"]
        == "coupled"
    )
    assert payload["selection"]["geometry"]["cursor_guides_vertical"] is False
    assert payload["selection"]["geometry"]["cursor_guides_color"] == "#123456"
    assert payload["selection"]["geometry"]["cursor_guides_width"] == 2.5
    assert (
        payload["selection"]["geometry"]["cursor_guides_opacity_percent"]
        == 40
    )
    assert payload["selection"]["geometry"]["auto_pan_enabled"] is False
    assert payload["selection"]["geometry"]["auto_pan_speed_percent"] == 175
    assert manager.calls[0] == (
        "selector.canvas.cursor_hints_enabled",
        True,
        bool,
    )
    assert manager.calls[1] == (
        "selection.voice_annotation_autostart_enabled",
        True,
        bool,
    )
