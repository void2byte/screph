"""Opt-in shared Codex home, captured routes, and profile UI failure boundaries."""

from pathlib import Path
import sys

import pytest
from PySide6.QtCore import Qt

from runtime.agent_hosts.codex.account_profile import selected_account_profile
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.policy import account_launch_config
from runtime.agent_hosts.codex.settings import ACCOUNT_PROFILE_KEY, get_codex_provider, valid_account_profile
from tests.test_chatgpt_account import Settings


@pytest.fixture(autouse=True)
def isolate_account_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("SCREPH_CHATGPT_ACCOUNT_HOME", raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "personal"))
    monkeypatch.setattr("runtime.agent_hosts.codex.account_profile.get_runtime_file", lambda *args: tmp_path / "isolated")


def test_personal_environment_is_only_used_after_explicit_opt_in(tmp_path):
    settings = Settings()
    isolated = selected_account_profile(settings)
    assert isolated.home == tmp_path / "isolated" and not isolated.inherit_user_config
    settings.set_setting(ACCOUNT_PROFILE_KEY, {"mode": "existing", "home": ""})
    shared = selected_account_profile(settings)
    assert shared.home == tmp_path / "personal" and shared.inherit_user_config
    assert not shared.home.exists()  # Reading selection does not create or migrate a home.
    assert isolated.home == tmp_path / "isolated"


def test_explicit_home_and_lab_override_are_distinct(monkeypatch, tmp_path):
    settings = Settings()
    settings.set_setting(ACCOUNT_PROFILE_KEY, {"mode": "existing", "home": str(tmp_path / "chosen")})
    assert selected_account_profile(settings).home == tmp_path / "chosen"
    monkeypatch.setenv("SCREPH_CHATGPT_ACCOUNT_HOME", str(tmp_path / "lab"))
    choice = selected_account_profile(settings)
    assert choice.home == tmp_path / "lab" and choice.environment_override
    assert not choice.inherit_user_config


@pytest.mark.parametrize("value", [None, {}, {"mode": [], "home": ""},
    {"mode": "unknown", "home": ""}, {"mode": "existing", "home": "relative"},
    {"mode": "existing", "home": "C:/profile\nsecret"},
    {"mode": "isolated", "home": "", "token": "not-allowed"}])
def test_profile_schema_rejects_invalid_values(value):
    assert not valid_account_profile(value)


def test_default_schema_and_launch_preserve_auth_storage_choice():
    spec = next(s for s in get_codex_provider().specs if s.key == ACCOUNT_PROFILE_KEY)
    assert spec.default == {"mode": "isolated", "home": ""}
    isolated = account_launch_config()
    shared = account_launch_config(inherit_user_config=True)
    assert isolated["cli_auth_credentials_store"] == "keyring"
    assert "cli_auth_credentials_store" not in shared and "history.persistence" not in shared
    assert shared["forced_login_method"] == "chatgpt"
    assert shared["features.plugins"] is False


def test_shared_mode_cannot_create_a_missing_personal_home(tmp_path):
    from runtime.agent_hosts.codex.service import get_host
    missing = tmp_path / "missing"
    with pytest.raises(CodexError) as caught:
        get_host(executable=sys.executable, home=missing, inherit_user_config=True)
    assert caught.value.code == "account_profile_unavailable"
    assert not missing.exists()


def test_account_cache_does_not_rebind_existing_service_or_route(tmp_path, monkeypatch):
    from llm.core.chatgpt import get_chatgpt_service, close_chatgpt_services
    from runtime.agent_hosts.codex.service import host_identity
    monkeypatch.setattr("runtime.dependencies.codex.selected_executable", lambda _: Path(sys.executable))
    settings = Settings()
    try:
        first = get_chatgpt_service(settings)
        settings.set_setting(ACCOUNT_PROFILE_KEY, {"mode": "existing", "home": str(first.home)})
        second = get_chatgpt_service(settings)
        assert second is not first
        assert first.inherit_user_config is False and second.inherit_user_config is True
        assert host_identity(Path(sys.executable), first.home) != host_identity(
            Path(sys.executable), first.home, inherit_user_config=True)
    finally:
        close_chatgpt_services()


def test_profile_widget_applies_atomically_and_preserves_personal_files(qtbot, tmp_path):
    from llm.ui.codex_account_profile import CodexAccountProfileWidget
    settings = Settings()
    personal = tmp_path / "personal"
    personal.mkdir()
    config = personal / "config.toml"
    config.write_text('cli_auth_credentials_store = "file"\n', encoding="utf-8")
    original = config.read_bytes()
    widget = CodexAccountProfileWidget(settings)
    qtbot.addWidget(widget)
    widget.show()
    widget.mode.setCurrentIndex(widget.mode.findData("existing"))
    assert selected_account_profile(settings).inherit_user_config is False
    with qtbot.waitSignal(widget.profile_changed):
        qtbot.mouseClick(widget.apply, Qt.MouseButton.LeftButton)
    assert selected_account_profile(settings).home == personal
    assert config.read_bytes() == original
    assert not (personal / "auth.json").exists()
    widget.mode.setCurrentIndex(widget.mode.findData("isolated"))
    qtbot.mouseClick(widget.apply, Qt.MouseButton.LeftButton)
    assert not selected_account_profile(settings).inherit_user_config
    assert config.read_bytes() == original


def test_profile_widget_rejected_save_keeps_effective_profile(qtbot, tmp_path, monkeypatch):
    from llm.ui.codex_account_profile import CodexAccountProfileWidget
    (tmp_path / "personal").mkdir()
    settings = Settings()
    widget = CodexAccountProfileWidget(settings)
    qtbot.addWidget(widget)
    widget.show()
    widget.mode.setCurrentIndex(widget.mode.findData("existing"))
    monkeypatch.setattr(settings, "set_setting", lambda *args: False)
    qtbot.mouseClick(widget.apply, Qt.MouseButton.LeftButton)
    assert not selected_account_profile(settings).inherit_user_config
    assert widget.status.text() and widget.apply.isEnabled()
