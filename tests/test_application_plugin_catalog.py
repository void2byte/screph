"""Personal discovery is explicit, isolated and stable until process restart."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest

from application_plugins import catalog, preferences
from application_plugins.manifest import read_manifest
from application_plugins.settings_schema import CONNECTIONS_KEY, get_application_plugins_provider


class MemorySettings:
    def __init__(self):
        self.value = []

    def get_setting(self, key, default=None):
        assert key == CONNECTIONS_KEY
        return deepcopy(self.value)

    def apply_settings_patch(self, patch, expected):
        assert expected[CONNECTIONS_KEY] == self.value
        self.value = deepcopy(patch[CONNECTIONS_KEY])
        return True


@pytest.fixture
def settings(monkeypatch):
    value = MemorySettings()
    catalog._snapshot.cache_clear()
    catalog._load.cache_clear()
    catalog._errors.clear()
    monkeypatch.setattr(catalog, "list_connections", lambda: preferences.list_connections(value))
    yield value
    catalog._snapshot.cache_clear()
    catalog._load.cache_clear()
    catalog._errors.clear()
    for name in list(sys.modules):
        if name.startswith("application_plugins._personal_"):
            sys.modules.pop(name)
    sys.meta_path[:] = [item for item in sys.meta_path if not isinstance(item, catalog._ConfinedFinder)]


def plugin(root, identity="example", *, host="code", extra=""):
    root.mkdir()
    package = root / "same_package"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "values.py").write_text(f"IDENTITY = {identity!r}\n", encoding="utf-8")
    (package / "plugin.py").write_text(
        "from .values import IDENTITY\nfrom application_plugins import PluginContribution, PluginHandle\n"
        + extra + "\ndef plugin():\n    return PluginContribution(IDENTITY, IDENTITY, lambda host: PluginHandle())\n",
        encoding="utf-8")
    (root / "screph-plugin.json").write_text(json.dumps({"format": "screph.plugin.v1", "id": identity,
        "title": identity, "api_version": 1, "entry_points": {host: "same_package.plugin:plugin"}}), encoding="utf-8")
    return root


@pytest.mark.parametrize("host_kind", ["code", "workspace"])
def test_passive_connect_then_relative_import_and_restart_snapshot(tmp_path, settings, host_kind):
    marker = tmp_path / "imported.txt"
    root = plugin(tmp_path / "one", host=host_kind, extra=f"from pathlib import Path\nPath({str(marker)!r}).write_text('loaded')\n")
    read_manifest(root)
    with pytest.raises(ValueError, match="explicit_trust"):
        preferences.connect_folder(root, trusted=False, settings_manager=settings)
    preferences.connect_folder(root, trusted=True, settings_manager=settings)
    assert not marker.exists()
    # Simulate a new process; connecting cannot activate code in this process.
    assert catalog.load_contributions(host_kind) == []
    catalog._snapshot.cache_clear()
    catalog._load.cache_clear()
    before = list(sys.path)
    assert [item.id for item in catalog.load_contributions(host_kind)] == ["example"]
    assert marker.read_text() == "loaded"
    assert sys.path == before
    assert "same_package" not in sys.modules
    preferences.set_enabled(str(root.resolve()), False, settings_manager=settings)
    preferences.disconnect_folder(str(root.resolve()), settings_manager=settings)
    assert [item.id for item in catalog.load_contributions(host_kind)] == ["example"]
    assert preferences.list_connections(settings) == []


def test_two_plugins_same_package_names_are_isolated(tmp_path, settings):
    for name in ("first", "second"):
        preferences.connect_folder(plugin(tmp_path / name, name), trusted=True, settings_manager=settings)
    catalog._snapshot.cache_clear()  # process restart
    result = catalog.load_contributions("code")
    assert [item.id for item in result] == ["first", "second"]
    assert result[0].install.__module__ != result[1].install.__module__
    assert catalog.diagnostics() == {}


def test_manifest_change_requires_reconnect_and_duplicate_is_rejected(tmp_path, settings):
    root = plugin(tmp_path / "one")
    receipt = preferences.connect_folder(root, trusted=True, settings_manager=settings)
    other = plugin(tmp_path / "two")
    with pytest.raises(ValueError, match="already_connected"):
        preferences.connect_folder(other, trusted=True, settings_manager=settings)
    manifest_path = root / "screph-plugin.json"
    manifest_path.write_text(manifest_path.read_text() + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="changed_during_connect"):
        preferences.connect_folder(root, trusted=True, expected_manifest_sha256=receipt["manifest_sha256"], settings_manager=settings)
    catalog._snapshot.cache_clear()  # process restart validates the bound manifest
    assert catalog.load_contributions("code") == []
    assert "reconnect_required" in " ".join(catalog.diagnostics().values())


def test_early_empty_load_does_not_autoload_newly_connected_folder(tmp_path, settings):
    assert catalog.load_contributions("application") == []
    preferences.connect_folder(plugin(tmp_path / "one"), trusted=True, settings_manager=settings)
    assert catalog.load_contributions("code") == []


def test_manifest_rejects_escape_duplicate_keys_and_symlink(tmp_path, settings):
    root = plugin(tmp_path / "one")
    path = root / "screph-plugin.json"
    value = json.loads(path.read_text())
    value["entry_points"]["code"] = "../escape:plugin"
    path.write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(ValueError, match="entry_point_invalid"):
        read_manifest(root)
    path.write_text('{"format":"a","format":"b"}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate_key"):
        read_manifest(root)
    path.unlink()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip("Local Windows account cannot create symlinks")
    with pytest.raises(ValueError, match="symlink_member"):
        read_manifest(root)


def test_provider_is_user_scoped_fail_closed_and_validates_trust():
    spec, = get_application_plugins_provider().specs
    assert spec.key == CONNECTIONS_KEY and spec.scope == "user" and spec.fallback_policy == "fail_closed"
    assert spec.validate([]) == []
    with pytest.raises(ValueError):
        spec.validate([{"path": str(Path.home()), "id": "bad", "enabled": True, "trusted": False, "manifest_sha256": "0" * 64}])


def test_real_settings_connection_is_persisted_only_in_isolated_profile(tmp_path):
    root = plugin(tmp_path / "plugin")
    profile = tmp_path / "isolated-profile"
    script = """
import json, sys
from pathlib import Path
from application_plugins.preferences import connect_folder, list_connections
from settings_modules.settings_manager import SettingsManager
manager = SettingsManager.instance()
assert Path(manager.settings_path).is_relative_to(Path(sys.argv[2]))
assert list_connections(manager) == []
connect_folder(sys.argv[1], trusted=True, settings_manager=manager)
reloaded = SettingsManager(manager.settings_path)
assert list_connections(reloaded)[0]['id'] == 'example'
print(json.dumps({'settings_path': manager.settings_path}))
"""
    environment = {**os.environ, "SCREPH_CONFIG_DIR": str(profile)}
    result = subprocess.run([sys.executable, "-c", script, str(root), str(profile)], env=environment,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (profile / "settings_modules" / "settings.json").is_file()


@pytest.mark.parametrize("first", ["settings_manager", "mode_registry"])
def test_fresh_process_loads_connected_mode_and_code_in_both_import_orders(tmp_path, first):
    root = plugin(tmp_path / "plugin")
    source = root / "same_package" / "plugin.py"
    source.write_text(source.read_text(encoding="utf-8") + "\nfrom mode_plugins.api import PluginSpec\n"
        "def mode_plugin():\n    return PluginSpec(id='example', title='Example', "
        "mode='gui_automation', context='personal-test')\n", encoding="utf-8")
    manifest_path = root / "screph-plugin.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["entry_points"]["mode"] = "same_package.plugin:mode_plugin"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    metadata = read_manifest(root)
    profile = tmp_path / "isolated-profile"
    store = profile / "settings_modules" / "settings.json"
    store.parent.mkdir(parents=True)
    store.write_text(json.dumps({"application_plugins": {"connections": [{"path": str(root.resolve()),
        "id": metadata.id, "manifest_sha256": metadata.sha256, "enabled": True, "trusted": True}]}}), encoding="utf-8")
    script = """
import json, sys
from pathlib import Path
if sys.argv[1] == 'settings_manager':
    from settings_modules.settings_manager import SettingsManager
    manager = SettingsManager.instance()
    from mode_plugins.catalog import get_registry
    registry = get_registry()
else:
    from mode_plugins.catalog import get_registry
    registry = get_registry()
    from settings_modules.settings_manager import SettingsManager
    manager = SettingsManager.instance()
from application_plugins.catalog import load_contributions, diagnostics
from application_plugins.preferences import list_connections
assert registry.resolve('gui_automation', 'personal-test').id == 'example', registry.errors
assert [item.id for item in load_contributions('code')] == ['example'], diagnostics()
assert not any(key.startswith('personal:') for key in registry.errors), registry.errors
assert diagnostics() == {}, diagnostics()
assert Path(manager.settings_path).is_relative_to(Path(sys.argv[2]))
assert list_connections(manager)[0]['id'] == 'example'
print(json.dumps({'order': sys.argv[1], 'mode': 'example', 'code': 'example'}))
"""
    result = subprocess.run([sys.executable, "-c", script, first, str(profile)],
        env={**os.environ, "SCREPH_CONFIG_DIR": str(profile)}, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
