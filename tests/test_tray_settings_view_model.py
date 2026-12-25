from copy import deepcopy
from unittest.mock import Mock

import pytest

from gui.settings_schema import get_gui_provider
from gui.tray_preferences import preference_defaults
from gui.tray_settings_view_model import TraySettingsViewModel
from settings_core import SettingsValidationError


def test_load_uses_canonical_keys_and_preserves_empty_menu():
    manager = Mock()
    manager.get_setting.side_effect = lambda key, default=None, **_kw: [] if key == "tray.quick_actions" else deepcopy(default)
    model = TraySettingsViewModel.load(manager)
    assert model.values["tray.quick_actions"] == []
    assert model.values["main.startup_surface"] == "both"
    assert "shortcuts.global_enabled" not in model.values
    assert not {"tray.autostart", "tray.hotkey", "tray.save_dir"}.intersection(model.values)
    manager.update_settings.assert_not_called()


@pytest.mark.parametrize("key,value", [
    ("tray.quick_actions", ["agent", "agent"]),
    ("tray.quick_actions", ["unknown"]),
    ("tray.quick_actions", ["projects", "learning", "agent", "code", "automation", "voice", "components"]),
    ("tray.quick_actions", "agent"),
    ("tray.recent_projects_limit", 0),
    ("tray.recent_projects_limit", 6),
    ("tray.recent_projects_limit", True),
    ("tray.primary_action", "exit"),
    ("main.startup_surface", "unknown"),
    ("notifications.tray_mode", "all"),
])
def test_provider_rejects_invalid_preferences(key, value):
    spec = next(spec for spec in get_gui_provider().specs if spec.key == key)
    assert spec.owner == "gui"
    with pytest.raises(SettingsValidationError):
        spec.validate(value)


def test_defaults_do_not_share_mutable_lists():
    one = preference_defaults()
    one["tray.quick_actions"].clear()
    assert preference_defaults()["tray.quick_actions"] == ["projects", "learning", "agent"]
    one = TraySettingsViewModel.defaults()
    one.values["tray.quick_actions"].clear()
    assert TraySettingsViewModel.defaults().values["tray.quick_actions"]


def test_external_notification_keys_keep_selector_owner():
    from gui.tray_settings_view_model import page_specs
    specs = page_specs()
    assert specs["notifications.show_on_capture"].owner == "screen_selector"
    assert "notifications.show_on_capture" not in {spec.key for spec in get_gui_provider().specs}
