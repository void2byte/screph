import json

import pytest

from settings_core import SettingsValidationError
from settings_core.stores import set_nested
from settings_modules.settings_manager import SettingsManager


def test_dot_and_expected_type(tmp_path):
    mgr = SettingsManager(str(tmp_path / "settings.json"))
    mgr.set_setting("test.branch.leaf", "42")
    assert mgr.get_setting("test.branch.leaf", 0, expected_type=int) == 42
    assert mgr.get_setting("test.branch.leaf", False, expected_type=bool) is True
    assert mgr.get_setting("test.branch.missing", 7, expected_type=int) == 7


@pytest.mark.parametrize(("key", "invalid", "valid"), [
    ("codex_agent.permission_mode", "invalid-mode", "confirm"),
    ("codex_agent.source", "invalid-source", "chatgpt"),
    ("codex_agent.account_profile", {"mode": "invalid", "home": ""},
     {"mode": "isolated", "home": ""}),
    ("agent_skills.sources", ["invalid-source"], ["builtin"]),
])
def test_manager_preserves_fail_closed_policy_and_allows_repair(tmp_path, key, invalid, valid):
    payload = {}
    set_nested(payload, key, invalid)
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    manager = SettingsManager(str(path))

    for expected_type in (None, type(valid)):
        with pytest.raises(SettingsValidationError, match=key):
            manager.get_setting(key, valid, expected_type=expected_type)

    assert manager.set_setting(key, valid) is True
    assert manager.get_setting(key) == valid


def test_invalid_persisted_permissions_cannot_capture_full_access(tmp_path):
    from runtime.agent_hosts.codex.permission_policy import capture_permission_policy

    path = tmp_path / "settings.json"
    path.write_text('{"codex_agent": {"permission_mode": "invalid"}}', encoding="utf-8")
    manager = SettingsManager(str(path))

    with pytest.raises(SettingsValidationError, match="codex_agent.permission_mode"):
        capture_permission_policy(manager)

    assert manager.set_setting("codex_agent.permission_mode", "confirm") is True
    policy = capture_permission_policy(manager)
    assert policy.mode == "confirm"
    assert not policy.full_access


def test_detect_os_language_uses_supported_locale_sources(monkeypatch):
    for name in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("locale.getlocale", lambda: ("ru_RU", "UTF-8"))

    assert SettingsManager._detect_os_language() == "ru_RU"

    monkeypatch.setattr("locale.getlocale", lambda: (None, None))
    monkeypatch.setenv("LANG", "en_US.UTF-8")

    assert SettingsManager._detect_os_language() == "en_US"

    monkeypatch.setenv("LANG", "zh_CN.UTF-8")

    assert SettingsManager._detect_os_language() == "zh_CN"
