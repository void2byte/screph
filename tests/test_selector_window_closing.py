"""The real window of the Selector is deleted on closing: neither it nor its chat may leave anything behind."""

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from shiboken6 import isValid

from gui.agent_composition import configure_builtin_agent_ui
from screen_selector.selector.main_window import MainWindow
from settings_modules.settings_manager import SettingsManager
import ui_common.agent_ui_hooks as agent_ui_hooks


def test_closing_ends_the_chat_and_deletes_the_window(qtbot, monkeypatch, tmp_path):
    """A native fault here kills the whole run: see ``replaceWidget`` in the skill screph-pyside-ui."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    settings = SettingsManager(str(tmp_path / "settings.json"))
    settings.set_setting("ai_agent.enabled", True)
    monkeypatch.setattr(SettingsManager, "_instance", settings)
    monkeypatch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks._hooks)
    configure_builtin_agent_ui()
    window = MainWindow(
        settings_manager=settings,
        auto_save_base_dir=str(tmp_path / "autosave"),
        default_save_dir=str(tmp_path / "projects"),
        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
        learning_workspace_root=tmp_path / "learning",
    )
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    window.show()
    window.info_dock_tabs.show_chat()
    qtbot.waitUntil(window.agent_chat_tab.in_sight)
    ended = []
    window.ai_agent_workspace.controlled_lifecycle_changed.connect(lambda: ended.append(True))

    window.close()
    assert ended
    QTest.qWait(200)  # deletes what was posted outside an event loop, unlike the waits of qtbot
    assert not isValid(window)
