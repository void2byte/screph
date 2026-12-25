"""Explicit trust and restart-only preferences, using the owning settings store."""
from copy import deepcopy
from .manifest import read_manifest
from .settings_schema import CONNECTIONS_KEY, get_application_plugins_provider, valid_connections


def _manager(settings_manager=None):
    if settings_manager is None:
        from settings_modules.settings_manager import SettingsManager
        settings_manager = SettingsManager.instance()
    return settings_manager


def list_connections(settings_manager=None) -> list[dict]:
    """Read admission preferences without bootstrapping application settings.

    Mode defaults discover plugins while SettingsManager itself is importing.
    The process catalog therefore uses the existing low-level user store and
    this owner's SettingSpec only. Writes still use the manager's checked,
    history-backed transaction. A supplied manager remains the explicit reader.
    """
    spec, = get_application_plugins_provider().specs
    if settings_manager is None:
        from settings_core import JsonSettingsStore
        from utils.app_paths import get_runtime_file
        stored = JsonSettingsStore(get_runtime_file("settings_modules", "settings.json")).load()
        section = stored.get("application_plugins", {})
        if not isinstance(section, dict):
            raise ValueError("plugin_connections_section_invalid")
        value = section.get("connections", spec.default_value())
    else:
        value = settings_manager.get_setting(CONNECTIONS_KEY, spec.default_value())
    return deepcopy(spec.validate(value))


def _save(manager, before, after):
    if not valid_connections(after):
        raise ValueError("plugin_connections_invalid")
    from .catalog import _freeze_preferences_snapshot
    _freeze_preferences_snapshot()
    if not manager.apply_settings_patch({CONNECTIONS_KEY: after}, {CONNECTIONS_KEY: before}):
        raise OSError("plugin_connections_save_failed")


def connect_folder(path, *, trusted: bool, settings_manager=None, expected_manifest_sha256=None) -> dict:
    if trusted is not True:
        raise ValueError("plugin_explicit_trust_required")
    manifest = read_manifest(path)
    if expected_manifest_sha256 is not None and manifest.sha256 != expected_manifest_sha256:
        raise ValueError("plugin_manifest_changed_during_connect")
    manager = _manager(settings_manager)
    before = list_connections(manager)
    canonical = str(manifest.root)
    for item in before:
        if item["id"] == manifest.id and item["path"].casefold() != canonical.casefold():
            raise ValueError("plugin_identity_already_connected")
    connection = {"path": canonical, "id": manifest.id, "manifest_sha256": manifest.sha256,
                  "enabled": True, "trusted": True}
    after = [item for item in before if item["path"].casefold() != canonical.casefold()]
    after.append(connection)
    _save(manager, before, after)
    return {**connection, "restart_required": True}


def set_enabled(path, enabled: bool, *, settings_manager=None) -> dict:
    if type(enabled) is not bool:
        raise TypeError("plugin_enabled_requires_bool")
    manager = _manager(settings_manager)
    before = list_connections(manager)
    after = deepcopy(before)
    found = next((item for item in after if item["path"] == str(path)), None)
    if found is None:
        raise KeyError("plugin_not_connected")
    found["enabled"] = enabled
    _save(manager, before, after)
    return {**found, "restart_required": True}


def disconnect_folder(path, *, settings_manager=None) -> dict:
    manager = _manager(settings_manager)
    before = list_connections(manager)
    after = [item for item in before if item["path"] != str(path)]
    if len(after) == len(before):
        raise KeyError("plugin_not_connected")
    _save(manager, before, after)
    return {"path": str(path), "connected": False, "restart_required": True}
