"""Canvas palette settings use the live selector owners."""

from types import SimpleNamespace

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from screen_selector.selector.ui.canvas.settings_access import (
    geometry_settings_for_controller,
)
from screen_selector.selector.ui.tools.panel_components.palette_settings import (
    AUTO_PAN,
    CURSOR_GUIDES,
    MAGNIFIER,
    NAVIGATOR,
    VOICE_AUTOSTART,
    CanvasPaletteSettingsAdapter,
)
from screen_selector.voice_annotation_settings import (
    VOICE_ANNOTATION_AUTOSTART_SETTING_KEY,
    voice_annotation_autostart_enabled,
)
from test_selector_tools_panel import ToolsPanel


class _Settings:
    def __init__(self):
        self.values = {
            VOICE_ANNOTATION_AUTOSTART_SETTING_KEY: False,
            "selection.geometry.auto_pan_enabled": False,
            "selection.geometry.cursor_guides_enabled": False,
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


class _Navigator:
    def __init__(self):
        self.enabled = False

    def set_enabled(self, enabled):
        self.enabled = enabled

    def is_enabled(self):
        return self.enabled


class _UIManager:
    def __init__(self):
        self.visible = False

    def toggle_magnifier(self, enabled):
        self.visible = enabled

    def is_magnifier_visible(self):
        return self.visible


def _host(settings):
    canvas = SimpleNamespace(image_source=object(), update_count=0)

    def update_view():
        canvas.update_count += 1

    canvas.update_view = update_view
    host = SimpleNamespace(
        settings_manager=settings,
        canvas_controller=canvas,
        image_inspection_panel=object(),
        navigator_controller=_Navigator(),
        ui_manager=_UIManager(),
    )
    canvas.main_window_logic = host
    return host


def test_palette_spoiler_applies_grouped_canvas_settings_live(qtbot):
    settings = _Settings()
    host = _host(settings)
    panel = ToolsPanel(settings_manager=settings)
    panel.canvas_palette_settings_adapter = CanvasPaletteSettingsAdapter(host)
    qtbot.addWidget(panel)
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    palette.popup(QPoint(20, 20))
    spoiler = palette.settings_spoiler
    assert spoiler is not None
    assert not spoiler.body.isVisible()
    assert set(spoiler.groups) == {"voice", "navigation", "display"}
    assert set(spoiler.checks) == {
        VOICE_AUTOSTART,
        AUTO_PAN,
        NAVIGATOR,
        CURSOR_GUIDES,
        MAGNIFIER,
    }

    qtbot.mouseClick(spoiler.toggle_button, Qt.MouseButton.LeftButton)
    assert spoiler.body.isVisible()
    assert palette.isVisible()
    assert palette.rect().contains(palette._body.geometry())
    assert spoiler.toggle_button.toolTip()
    for key in (NAVIGATOR, VOICE_AUTOSTART, AUTO_PAN, CURSOR_GUIDES, MAGNIFIER):
        check = spoiler.checks[key]
        assert check.isVisible(), key
        assert check.isEnabled()
        assert check.toolTip()
        assert check.accessibleDescription() == check.toolTip()
        assert palette.actionGeometry(palette._widget_action).contains(
            check.mapTo(palette, QPoint(12, check.height() // 2))
        ), key
        qtbot.mouseClick(
            check,
            Qt.MouseButton.LeftButton,
            pos=QPoint(12, check.height() // 2),
        )
        assert palette.isVisible(), key

    assert voice_annotation_autostart_enabled(settings)
    geometry = geometry_settings_for_controller(host.canvas_controller)
    assert geometry.auto_pan_enabled()
    assert geometry.cursor_guides_enabled()
    assert host.canvas_controller.update_count == 1
    assert host.navigator_controller.is_enabled()
    assert host.ui_manager.is_magnifier_visible()
    expanded_height = palette.height()
    spoiler.toggle_button.click()
    assert not spoiler.body.isVisible()
    assert palette.height() < expanded_height
    palette.close()


def test_palette_spoiler_resyncs_and_disables_unavailable_magnifier(qtbot):
    settings = _Settings()
    host = _host(settings)
    host.canvas_controller.image_source = None
    panel = ToolsPanel(settings_manager=settings)
    panel.canvas_palette_settings_adapter = CanvasPaletteSettingsAdapter(host)
    qtbot.addWidget(panel)
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    spoiler = palette.settings_spoiler
    assert spoiler is not None
    assert not spoiler.checks[MAGNIFIER].isEnabled()
    assert not spoiler.checks[VOICE_AUTOSTART].isChecked()

    settings.set_setting(VOICE_ANNOTATION_AUTOSTART_SETTING_KEY, True)
    host.canvas_controller.image_source = object()
    spoiler.toggle_button.setChecked(True)
    assert spoiler.checks[VOICE_AUTOSTART].isChecked()
    assert spoiler.checks[MAGNIFIER].isEnabled()


def test_palette_spoiler_repositions_after_expanding_near_screen_edge(qtbot):
    settings = _Settings()
    panel = ToolsPanel(settings_manager=settings)
    panel.canvas_palette_settings_adapter = CanvasPaletteSettingsAdapter(
        _host(settings)
    )
    qtbot.addWidget(panel)
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    available = QApplication.primaryScreen().availableGeometry()
    palette.popup(QPoint(available.left() + 20, available.bottom() - 4))
    qtbot.waitUntil(palette.isVisible)
    spoiler = palette.settings_spoiler
    assert spoiler is not None

    spoiler.toggle_button.click()

    assert spoiler.body.isVisible()
    assert available.contains(palette.geometry())
    assert palette.rect().contains(palette._body.geometry())
    palette.close()


def test_palette_spoiler_reverts_failed_setting_write(qtbot):
    class RejectingSettings(_Settings):
        def set_setting(self, key, value):
            if key == VOICE_ANNOTATION_AUTOSTART_SETTING_KEY:
                return False
            return super().set_setting(key, value)

    settings = RejectingSettings()
    panel = ToolsPanel(settings_manager=settings)
    panel.canvas_palette_settings_adapter = CanvasPaletteSettingsAdapter(
        _host(settings)
    )
    qtbot.addWidget(panel)
    palette = panel.create_canvas_tool_palette()
    qtbot.addWidget(palette)
    palette.popup(QPoint(20, 20))
    spoiler = palette.settings_spoiler
    assert spoiler is not None
    spoiler.toggle_button.click()
    voice = spoiler.checks[VOICE_AUTOSTART]

    voice.click()

    assert not voice.isChecked()
    assert spoiler.error_label.isVisible()
    assert palette.rect().contains(palette._body.geometry())
    palette.close()
