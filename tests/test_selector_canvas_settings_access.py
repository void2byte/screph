from pathlib import Path

from screen_selector.selector.ui.canvas.settings_access import (
    GeometrySettingsAccessor,
)
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


def test_selector_canvas_settings_accessor_loads_typed_values():
    accessor = GeometrySettingsAccessor(
        _FakeSettingsManager(
            {
                "selection.geometry.vertex_handle_size": "11",
                "selection.geometry.path_hit_width": "4.5",
                "selection.geometry.close_snap_radius": "14.0",
                "selection.geometry.auto_pan_enabled": False,
                "selection.geometry.auto_pan_speed_percent": "175",
                "selection.geometry.cursor_guides_enabled": False,
                "selection.geometry.cursor_guides_cursor_mode": "coupled",
                "selection.geometry.cursor_guides_horizontal": True,
                "selection.geometry.cursor_guides_vertical": False,
                "selection.geometry.cursor_guides_color": "#123456",
                "selection.geometry.cursor_guides_width": "2.5",
                "selection.geometry.cursor_guides_opacity_percent": "40",
                "selection.geometry.cursor_guides_dashed": False,
                "selection.edges.focus_mode": True,
                "selection.min_width": "12",
                "selection.min_height": "9",
            }
        )
    )

    assert accessor.get_handle_size() == 11.0
    assert accessor.get_path_hit_width() == 4.5
    assert accessor.get_close_snap_radius() == 14.0
    assert accessor.auto_pan_enabled() is False
    assert accessor.auto_pan_speed_percent() == 175
    assert accessor.auto_pan_speed_factor() == 1.75
    assert accessor.cursor_guides_enabled() is False
    assert accessor.cursor_guides_cursor_mode() == "coupled"
    assert accessor.cursor_guides_horizontal_enabled() is True
    assert accessor.cursor_guides_vertical_enabled() is False
    assert accessor.cursor_guides_color() == "#123456"
    assert accessor.cursor_guides_width() == 2.5
    assert accessor.cursor_guides_opacity_percent() == 40
    assert accessor.cursor_guides_dashed() is False
    assert accessor.edge_focus_enabled() is True
    assert accessor.get_min_size() == (12, 9)


def test_selector_canvas_settings_accessor_reports_fallback_issue_once():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    accessor = GeometrySettingsAccessor(
        _BrokenSettingsManager(),
        context="unit selector canvas",
    )

    assert accessor.get_handle_size() == 8.0
    assert accessor.get_handle_size() == 8.0

    issues = [
        issue
        for issue in reporter.issues()
        if issue.key == "selection.geometry.vertex_handle_size"
    ]
    assert len(issues) == 1
    assert issues[0].reason == "default_fallback"


def test_selector_canvas_runtime_helpers_use_settings_access_boundary():
    paths = [
        Path("screen_selector/selector/ui/canvas/rendering/projection_builder.py"),
        Path("screen_selector/selector/ui/canvas/elements/interaction_flow.py"),
        Path("screen_selector/selector/ui/canvas/elements/settings_adapter.py"),
    ]

    for path in paths:
        source = path.read_text(encoding="utf-8")
        assert "get_setting(" not in source
        assert "set_setting(" not in source
