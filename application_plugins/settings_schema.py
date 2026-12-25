"""User trust decisions; changes apply at the next process start."""
from pathlib import Path
import re
from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope

from .view_records import valid_view_adjustments

CONNECTIONS_KEY = "application_plugins.connections"
VIEW_ADJUSTMENTS_KEY = "application_plugins.view_adjustments"


def valid_connections(value):
    if not isinstance(value, list) or len(value) > 128:
        return False
    paths, identities = set(), set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"path", "id", "manifest_sha256", "enabled", "trusted"}:
            return False
        if (not isinstance(item["path"], str) or not Path(item["path"]).is_absolute()
                or not isinstance(item["id"], str) or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,127}", item["id"])
                or not isinstance(item["manifest_sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", item["manifest_sha256"])
                or type(item["enabled"]) is not bool or item["trusted"] is not True):
            return False
        path = item["path"].casefold()
        if path in paths or item["id"] in identities:
            return False
        paths.add(path)
        identities.add(item["id"])
    return True


def get_application_plugins_provider():
    return SettingsProvider(owner="application_plugins", specs=(SettingSpec(
        key=CONNECTIONS_KEY, value_type=list, default_factory=list,
        validator=valid_connections, scope=SettingsScope.USER, owner="application_plugins",
        fallback_policy=FallbackPolicy.FAIL_CLOSED,
        description="Explicitly trusted personal plugin folders. Enable/connect/disconnect applies after restart.",
    ),))


def get_personal_interface_provider():
    """The person's own view. A damaged value costs only itself, never the start."""
    return SettingsProvider(owner="personal_interface", specs=(SettingSpec(
        key=VIEW_ADJUSTMENTS_KEY, value_type=list, default_factory=list,
        validator=valid_view_adjustments, scope=SettingsScope.USER, owner="personal_interface",
        description="Controls that the person hid, renamed or widened. Applies at once.",
    ),))
