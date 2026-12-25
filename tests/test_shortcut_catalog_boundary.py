"""Shortcut composition does not pull application owners into neutral UI helpers."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("layer", ("neutral", "selector"))
def test_shortcut_imports_have_no_window_or_feature_bootstrap(layer):
    script = r'''
import importlib.abc, json, sys
layer = sys.argv[1]
forbidden = ("gui", "screen_selector", "settings_modules", "voice_control", "llm", "ai_agent") if layer == "neutral" else (
    "gui", "screen_selector.selector.main_window", "screen_selector.tray.app",
    "screen_selector.tray.hotkeys", "screen_selector.tray.hotkey_session",
    "screen_selector.tray.shortcut_controller",
    "screen_selector.selector.ui.shell.main_window_setup",
    "screen_selector.selector.ui.tools.panel")
class RejectFeatures(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == prefix or fullname.startswith(prefix + ".") for prefix in forbidden):
            raise AssertionError("Shortcut import crossed owner boundary: " + fullname)
sys.meta_path.insert(0, RejectFeatures())
from PySide6.QtCore import QCoreApplication
assert QCoreApplication.instance() is None
if layer == "neutral":
    from ui_common.shortcut_service import ShortcutDefinition, ShortcutService
    from ui_common.shortcut_settings import get_shortcuts_provider
    from ui_common.shortcut_recording import protect_shortcut_recorder
    from settings_core import SettingsRegistry, SettingsScope
    registry = SettingsRegistry()
    registry.register_provider(get_shortcuts_provider())
    spec = next(item for item in registry.specs() if item.key == "shortcuts.bindings")
    assert spec.owner == "ui_common.shortcuts" and spec.scope == SettingsScope.USER
    assert spec.default_value() == {}
    assert callable(protect_shortcut_recorder)
    class Settings:
        def get_setting(self, key, default=None, **kwargs):
            return default
    service = ShortcutService(Settings(), (ShortcutDefinition("sample.action", "Ctrl+J", ("sample",)),))
    assert service.sequence("sample.action") == "Ctrl+J"
else:
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
    from screen_selector.selector.ui.tools.shortcut_definitions import definitions, reserved_definitions
    from ui_common.feedback_shortcuts import definitions as feedback_definitions
    from screen_selector.tray.shortcut_definitions import definitions as global_definitions
    service = get_shortcut_service(None)
    assert len(definitions()) == 32
    assert "canvas.tool.navigate" in service.definitions
    assert len(service.definitions) == len(definitions()) + len(feedback_definitions()) + len(global_definitions())
    assert len(global_definitions()) == 6
    assert service.reserved == reserved_definitions()
assert QCoreApplication.instance() is None
assert not [name for name in sys.modules if any(name == prefix or name.startswith(prefix + ".") for prefix in forbidden)]
print(json.dumps({"layer": layer, "application_created": False, "commands": len(service.definitions)}))
'''
    result = subprocess.run([sys.executable, "-X", "utf8", "-c", script, layer],
                            cwd=Path(__file__).parents[1], capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1]) == {
        "layer": layer, "application_created": False, "commands": 1 if layer == "neutral" else 39}


def test_gui_rows_and_selector_service_share_unchanged_ids_without_window(qapp, tmp_path):
    from gui.hotkeys_editor import ShortcutRow
    from gui.shortcut_catalog import reserved_labels, shortcut_rows
    from screen_selector.selector.ui.tools import shortcut_definitions
    from ui_common import feedback_shortcuts
    from screen_selector.tray import shortcut_definitions as global_shortcuts
    from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
    from test_shortcut_service import SettingsAdapter

    before = tuple(qapp.topLevelWidgets())
    manager = SettingsAdapter(tmp_path / "shared.json")
    service = get_shortcut_service(manager)
    assert get_shortcut_service(manager) is service
    rows = shortcut_rows()
    assert all(isinstance(row, ShortcutRow) for row in rows)
    assert {row.action_id for row in rows} == set(service.definitions)
    assert len(rows) == len(service.definitions)
    assert {row.action_id: row.default for row in rows} == service.defaults
    assert {row.action_id: row.label for row in rows} == {**shortcut_definitions.command_labels(), **feedback_shortcuts.command_labels(), **global_shortcuts.command_labels()}
    assert set(reserved_labels()) == {item.action_id for item in service.reserved}
    assert len({row.group for row in rows}) == 7
    assert not (tmp_path / "shared.json").exists()
    draft = service.bindings()
    draft["canvas.intent.element"] = "B"
    assert service.apply(draft) == (True, ())
    assert get_shortcut_service(manager).sequence("canvas.intent.element") == "B"
    other = SettingsAdapter(tmp_path / "other.json")
    assert get_shortcut_service(other) is not service
    assert get_shortcut_service(other).sequence("canvas.intent.element") == "Alt+1"
    assert tuple(qapp.topLevelWidgets()) == before
