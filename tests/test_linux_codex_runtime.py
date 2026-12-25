"""Explicit native Linux Codex selection without a managed download or wrapper."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from project_core.locking import AdvisoryFileLock, LOCK_FILE_PREFIX
from project_core import locking
from screph_process import platform_support
from runtime.dependencies import codex, codex_discovery
from runtime.dependencies.install_process import InstallProcessResult
from runtime.dependencies.cli import _component_to_dict
from runtime.dependencies.manifest import default_runtime_dependency_manifest
from runtime.dependencies.service import RuntimeDependencyService, RuntimeDependencyServiceError
from runtime.dependencies.state_store import RuntimeDependencyStateStore
from settings_core.stores import get_nested, set_nested


class Settings:
    def __init__(self):
        self.data = {}

    def get_setting(self, key, default=None, **_kwargs):
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


@pytest.fixture
def linux(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    monkeypatch.setattr(codex.platform, "machine", lambda: "x86_64")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "data"))


def elf(path: Path, *, machine=62, executable_type=3) -> Path:
    header = bytearray(64)
    header[:7] = b"\x7fELF\x02\x01\x01"
    header[16:18] = executable_type.to_bytes(2, "little")
    header[18:20] = machine.to_bytes(2, "little")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header)
    path.chmod(0o755)
    return path


def version_process(monkeypatch, *, version=codex.VERSION):
    calls = []

    class Process:
        error_code = None

        def __init__(self, command, **kwargs):
            calls.append((command, kwargs))

        def run(self):
            return InstallProcessResult(0, f"codex-cli {version}\n".encode(), b"", False, None, True)

    monkeypatch.setattr(codex, "InstallProcess", Process)
    return calls


def test_linux_sources_are_explicit_and_have_no_managed_payload(linux):
    component = default_runtime_dependency_manifest().component(codex.COMPONENT_ID)
    assert component.available_sources() == ("global", "custom", "skip")
    assert component.available_sources("macos") == ("skip",)
    assert component.default_settings_for_platform()["selected_source"] == "skip"
    metadata = _component_to_dict(component)
    assert metadata["global_executable_names"] == ["codex"]
    assert metadata["local_path_parts"] == []
    assert metadata["requirement"]["artifacts"] == []


@pytest.mark.parametrize("operation", ["managed", "install", "remove", "select"])
def test_linux_managed_operations_fail_before_runtime_paths_or_writes(linux, monkeypatch, tmp_path, operation):
    settings = Settings()
    monkeypatch.setattr(codex, "runtime_root", lambda: pytest.fail("resolved a managed runtime"))
    actions = {"managed": codex.managed_executable, "install": codex.install,
               "remove": codex.remove, "select": lambda: codex.choose_source(settings, source="local")}
    with pytest.raises(codex.CodexRuntimeError) as error:
        actions[operation]()
    assert error.value.code == "unsupported_platform"
    assert settings.data == {}
    assert not (tmp_path / "data").exists()


def test_linux_global_and_custom_selection_never_fall_back(linux, monkeypatch, tmp_path):
    settings = Settings()
    executable = elf(tmp_path / "native/codex")
    names = []
    monkeypatch.setattr(codex.shutil, "which", lambda name: names.append(name) or str(executable))
    codex.choose_source(settings, source="global")
    assert codex.selected_executable(settings) == executable
    assert names == ["codex"]
    custom = tmp_path / "missing-codex"
    codex.choose_source(settings, custom_path=str(custom))
    assert codex.selected_executable(settings) == custom
    with pytest.raises(codex.CodexRuntimeError, match="missing"):
        codex.probe(codex.selected_executable(settings))
    assert names == ["codex"]


@pytest.mark.parametrize("architecture, machine", [("x86_64", 62), ("aarch64", 183)])
def test_linux_native_probe_checks_host_binary_before_exact_version(linux, monkeypatch, tmp_path, architecture, machine):
    monkeypatch.setattr(codex.platform, "machine", lambda: architecture)
    executable = elf(tmp_path / "codex", machine=machine)
    calls = version_process(monkeypatch)
    assert codex.probe(executable) == codex.VERSION
    assert calls[0][0] == [str(executable), "--version"]
    assert calls[0][1]["cwd"] == executable.parent
    assert calls[0][1]["timeout"] == 5


@pytest.mark.parametrize("payload", [b"#!/bin/sh\nexec node codex.js\n", b"MZ" + bytes(62), bytes(64)])
def test_linux_probe_rejects_shell_node_and_windows_wrappers_without_execution(linux, monkeypatch, tmp_path, payload):
    executable = tmp_path / "codex"
    executable.write_bytes(payload)
    executable.chmod(0o755)
    monkeypatch.setattr(codex, "InstallProcess", lambda *args, **kwargs: pytest.fail("executed a wrapper"))
    with pytest.raises(codex.CodexRuntimeError) as error:
        codex.probe(executable)
    assert error.value.code == "runtime_incompatible"


def test_linux_probe_rejects_missing_execute_permission_and_wrong_architecture(linux, monkeypatch, tmp_path):
    executable = elf(tmp_path / "codex", machine=183)
    monkeypatch.setattr(codex, "InstallProcess", lambda *args, **kwargs: pytest.fail("executed invalid native file"))
    with monkeypatch.context() as patch:
        patch.setattr(codex.os, "access", lambda *_args: False)
        with pytest.raises(codex.CodexRuntimeError, match="not executable"):
            codex.probe(executable)
    with pytest.raises(codex.CodexRuntimeError) as error:
        codex.probe(executable)
    assert error.value.code == "runtime_incompatible"


def test_linux_existing_version_outside_recommendation_is_runnable(linux, monkeypatch, tmp_path):
    executable = elf(tmp_path / "codex")
    version_process(monkeypatch, version="0.158.0")
    assert codex.probe(executable) == "0.158.0"
    assert not codex.is_recommended_version("0.158.0")


@pytest.mark.parametrize("source", ["custom", "global"])
def test_linux_dependency_service_probes_the_selected_native_runtime(linux, monkeypatch, tmp_path, source):
    executable = elf(tmp_path / "codex")
    settings = Settings()
    service = RuntimeDependencyService(settings_manager=settings,
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"))
    monkeypatch.setattr(codex, "managed_executable", lambda *args: pytest.fail("resolved Windows managed executable"))
    monkeypatch.setattr(service, "_global_python_commands", lambda: pytest.fail("looked for ambient Python"))
    monkeypatch.setattr(codex.shutil, "which", lambda name: str(executable) if name == "codex" else None)
    version_process(monkeypatch)
    if source == "custom":
        service.set_component_custom_path(codex.COMPONENT_ID, str(executable))
    else:
        service.set_component_source(codex.COMPONENT_ID, "global")
    service.set_component_enabled(codex.COMPONENT_ID, True)
    snapshot = service.refresh_status(component_ids=(codex.COMPONENT_ID,), save=False)
    state = next(row for row in snapshot.components if row.id == codex.COMPONENT_ID)
    assert state.status == "valid" and state.path == str(executable) and state.version == codex.VERSION
    assert state.local_status == "unavailable" and state.local_path == ""
    assert service.executable_path_for_component(codex.COMPONENT_ID) == str(executable)


def test_linux_saved_windows_source_is_unavailable_without_resolution(linux, monkeypatch):
    settings = Settings()
    settings.set_setting("runtime_dependencies.components", {
        codex.COMPONENT_ID: {"enabled": True, "selected_source": "local"}})
    monkeypatch.setattr(codex, "runtime_root", lambda: pytest.fail("resolved Windows runtime"))
    with pytest.raises(codex.CodexRuntimeError) as error:
        codex.selected_executable(settings)
    assert error.value.code == "unsupported_platform"
    with pytest.raises(RuntimeDependencyServiceError, match="unavailable on linux"):
        RuntimeDependencyService(settings_manager=settings).executable_path_for_component(codex.COMPONENT_ID)


def test_linux_discovery_is_read_only_and_activation_rechecks_path(linux, monkeypatch, tmp_path):
    settings = Settings()
    executable = elf(tmp_path / "native/codex")
    names = []
    monkeypatch.setattr(codex.shutil, "which", lambda name: names.append(name) or str(executable))
    monkeypatch.setattr(codex, "managed_executable", lambda: pytest.fail("discovered a managed installation"))
    version_process(monkeypatch)
    result = codex_discovery.discover_installation(settings)
    assert result.installation == codex_discovery.CodexInstallation(str(executable), codex.VERSION, "global")
    assert names == ["codex"] and settings.data == {}
    monkeypatch.setattr(codex.shutil, "which", lambda name: str(tmp_path / "changed/codex"))
    with pytest.raises(codex.CodexRuntimeError, match="PATH changed"):
        codex_discovery.activate_installation(settings, result.installation)
    assert settings.data == {}


def test_linux_discovery_skips_path_wrapper_and_finds_native_standard_location(linux, monkeypatch, tmp_path):
    settings = Settings()
    wrapper = tmp_path / "bin/codex"
    wrapper.parent.mkdir()
    wrapper.write_bytes(b"#!/bin/sh\nexec node codex.js\n")
    wrapper.chmod(0o755)
    executable = elf(tmp_path / ".local/bin/codex")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(codex.shutil, "which", lambda name: str(wrapper) if name == "codex" else None)
    version_process(monkeypatch)
    result = codex_discovery.discover_installation(settings)
    assert result.installation.executable == str(executable)
    assert result.installation.source == "custom" and settings.data == {}
    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes", lambda: None)
    codex_discovery.activate_installation(settings, result.installation)
    assert codex.selected_executable(settings) == executable


def test_linux_admission_uses_os_lock_and_releases_after_conflict(linux, tmp_path):
    with AdvisoryFileLock(tmp_path / "install.lock", timeout_seconds=0):
        with pytest.raises(codex.CodexRuntimeError) as error:
            with codex.runtime_lock(tmp_path):
                pytest.fail("admitted a conflicting launch")
    assert error.value.code == "runtime_busy"
    with codex.runtime_lock(tmp_path):
        pass
    assert (tmp_path / "install.lock").read_bytes() == LOCK_FILE_PREFIX


def test_linux_admission_never_rewrites_malformed_lock_or_maps_it_to_busy(linux, tmp_path):
    lock_path = tmp_path / "install.lock"
    lock_path.write_bytes(b"foreign lock")
    with pytest.raises(ValueError, match="malformed"):
        with codex.runtime_lock(tmp_path):
            pytest.fail("admitted a malformed lock")
    assert lock_path.read_bytes() == b"foreign lock"


def test_linux_admission_rejects_linked_lock_without_touching_target(linux, tmp_path):
    target = tmp_path / "target.lock"
    target.write_bytes(LOCK_FILE_PREFIX)
    (tmp_path / "install.lock").hardlink_to(target)
    with pytest.raises(ValueError, match="unlinked"):
        with codex.runtime_lock(tmp_path):
            pytest.fail("admitted a linked lock")
    assert target.read_bytes() == LOCK_FILE_PREFIX


@pytest.mark.skipif(os.name != "nt", reason="Windows owns the existing one-byte lock protocol")
def test_windows_admission_keeps_existing_one_byte_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_support, "current_platform", lambda: "windows")
    lock_path = tmp_path / "install.lock"
    lock_path.write_bytes(b"0")
    with codex.runtime_lock(tmp_path):
        pass
    assert lock_path.read_bytes() == b"0"


def test_linux_admission_does_not_map_permissions_to_contention(linux, monkeypatch, tmp_path):
    def denied(_self):
        raise PermissionError("denied")

    monkeypatch.setattr(AdvisoryFileLock, "acquire", denied)
    with pytest.raises(PermissionError, match="denied"):
        with codex.runtime_lock(tmp_path):
            pytest.fail("admitted an unreadable lock")


@pytest.mark.parametrize("failure_errno", [errno.EPERM, errno.EINVAL, errno.ENOLCK, errno.EBADF,
    pytest.param(errno.EACCES, marks=pytest.mark.skipif(os.name == "nt", reason="Windows byte-lock contention uses EACCES"))])
def test_linux_admission_propagates_kernel_lock_failure_and_releases_guard(linux, monkeypatch, tmp_path, failure_errno):
    failure = OSError(failure_errno, "kernel rejected lock")

    def reject(_stream, *, blocking):
        assert blocking is False
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(locking, "_lock_byte", reject)
        with pytest.raises(OSError) as error:
            with codex.runtime_lock(tmp_path):
                pytest.fail("admitted a kernel lock failure")
        assert error.value is failure
    with codex.runtime_lock(tmp_path):
        pass


def test_linux_admission_maps_kernel_contention_and_releases_guard(linux, monkeypatch, tmp_path):
    def held(_stream, *, blocking):
        assert blocking is False
        raise BlockingIOError(errno.EAGAIN, "already locked")

    with monkeypatch.context() as patch:
        patch.setattr(locking, "_lock_byte", held)
        with pytest.raises(codex.CodexRuntimeError) as error:
            with codex.runtime_lock(tmp_path):
                pytest.fail("admitted a kernel lock conflict")
        assert error.value.code == "runtime_busy"
    with codex.runtime_lock(tmp_path):
        pass


def test_linux_runtime_card_selects_native_file_and_hides_managed_actions(linux, monkeypatch, tmp_path, qtbot):
    from PySide6.QtCore import QEvent, Qt
    from runtime.dependencies.codex_widget import CodexRuntimeCard, QFileDialog

    settings = Settings()
    executable = elf(tmp_path / "codex")
    version_process(monkeypatch)
    monkeypatch.setattr(codex.shutil, "which", lambda *_args: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes", lambda: None)
    filters = []

    def choose_file(_parent, _title, _directory, file_filter):
        filters.append(file_filter)
        return str(executable), ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose_file)
    monkeypatch.setattr(codex, "install", lambda **kwargs: pytest.fail("installed a managed runtime"))
    card = CodexRuntimeCard(settings)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: card.controller.discovery is not None and not card.controller.jobs.is_running)
    assert [card.source.itemData(index) for index in range(card.source.count())] == ["global", "custom", "skip"]
    assert card.install_button.isHidden() and card.remove_button.isHidden()
    assert "установите Codex для Screph" not in card.status.text()
    qtbot.mouseClick(card.browse_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card.controller.jobs.is_running and bool(card.controller.discovery.installation))
    assert card.source.currentData() == "custom" and card.path.text() == str(executable)
    assert "*.exe" not in filters[0] and "codex.exe" not in filters[0]
    card.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert [card.source.itemData(index) for index in range(card.source.count())] == ["global", "custom", "skip"]
    assert card.source.currentData() == "custom" and card.install_button.isHidden()
