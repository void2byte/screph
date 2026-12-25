"""Real Selector startup must compose clip navigation after both UI owners."""

from types import SimpleNamespace
from PySide6.QtWidgets import QToolButton

from gui.agent_composition import configure_builtin_agent_ui
from screen_selector.selector.application.clip_group_bridge import ClipGroupBridge
from screen_selector.selector.main_window import MainWindow
from screen_selector.selector.ui.shell.main_window_setup import connect_capture_ui
from settings_modules.settings_manager import SettingsManager
import ui_common.agent_ui_hooks as agent_ui_hooks


def test_real_main_window_constructs_and_connects_clip_groups_once(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    settings = SettingsManager(str(tmp_path / "settings.json"))
    monkeypatch.setattr(SettingsManager, "_instance", settings)
    monkeypatch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks._hooks)
    configure_builtin_agent_ui()
    # Keep the actual constructor/init_ui/DockBuilder/Capture/InfoPanel graph.
    # Only the unavailable external voice runtime uses an inert injected port.
    window = MainWindow(
        settings_manager=settings,
        auto_save_base_dir=str(tmp_path / "autosave"),
        default_save_dir=str(tmp_path / "projects"),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
        learning_workspace_root=tmp_path / "learning",
    )
    qtbot.addWidget(window)
    try:
        capture = window.screen_capture_widget.controller
        graph = window.info_panel_controller.view.element_graph
        bridge = window.clip_group_bridge
        assert bridge.capture is capture
        assert bridge.canvas is window.canvas_controller
        assert bridge.graph is graph
        assert bridge.parent() is window
        browser = capture.view.ui_manager.clip_group_browser
        manager = capture.view.ui_manager
        assert browser.controller is capture
        assert browser.parentWidget() is manager.clip_group_window
        assert manager.clip_group_window.isHidden()
        assert capture.get_clip_groups() == []
        buttons = [button for button in manager.capture_bar.findChildren(QToolButton, "timelineAccessoryButton")
                   if button.defaultAction() is manager.clip_group_action]
        assert len(buttons) == 1
        buttons[0].click()
        assert manager.clip_group_window.isVisible()
        manager.clip_group_window.close()
        assert not manager.clip_group_action.isChecked()
        buttons[0].click()
        assert manager.clip_group_browser is browser and manager.clip_group_window.isVisible()
        connect_capture_ui(window)
        assert window.clip_group_bridge is bridge
        assert window.findChildren(ClipGroupBridge) == [bridge]
    finally:
        window._closing_for_update = True
        window.close()
