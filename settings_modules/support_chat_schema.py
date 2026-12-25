"""Typed local preferences of support chat, without GUI imports."""

from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope
from auth.support_chat_contract import SERVER_TARGET_KEY

CHECK_REPLIES_KEY = "support_chat.check_replies_on_startup"


def get_support_chat_provider() -> SettingsProvider:
    return SettingsProvider(
        owner="support_chat",
        specs=(
            SettingSpec(
                key=SERVER_TARGET_KEY,
                value_type=str,
                default="remote",
                choices=("remote", "local"),
                scope=SettingsScope.LOCAL_STATE,
                owner="support_chat",
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Selected support-chat server in a source checkout.",
            ),
            SettingSpec(
                key=CHECK_REPLIES_KEY,
                value_type=bool,
                default=True,
                scope=SettingsScope.USER,
                owner="support_chat",
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="One check for an awaited support answer after the program starts.",
            ),
        ),
    )
