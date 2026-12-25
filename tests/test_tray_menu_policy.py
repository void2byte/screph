from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMenu

from gui.tray_preferences import preference_defaults
from screen_selector.tray.menu import describe_menu, populate_menu
from screen_selector.tray.notifications import TrayNotificationPolicy


def flatten(entries):
    return {entry.command: entry for entry in entries if entry.command} | {
        key: value for entry in entries for key, value in flatten(entry.children).items()
    }


@pytest.mark.parametrize("profile", ["compact", "extended"])
def test_custom_menu_keeps_essential_commands_and_effective_shortcuts(profile):
    preferences = preference_defaults()
    preferences.update({"tray.menu_profile": profile, "tray.quick_actions": ["code", "projects"]})
    entries = flatten(describe_menu(preferences, {
        "recording": "starting", "shortcuts": {"tray.record": "Alt+F10"},
        "routes": {"code": (False, "Missing component")},
    }))
    assert {"tray.open_workspace", "tray.settings", "hotkeys", "exit", "tray.stop"} <= entries.keys()
    assert not entries["tray.record"].enabled
    assert entries["tray.record"].text.endswith("\tAlt+F10")
    assert entries["tray.stop"].enabled
    assert not entries["quick.code"].enabled
    assert entries["quick.code"].hint == "Missing component"
    assert "quick.agent" not in entries


@pytest.mark.parametrize("state, record_enabled, stop_enabled", [
    ("closed", True, False), ("unavailable", True, False), ("idle", True, False),
    ("starting", False, True), ("recording", True, True), ("paused", True, True),
    ("stopping", False, False),
])
def test_menu_recording_actions_follow_real_owner_transitions(state, record_enabled, stop_enabled):
    entries = flatten(describe_menu(preference_defaults(), {"recording": state}))
    assert entries["tray.record"].enabled is record_enabled
    assert entries["tray.stop"].enabled is stop_enabled


@pytest.mark.parametrize("profile", ["compact", "extended"])
def test_preview_is_inert_and_uses_same_description(qtbot, profile):
    preferences = preference_defaults()
    preferences["tray.menu_profile"] = profile
    entries = describe_menu(preferences, {"recording": "recording", "languages": [("Русский", "ru_RU"), ("English", "en_US")], "language": "ru_RU"})
    live, preview = QMenu(), QMenu()
    qtbot.addWidget(live)
    qtbot.addWidget(preview)
    dispatch = Mock()
    actions = populate_menu(live, entries, dispatch)
    inert = populate_menu(preview, entries)
    assert {key: (action.text(), action.isEnabled()) for key, action in actions.items()} == {
        key: (action.text(), action.isEnabled()) for key, action in inert.items()
    }
    for action in inert.values():
        action.trigger()
    dispatch.assert_not_called()
    if profile == "extended":
        assert inert["language"].menu() is not None
        assert inert["language:en_US"].isCheckable()
    actions["tray.stop"].trigger()
    dispatch.assert_called_once_with("tray.stop")


def test_recent_action_freezes_its_path_without_stating_or_opening_it():
    preferences = preference_defaults()
    preferences["tray.recent_projects_enabled"] = True
    entries = flatten(describe_menu(preferences, {"recent": [
        {"path": "//offline/share/project.json", "name": "A & B\nProject"},
    ]}))
    item = entries["recent://offline/share/project.json"]
    assert item.text == "A && B Project"
    assert item.hint == "//offline/share/project.json"


def test_notification_policy_filters_information_but_preserves_attention():
    values = {"notifications.tray_mode": "attention", "notifications.show_on_save": False}
    now = [100.0]
    policy = TrayNotificationPolicy(SimpleNamespace(get_setting=lambda key, default: values.get(key, default)), clock=lambda: now[0])
    notice = dict(title="Save", message="Result", category="save", hidden=False, available=True)
    assert not policy.allows(**notice, severity="information")
    assert policy.allows(**notice, severity="error")
    assert not policy.allows(**notice, severity="error")
    now[0] += 11
    assert policy.allows(**notice, severity="error")
    values["notifications.tray_mode"] = "selected"
    assert not policy.allows(**notice, severity="information")
    assert policy.allows(**notice, severity="information", force=True)
    assert not policy.allows(**{**notice, "available": False}, severity="error", force=True)


def test_notification_policy_hidden_only_and_bounded_deduplication():
    policy = TrayNotificationPolicy(SimpleNamespace(get_setting=lambda key, default: default))
    args = dict(category="recording", severity="information", available=True, title="Record")
    assert not policy.allows(**args, message="Started", hidden=False)
    assert policy.allows(**args, message="Started", hidden=True)
    assert not policy.allows(**args, message="Started", hidden=True)
    for index in range(100):
        policy.allows(**args, message=str(index), hidden=True)
    assert len(policy._recent) == 64
