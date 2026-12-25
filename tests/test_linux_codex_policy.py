"""Platform launch configuration cannot expand a consumer's authority."""
import pytest

from runtime.agent_hosts.codex import policy
from runtime.agent_hosts.codex.provider import CodexProvider


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_platform_sandbox_overrides_reach_all_launch_routes(monkeypatch, platform):
    monkeypatch.setattr(policy, "current_platform", lambda: platform)
    provider = CodexProvider("https://provider.invalid/v1", "revision", api_key="test-secret")
    configs = [policy.account_launch_config(),
               policy.account_launch_config(inherit_user_config=True), provider.launch_config()]
    for config in configs:
        command = policy.launch_command("/native/codex", config)
        assert "test-secret" not in " ".join(command)
        if platform == "windows":
            assert config["windows.sandbox"] == "elevated"
            assert 'windows.sandbox="elevated"' in command
            assert "features.use_legacy_landlock" not in config
        else:
            assert not any(key.startswith("windows.") for key in config)
            assert config["features.use_legacy_landlock"] is False
            assert "features.use_legacy_landlock=false" in command
    default_command = policy.launch_command("/native/codex")
    assert any("windows.sandbox" in value for value in default_command) == (platform == "windows")


@pytest.mark.parametrize("role", ["agent", "inference", "voice", "codegen", "coding"])
def test_linux_thread_resume_restates_restrictive_baseline(monkeypatch, role):
    monkeypatch.setattr(policy, "current_platform", lambda: "linux")
    config = policy.thread_policy(role)
    assert config["features.use_legacy_landlock"] is False
    assert config["features.shell_tool"] == (role == "coding")
    assert config["features.unified_exec"] == (role == "coding")
    assert config["features.apply_patch_freeform"] == (role == "coding")
    assert config["features.code_mode_host"] is True
    assert config["features.plugins"] is False
    assert config["web_search"] == "disabled"
    assert "windows.sandbox" not in config


def test_inherited_profile_keeps_credential_and_history_selection(monkeypatch):
    monkeypatch.setattr(policy, "current_platform", lambda: "linux")
    isolated = policy.account_launch_config()
    inherited = policy.account_launch_config(inherit_user_config=True)
    assert isolated["cli_auth_credentials_store"] == "keyring"
    assert isolated["history.persistence"] == "none"
    assert "cli_auth_credentials_store" not in inherited
    assert "history.persistence" not in inherited
    assert inherited["features.use_legacy_landlock"] is False
