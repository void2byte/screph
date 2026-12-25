"""Presentation preferences survive recreation without changing project owners."""
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QWidget

from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
from screen_selector.cv.timeline.integration.factory import TimelineImplementationFactory
from screen_selector.cv.timeline.integration.host_context import TimelineHostContext
from screen_selector.cv.timeline.settings import load_timeline_settings_strict, timeline_settings_path
from screen_selector.selector.ui.info_panel.views.main_info_panel_view import MainInfoPanelView
from screen_selector.settings_schema import GRAPH_DETAIL_DEFAULTS, get_screen_selector_provider
from settings_core import SettingsScope
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def isolated_preferences(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    return tmp_path / "settings.json"


def test_graph_details_restore_after_detached_window_and_fresh_settings(qtbot, isolated_preferences):
    settings = SettingsManager(str(isolated_preferences))
    owner = SimpleNamespace(settings_manager=settings, mark_dirty=Mock(), autosave=Mock())
    panel = MainInfoPanelView(SimpleNamespace(main_window=owner))
    qtbot.addWidget(panel)
    graph = panel.element_graph
    assert {key: button.isChecked() for key, button in graph.detail_buttons.items()} == GRAPH_DETAIL_DEFAULTS
    panel.show()
    graph.window_button.click()
    assert graph.parentWidget() is panel.graph_window
    for button in graph.detail_buttons.values():
        button.click()
    assert all(graph.graph_view._detail_options.values())
    panel.graph_window.close()
    assert panel.element_graph is graph and graph.parentWidget() is panel.graph_block
    # Reverting one preference persists that field and leaves the other three.
    graph.detail_buttons["coordinates"].click()
    expected = {key: key != "coordinates" for key in GRAPH_DETAIL_DEFAULTS}
    fresh_settings = SettingsManager(str(isolated_preferences))
    replacement = MainInfoPanelView(SimpleNamespace(main_window=SimpleNamespace(settings_manager=fresh_settings)))
    qtbot.addWidget(replacement)
    assert {key: button.isChecked() for key, button in replacement.element_graph.detail_buttons.items()} == expected
    assert replacement.element_graph.graph_view._detail_options == expected
    owner.mark_dirty.assert_not_called()
    owner.autosave.assert_not_called()


def test_graph_detail_keys_have_user_schema_and_pristine_defaults():
    specs = {spec.key: spec for spec in get_screen_selector_provider().specs}
    for key, default in GRAPH_DETAIL_DEFAULTS.items():
        spec = specs["selector.graph_details." + key]
        assert spec.scope == SettingsScope.USER
        assert spec.value_type is bool and spec.default is default


def _timeline(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    context = TimelineHostContext("capture", "screen", host, None, None, None)
    adapter = TimelineImplementationFactory().create_capture_timeline(host, context)
    adapter.bind()
    return host, adapter, adapter.widget()


@pytest.mark.parametrize("mode", ["compact", "on_hover", "expanded"])
def test_timeline_mode_restores_through_real_factory_and_capture_density(qtbot, isolated_preferences, mode):
    host, adapter, widget = _timeline(qtbot)
    try:
        assert widget.presentation_controller.settings.presentation_mode == "expanded"
        assert not widget._compact_mode and not widget._hover_expansion.enabled
        assert not timeline_settings_path().exists()  # Startup never writes preferences.
        before = asdict(widget._state)
        modes = widget.header_bar.presentation_toolbar.presentation_mode_actions
        # Make expanded a real user change too, rather than selecting its default.
        modes["compact"].trigger()
        modes[mode].trigger()
        assert load_timeline_settings_strict().presentation_mode == mode
        assert asdict(widget._state) == before
    finally:
        adapter.cleanup()
    fresh_host, fresh_adapter, fresh = _timeline(qtbot)
    try:
        manager = UIComponentsManager(fresh_host, None)
        manager.capture_bar = fresh
        # Capture's surrounding density must not overwrite timeline disclosure.
        for compact in (False, True):
            manager.set_compact_mode(compact)
            assert fresh._compact_mode is (mode != "expanded")
            assert fresh._hover_expansion.enabled is (mode == "on_hover")
            assert fresh._hover_expanded is (mode == "expanded")
            assert fresh.header_bar.presentation_toolbar.presentation_mode() == mode
    finally:
        fresh_adapter.cleanup()
