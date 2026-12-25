"""One validated patch per edit, independent of unrelated provider values."""

from unittest.mock import Mock

import pytest

from gui.tray_settings_view_model import TraySettingsViewModel


@pytest.mark.parametrize("saved", [False, True])
def test_save_result_and_retry_use_exact_nested_patch(saved):
    model = TraySettingsViewModel.defaults().with_values({"tray.quick_actions": [], "notifications.only_when_hidden": False})
    manager = Mock()
    manager.update_settings.return_value = saved
    assert model.persist(manager, ["tray.quick_actions", "notifications.only_when_hidden"]) is saved
    manager.update_settings.assert_called_once_with({"tray": {"quick_actions": []}, "notifications": {"only_when_hidden": False}})
    assert model.values["tray.quick_actions"] == []
    manager.update_settings.return_value = True
    assert model.persist(manager, ["tray.quick_actions", "notifications.only_when_hidden"])
    assert manager.update_settings.call_count == 2
