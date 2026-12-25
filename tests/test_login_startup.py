from pathlib import Path
import json

import pytest

from gui import login_startup
from gui.login_startup import LoginStartupService, RUN_KEY, VALUE_NAME


class FakeKey:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeRegistry:
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_QUERY_VALUE = 2
    KEY_SET_VALUE = 4
    REG_SZ = 1

    def __init__(self):
        self.value = None
        self.writes = []
        self.failure = None
        self.read_failure = None
        self.drop_write = False
        self.on_create = None

    def OpenKey(self, hive, path, reserved, access):
        assert hive is self.HKEY_CURRENT_USER
        assert path == RUN_KEY
        if self.read_failure:
            raise self.read_failure
        return FakeKey()

    def CreateKeyEx(self, hive, path, reserved, access):
        self.writes.append("create")
        if self.failure:
            raise self.failure
        if self.on_create:
            self.on_create()
        return self.OpenKey(hive, path, reserved, access)

    def QueryValueEx(self, key, name):
        assert name == VALUE_NAME
        if self.value is None:
            raise FileNotFoundError
        return self.value

    def SetValueEx(self, key, name, reserved, kind, value):
        assert name == VALUE_NAME
        if self.failure:
            raise self.failure
        self.writes.append("set")
        if not self.drop_write:
            self.value = (value, kind)

    def DeleteValue(self, key, name):
        assert name == VALUE_NAME
        if self.failure:
            raise self.failure
        self.writes.append("delete")
        self.value = None


@pytest.fixture
def service(tmp_path):
    executable = tmp_path / "Screph path $with ' punctuation" / "screph.exe"
    executable.parent.mkdir()
    executable.touch()
    registry = FakeRegistry()
    instance = LoginStartupService(platform="win32", registry=registry,
                                   argv=(str(executable), "--mode", "prod"))
    return instance, registry, executable


def test_status_reads_do_not_write_and_explicit_toggle_roundtrips(service):
    instance, registry, executable = service
    disabled = instance.status()
    assert disabled["supported"] and not disabled["enabled"]
    assert disabled["error"] == ""
    assert disabled["command"] == f'"{executable}" --mode prod'
    assert registry.writes == []
    assert instance.set_enabled(True)["enabled"]
    assert registry.value == (disabled["command"], registry.REG_SZ)
    assert not instance.set_enabled(False)["enabled"]
    assert registry.value is None


def test_disabled_toggle_does_not_create_registry_key(service):
    instance, registry, _ = service
    assert not instance.set_enabled(False)["enabled"]
    assert registry.writes == []


@pytest.mark.parametrize("entry", [("unknown.exe --arg", 1), ("untrusted", 2), (17, 4)])
def test_foreign_and_unknown_entries_are_never_modified(service, entry):
    instance, registry, _ = service
    registry.value = entry
    for enabled in (True, False):
        result = instance.set_enabled(enabled)
        assert not result["enabled"]
        assert "another command" in result["error"]
        assert registry.value == entry
    assert registry.writes == []


def test_stale_owned_entry_can_be_disabled_but_not_enabled(service):
    instance, registry, executable = service
    assert instance.set_enabled(True)["enabled"]
    executable.unlink()
    registry.writes.clear()
    stale = instance.status()
    assert stale["registered"] and not stale["enabled"]
    assert "unavailable" in stale["error"]
    assert not instance.set_enabled(True)["enabled"]
    assert registry.writes == []
    assert not instance.set_enabled(False)["registered"]
    assert registry.value is None


def test_foreign_stale_entry_is_preserved(service, tmp_path):
    instance, registry, _ = service
    registry.value = (f'"{tmp_path / "missing" / "screph.exe"}" --mode prod', 1)
    assert "another command" in instance.set_enabled(True)["error"]
    assert registry.writes == []


def test_permission_failure_reports_actual_existing_state(service):
    instance, registry, _ = service
    assert instance.set_enabled(True)["enabled"]
    registry.failure = PermissionError("denied")
    result = instance.set_enabled(False)
    assert result["enabled"]
    assert "denied" in result["error"]


def test_registry_read_failure_prevents_write(service):
    instance, registry, _ = service
    registry.read_failure = PermissionError("read denied")
    result = instance.set_enabled(True)
    assert not result["enabled"]
    assert "read denied" in result["error"]
    assert registry.writes == []


def test_failed_write_readback_is_not_reported_as_enabled(service):
    instance, registry, _ = service
    registry.drop_write = True
    result = instance.set_enabled(True)
    assert not result["enabled"]
    assert "did not retain" in result["error"]


def test_command_changed_after_initial_read_is_not_overwritten(service):
    instance, registry, _ = service
    registry.on_create = lambda: setattr(registry, "value", ("foreign.exe", 1))
    assert "another command" in instance.set_enabled(True)["error"]
    assert "set" not in registry.writes
    assert registry.value == ("foreign.exe", 1)


def test_other_platform_never_reads_or_writes_registry(service):
    _, registry, executable = service
    registry.read_failure = AssertionError("should not read")
    instance = LoginStartupService(platform="linux", registry=registry, argv=(str(executable),))
    for result in (instance.status(), instance.set_enabled(True), instance.set_enabled(False)):
        assert not result["supported"]
        assert not result["enabled"]
    assert registry.writes == []


def test_source_command_uses_same_environment_pythonw_and_absolute_main(tmp_path, monkeypatch):
    python = tmp_path / "Python environment" / "python.exe"
    python.parent.mkdir()
    python.touch()
    pythonw = python.with_name("pythonw.exe")
    pythonw.touch()
    monkeypatch.setattr(login_startup.sys, "executable", str(python))
    monkeypatch.setattr(login_startup, "is_packaged_runtime", lambda **kw: False)
    registry = FakeRegistry()
    instance = LoginStartupService(platform="win32", registry=registry)
    command = instance.status()["command"]
    assert command.startswith(f'"{pythonw}" ')
    assert str(Path(login_startup.__file__).resolve().parents[1] / "main.py") in command
    assert command.endswith("--mode dev")
    assert instance.set_enabled(True)["enabled"]


def test_packaged_command_uses_actual_application_not_source(tmp_path, monkeypatch):
    executable = tmp_path / "Installed Screph" / "screph.exe"
    executable.parent.mkdir()
    executable.touch()
    monkeypatch.setattr(login_startup.sys, "executable", str(executable))
    monkeypatch.delattr(login_startup.builtins, "__nuitka_binary_exe", raising=False)
    monkeypatch.setattr(login_startup, "is_packaged_runtime", lambda **kw: True)
    instance = LoginStartupService(platform="win32", registry=FakeRegistry())
    result = instance.set_enabled(True)
    assert result["enabled"]
    assert result["command"] == f'"{executable}" --mode prod'


def test_nuitka_binary_path_takes_precedence_over_python_placeholder(tmp_path, monkeypatch):
    executable = tmp_path / "screph.exe"
    executable.touch()
    monkeypatch.setattr(login_startup.sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(login_startup.builtins, "__nuitka_binary_exe", str(executable), raising=False)
    monkeypatch.setattr(login_startup, "is_packaged_runtime", lambda **kw: True)
    assert LoginStartupService(platform="win32", registry=FakeRegistry()).status()["command"] == f'"{executable}" --mode prod'


@pytest.mark.parametrize("argv", [("relative.exe",), ('bad"path.exe',), ("bad\npath.exe",), ("C:/" + "x" * 260 + ".exe",)])
def test_unavailable_invalid_or_overlong_command_never_registers(argv):
    registry = FakeRegistry()
    result = LoginStartupService(platform="win32", registry=registry, argv=argv).set_enabled(True)
    assert not result["enabled"]
    assert result["error"]
    assert registry.writes == []


@pytest.mark.build_tooling
def test_uninstaller_removes_only_exact_owned_command_after_success(qapp):
    from PySide6.QtQml import QJSEngine

    script = (Path(__file__).resolve().parents[1] / "installer/packages/com.screph.boteye/meta/installscript.qs").read_text(encoding="utf-8")
    engine = QJSEngine()
    result = engine.evaluate("var calls = []; var QInstaller = {Success: 0}; var installer = {"
                             "status: 0, toNativeSeparators: function(v) {return v.replace(/\\//g, '\\\\');},"
                             "execute: function() {calls.push(Array.prototype.slice.call(arguments)); return ['',0];},"
                             "setValue: function() {}};\n" + script)
    assert not result.isError(), result.toString()
    target = r"C:\Users\Test $name's\Screph"
    result = engine.evaluate("uninstallTargetDir = " + json.dumps(target) + "; removeUserDataOnUninstall = false; Component.prototype.onUninstallationFinished(); JSON.stringify(calls);")
    assert not result.isError(), result.toString()
    calls = json.loads(result.toString())
    assert len(calls) == 1
    command = calls[0][1][-1]
    assert '$expected = \'"C:\\Users\\Test $name\'\'s\\Screph\\app\\screph.exe" --mode prod\'' in command
    assert "[System.StringComparison]::Ordinal" in command
    assert "$startupKey.DeleteValue('Screph', $false)" in command
    assert "GetValueKind('Screph')" in command
    result = engine.evaluate("calls = []; installer.status = 1; Component.prototype.onUninstallationFinished(); calls.length")
    assert result.toInt() == 0
