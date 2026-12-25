"""Private persisted namespaces cannot modify admission or another plugin."""
import sqlite3
from threading import Barrier, Thread

import pytest

from application_plugins.preferences_port import PluginPreferencesPort


def test_private_preferences_persist_detached_and_compare_revisions(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    port = PluginPreferencesPort("test.one", lambda: None)
    assert port.snapshot()["revision"] == 0
    values = {"choice": ["overview"], "enabled": True}
    first = port.replace(values, expected_revision=0)
    values["choice"].append("outside")
    first["values"]["choice"].append("outside")
    assert port.snapshot()["values"]["choice"] == ["overview"]
    restored = PluginPreferencesPort("test.one", lambda: None)
    assert restored.snapshot()["revision"] == 1
    other = PluginPreferencesPort("test.two", lambda: None)
    assert other.snapshot()["values"] == {}
    with pytest.raises(ValueError, match="stale_revision"):
        restored.replace({"changed": True}, expected_revision=0)
    assert restored.snapshot()["values"] == port.snapshot()["values"]


def test_private_preferences_failure_and_revocation_never_publish(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    active = [True]
    def guard():
        if not active[0]:
            raise RuntimeError("inactive")
    port = PluginPreferencesPort("test.one", guard)
    port.replace({"original": True}, expected_revision=0)
    with sqlite3.connect(port._path) as connection:
        connection.execute("CREATE TRIGGER fail_write BEFORE UPDATE ON preferences "
                           "BEGIN SELECT RAISE(ABORT, 'failed save'); END")
    with pytest.raises(sqlite3.IntegrityError):
        port.replace({"original": False}, expected_revision=1)
    assert port.snapshot()["values"] == {"original": True}
    active[0] = False
    for operation in (port.snapshot, lambda: port.replace({}, expected_revision=1)):
        with pytest.raises(RuntimeError, match="inactive"):
            operation()


def test_private_preferences_competing_writers_have_one_winner(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    original = PluginPreferencesPort("test.race", lambda: None)
    original.replace({}, expected_revision=0)
    barrier, results = Barrier(2), []
    def write(number):
        port = PluginPreferencesPort("test.race", lambda: None)
        barrier.wait()
        try:
            results.append(port.replace({"writer": number}, expected_revision=1)["revision"])
        except ValueError as error:
            results.append(str(error))
    threads = [Thread(target=write, args=(number,)) for number in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()
    assert sorted(results, key=str) == [2, "plugin_preferences_stale_revision"]
    assert original.snapshot()["revision"] == 2


@pytest.mark.parametrize("values", [[], {"number": float("inf")}, {"data": "x" * 65536}, {"data": object()}])
def test_private_preferences_reject_nonfinite_or_unbounded_payload(monkeypatch, tmp_path, values):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    port = PluginPreferencesPort("test.invalid", lambda: None)
    with pytest.raises(ValueError):
        port.replace(values, expected_revision=0)
    assert port.snapshot()["revision"] == 0


def test_appearance_projection_has_no_secrets_or_write_method():
    from gui.settings_plugin_port import AppearancePreferencesPort
    class Settings:
        def get_setting(self, key):
            assert key in {"language", "ui.theme"}
            return {"language": "en_US", "ui.theme": "dark"}[key]
    port = AppearancePreferencesPort(Settings(), lambda: None)
    assert port.snapshot() == {"access": "read_only", "values": {"language": "en_US", "ui.theme": "dark"}}
    assert len(port.describe()["keys"]) == 2
    assert not hasattr(port, "replace") and not hasattr(port, "set")


def test_extensions_host_exposes_injected_readonly_appearance_and_revokes_on_close(qtbot):
    from copy import deepcopy
    from PySide6.QtWidgets import QWidget
    from shiboken6 import isValid
    from application_plugins.api import PluginContribution, PluginHandle
    from application_plugins.manager_widget import PluginManagerDialog
    from application_plugins.qt_host import QtPluginHost

    class Settings:
        values = {"language": "en_US", "ui.theme": "dark", "auth.token": "private"}

        def get_setting(self, key, default=None):
            return deepcopy(self.values.get(key, default))

    captured = {}

    def install(host):
        captured["description"] = host.describe()
        captured["port"] = host.service("settings.appearance")
        captured["snapshot"] = captured["port"].snapshot()
        return PluginHandle()

    settings = Settings()
    dialog = PluginManagerDialog(settings_manager=settings,
        contributions=[PluginContribution("test.appearance", "Appearance", install)])
    try:
        assert dialog.settings_manager is settings
        assert not dialog.plugin_host.errors
        description = captured["description"]
        assert description["host_kind"] == "application"
        assert "settings.appearance" in description["services"]
        assert description["ports"]["settings.appearance"]["access"] == "read_only_appearance"
        port = captured["port"]
        assert captured["snapshot"] == {"access": "read_only", "values": {
            "language": "en_US", "ui.theme": "dark"}}
        assert {row["key"] for row in port.describe()["keys"]} == {"language", "ui.theme"}
        assert not hasattr(port, "replace") and not hasattr(port, "set")
        settings.values["ui.theme"] = "light"
        assert port.snapshot()["values"]["ui.theme"] == "light"

        # The independent Extensions host does not waive the main-root rule.
        protected = QWidget()
        qtbot.addWidget(protected)
        factories = []
        with pytest.raises(ValueError, match="plugin_protected_root"):
            QtPluginHost(protected, host_kind="application", root_kind="settings.main",
                widget_slots={}, action_slots={}, services={}, contributions=[
                    PluginContribution("test.protected", "Protected", lambda host: factories.append(host))])
        assert factories == []
        qtbot.waitUntil(lambda: not dialog._jobs)
    finally:
        if isValid(dialog):
            dialog.close()
            qtbot.waitUntil(lambda: not isValid(dialog))
    for operation in (captured["port"].snapshot, captured["port"].describe):
        with pytest.raises(RuntimeError, match="inactive"):
            operation()
