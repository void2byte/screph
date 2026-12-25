"""Shared Codex preferences, independent of a particular frontend or provider."""

from pathlib import Path
from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope

from runtime.agent_hosts.opencodex.settings import opencodex_specs
from .permission_policy import PERMISSION_MODE_KEY, PERMISSION_MODE_DEFAULT, PERMISSION_MODES

USE_DESKTOP_KEY = "codex_agent.use_desktop_ui"
USE_DESKTOP_DEFAULT = True
ACCOUNT_PROFILE_KEY = "codex_agent.account_profile"
ACCOUNT_PROFILE_DEFAULT = {"mode": "isolated", "home": ""}


def valid_account_profile(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"mode", "home"}
            and isinstance(value["mode"], str)
            and value["mode"] in {"isolated", "existing"}
            and isinstance(value["home"], str) and len(value["home"]) <= 4096
            and not any(char in value["home"] for char in "\x00\r\n")
            and (not value["home"].strip() or Path(value["home"].strip()).expanduser().is_absolute()))


def account_profile_setting(settings):
    value = settings.get_setting(ACCOUNT_PROFILE_KEY, dict(ACCOUNT_PROFILE_DEFAULT)) if settings else ACCOUNT_PROFILE_DEFAULT
    if not valid_account_profile(value):
        raise ValueError("Invalid Codex account profile")
    return dict(value)


def get_codex_provider():
    return SettingsProvider(owner="codex_agent", specs=(
        SettingSpec(key=PERMISSION_MODE_KEY, value_type=str, default=PERMISSION_MODE_DEFAULT,
                    choices=PERMISSION_MODES, scope=SettingsScope.USER, owner="codex_agent",
                    fallback_policy=FallbackPolicy.FAIL_CLOSED,
                    description="Permissions captured by new Agent tasks and managed native coding jobs; Desktop owns its own permissions."),
        SettingSpec(key="codex_agent.source", value_type=str, default="chatgpt",
                    choices=("chatgpt", "opencodex"), scope=SettingsScope.USER,
                    owner="codex_agent", fallback_policy=FallbackPolicy.FAIL_CLOSED,
                    description="Connection used by new native Codex chats and coding tasks."),
        SettingSpec(key=USE_DESKTOP_KEY, value_type=bool, default=USE_DESKTOP_DEFAULT,
                    scope=SettingsScope.USER, owner="codex_agent",
                    fallback_policy=FallbackPolicy.FAIL_CLOSED,
                    description="Open new coding tasks in Codex Desktop; false uses Screph's managed session UI."),
        SettingSpec(key=ACCOUNT_PROFILE_KEY, value_type=dict, default=ACCOUNT_PROFILE_DEFAULT,
                    validator=valid_account_profile, scope=SettingsScope.USER, owner="codex_agent",
                    fallback_policy=FallbackPolicy.FAIL_CLOSED,
                    description="Account home for new ChatGPT work: isolated Screph or an explicitly selected existing Codex profile."),
        *opencodex_specs(),
    ))


def selected_source(settings):
    value = settings.get_setting("codex_agent.source", "chatgpt")
    if value not in {"chatgpt", "opencodex"}:
        raise ValueError("Unknown Codex connection")
    return value


def use_desktop_ui(settings) -> bool:
    value = settings.get_setting(USE_DESKTOP_KEY, USE_DESKTOP_DEFAULT)
    if not isinstance(value, bool):
        raise ValueError("Codex desktop UI preference must be a boolean")
    return value
