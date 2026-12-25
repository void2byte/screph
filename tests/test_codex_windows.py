from __future__ import annotations

from ui_common import notifications

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import zstandard

from runtime.dependencies import codex
from runtime.dependencies.install_process import InstallProcess, InstallProcessResult
from settings_core.stores import get_nested, set_nested


class Settings:
    def __init__(self):
        self.data = {}

    def get_setting(self, key, default=None, **kwargs):
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


@pytest.mark.parametrize("error_code,cancelled", [
    ("install_process_timeout", False),
    ("install_stdout_limit", False),
    ("install_output_limit", False),
    (None, True),
])
def test_version_probe_rejects_failed_process_even_with_valid_output(tmp_path, monkeypatch, error_code, cancelled):
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    monkeypatch.setattr(codex.platform_support, "current_platform", lambda: "windows")

    class Process:
        error_code = None

        def __init__(self, command, **kwargs):
            assert command == [str(executable), "--version"]
            assert kwargs == dict(cwd=executable.parent, timeout=5, cleanup_seconds=2,
                                  max_stdout_bytes=4096, max_stderr_bytes=4096, max_output_bytes=8192)

        def run(self):
            return InstallProcessResult(0, b"codex-cli 0.159.2\n", b"", cancelled, error_code, True)

    monkeypatch.setattr(codex, "InstallProcess", Process)
    with pytest.raises(codex.CodexRuntimeError, match="Cannot inspect") as error:
        codex.probe(executable)
    assert error.value.primary_error_code == error_code


@pytest.mark.parametrize("cleanup_completes", [False, True])
def test_version_probe_retries_only_original_cleanup_and_retains_pending_owner(tmp_path, monkeypatch, cleanup_completes):
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    monkeypatch.setattr(codex.platform_support, "current_platform", lambda: "windows")
    made = []

    class Process:
        cleanup_attempts = 0
        error_code = None

        def __init__(self, *args, **kwargs):
            made.append(self)

        def run(self):
            return InstallProcessResult(0, b"codex-cli 0.159.2\n", b"", False, None, False)

        def finish_cleanup(self):
            self.cleanup_attempts += 1
            return cleanup_completes

    monkeypatch.setattr(codex, "InstallProcess", Process)
    if cleanup_completes:
        assert codex.probe(executable) == codex.VERSION
    else:
        with pytest.raises(codex.CodexRuntimeError) as error:
            codex.probe(executable)
        assert error.value.code == "runtime_probe_cleanup_pending"
        assert error.value.probe_process is made[0]
    assert len(made) == 1 and made[0].cleanup_attempts == 1


def test_version_probe_rejects_error_observed_while_retrying_cleanup(tmp_path, monkeypatch):
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    monkeypatch.setattr(codex.platform_support, "current_platform", lambda: "windows")

    class Process:
        error_code = None

        def __init__(self, *args, **kwargs):
            pass

        def run(self):
            return InstallProcessResult(0, b"codex-cli 0.159.2\n", b"", False, None, False)

        def finish_cleanup(self):
            self.error_code = "install_output_limit"
            return True

    monkeypatch.setattr(codex, "InstallProcess", Process)
    with pytest.raises(codex.CodexRuntimeError, match="Cannot inspect") as error:
        codex.probe(executable)
    assert error.value.primary_error_code == "install_output_limit"


@pytest.mark.skipif(sys.platform != "win32", reason="Native Windows inherited pipe regression")
def test_version_probe_drains_inherited_pipe_under_original_process_tree(tmp_path, monkeypatch):
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    made = []
    # The root exits successfully while its child keeps stdout/stderr open.
    # subprocess.run would wait for that child's EOF, then join forever during
    # timeout cleanup. The existing tree owner must stop/drain that child.
    script = (
        "import subprocess,sys; "
        "subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(30)'], "
        "stdout=sys.stdout,stderr=sys.stderr); "
        "print('codex-cli 0.159.2',flush=True)"
    )

    def factory(command, **kwargs):
        assert command == [str(executable), "--version"]
        child = InstallProcess([sys.executable, "-I", "-c", script], **kwargs)
        made.append(child)
        return child

    monkeypatch.setattr(codex, "InstallProcess", factory)
    started = time.monotonic()
    assert codex.probe(executable) == codex.VERSION
    assert time.monotonic() - started < 9
    assert len(made) == 1 and made[0].cleanup_complete
    assert made[0]._owner.cleanup_complete


def archive(tmp_path, members):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    path = tmp_path / "test.tar.zst"
    path.write_bytes(zstandard.ZstdCompressor().compress(data.getvalue()))
    return path


@pytest.mark.parametrize("name", ["../escape", "/escape", "C:/escape", "bin/con.txt", "bin/x:stream", "bin/x."])
def test_extract_rejects_windows_escape_paths(tmp_path, name):
    path = archive(tmp_path, {name: b"bad"})
    destination = tmp_path / "extracted"
    destination.mkdir()
    with pytest.raises(codex.CodexRuntimeError, match="Unsafe"):
        codex._extract(path, destination)


def test_install_atomic_repair_cancel_integrity_and_remove(tmp_path, monkeypatch):
    from utils import server_client

    root = tmp_path / "runtime"
    files = {name: b"fixture" for name in (
        "bin/codex.exe", "bin/codex-code-mode-host.exe", "codex-path/rg.exe",
        "codex-resources/codex-command-runner.exe", "codex-resources/codex-windows-sandbox-setup.exe")}
    files["codex-package.json"] = json.dumps({"layoutVersion": 1, "version": codex.VERSION,
        "target": codex.TARGET, "variant": "codex", "entrypoint": "bin/codex.exe"}).encode()
    path = archive(tmp_path, files)
    monkeypatch.setattr(codex, "SIZE", path.stat().st_size)
    monkeypatch.setattr(codex, "SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(codex, "probe", lambda path: codex.VERSION)
    response = SimpleNamespace(url="https://release-assets.githubusercontent.com/codex-package", status_code=200,
        headers={"Content-Length": str(path.stat().st_size)}, raise_for_status=lambda: None,
        iter_content=lambda **kwargs: iter([path.read_bytes()]))
    with monkeypatch.context() as patch:
        patch.setattr(server_client, "_request_once", lambda *args, **kwargs: nullcontext(response))
        first = Path(codex.install(root=root))
    descriptor = (root / "active.json").read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(codex, "probe", lambda path: "0.160.0")
        with pytest.raises(codex.CodexRuntimeError, match="package version mismatch"):
            codex.install(root=root, archive_path=path)
    assert first.is_file() and (root / "active.json").read_bytes() == descriptor
    with pytest.raises(codex.CodexRuntimeError, match="cancelled"):
        codex.install(root=root, archive_path=path, cancelled=lambda: True)
    assert (root / "active.json").read_bytes() == descriptor
    path.write_bytes(b"tampered")
    with pytest.raises(codex.CodexRuntimeError, match="checksum"):
        codex.install(root=root, archive_path=path)
    assert first.is_file() and (root / "active.json").read_bytes() == descriptor
    path = archive(tmp_path, files)
    real_replace = codex.os.replace
    def fail_activation(source, destination):
        if Path(destination) == root / "active.json":
            raise PermissionError("activation denied")
        return real_replace(source, destination)
    with monkeypatch.context() as patch:
        patch.setattr(codex.os, "replace", fail_activation)
        with pytest.raises(PermissionError, match="activation denied"):
            codex.install(root=root, archive_path=path)
    assert first.is_file() and (root / "active.json").read_bytes() == descriptor
    second = Path(codex.install(root=root, archive_path=path))
    assert second != first and second.is_file() and not first.exists()
    assert codex.managed_executable(root) == second
    (second.parent / "codex-code-mode-host.exe").unlink()
    with pytest.raises(codex.CodexRuntimeError, match="incomplete"):
        codex.managed_executable(root)
    assert not list(root.glob(".staging-*"))
    account = tmp_path / "account"
    account.mkdir()
    (account / "history.jsonl").write_text("keep")
    codex.remove(root=root)
    assert list(root.iterdir()) == [root / "install.lock"]
    assert (account / "history.jsonl").read_text() == "keep"


def test_install_admission_rejects_concurrent_launch(tmp_path):
    errors = []
    with codex.runtime_lock(tmp_path):
        def launch():
            try:
                with codex.runtime_lock(tmp_path):
                    pytest.fail("concurrent lock accepted")
            except codex.CodexRuntimeError as exc:
                errors.append(exc.code)
        worker = threading.Thread(target=launch)
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive()
    assert errors == ["runtime_busy"]


def test_explicit_runtime_source_has_no_path_fallback(tmp_path, monkeypatch):
    settings = Settings()
    monkeypatch.setattr(codex, "runtime_root", lambda: tmp_path)
    monkeypatch.setattr(codex.shutil, "which", lambda _: "C:/global/codex.exe")
    with pytest.raises(codex.CodexRuntimeError) as exc:
        codex.selected_executable(settings)
    assert exc.value.code == "runtime_disabled"
    codex.choose_source(settings)
    assert codex.selected_executable(settings) == tmp_path / "not-installed/bin/codex.exe"
    codex.choose_source(settings, custom_path=str(tmp_path / "custom/codex.exe"))
    assert codex.selected_executable(settings) == tmp_path / "custom/codex.exe"



def test_runtime_cards_share_job_and_survive_widget_close(qtbot, tmp_path, monkeypatch):
    from llm.core import chatgpt
    from runtime.dependencies.codex_widget import CodexRuntimeCard
    settings = Settings()
    monkeypatch.setattr(codex, "runtime_root", lambda: tmp_path)
    monkeypatch.setattr(chatgpt, "release_idle_chatgpt_runtimes", lambda: None)
    started = threading.Event()
    def install(**kwargs):
        started.set()
        while not kwargs["cancelled"]():
            threading.Event().wait(0.01)
    monkeypatch.setattr(codex, "install", install)
    first, second = CodexRuntimeCard(settings), CodexRuntimeCard(settings)
    qtbot.addWidget(second)
    assert first.controller is second.controller
    first.install_button.click()
    qtbot.waitUntil(started.is_set)
    assert not second.install_button.isEnabled()
    first.deleteLater()
    second.cancel_button.click()
    qtbot.waitUntil(lambda: not second.controller.jobs.is_running)
    assert second.install_button.isEnabled()


def test_install_button_selects_runtime_and_notifies_on_gui_thread(qtbot, tmp_path, monkeypatch):
    from llm.core import chatgpt
    from runtime.dependencies.codex_widget import CodexRuntimeCard
    from runtime.dependencies.service import RuntimeDependencyService
    from runtime.dependencies.state_store import RuntimeDependencyComponentState, RuntimeDependencySnapshot
    from runtime.dependencies.subscriptions import get_runtime_dependency_subscription_hub

    settings = Settings()
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    monkeypatch.setattr(chatgpt, "release_idle_chatgpt_runtimes", lambda: None)
    monkeypatch.setattr(codex, "managed_executable", lambda: executable)
    monkeypatch.setattr(codex, "install", lambda **kwargs: str(executable))
    monkeypatch.setattr(RuntimeDependencyService, "refresh_status", lambda *args, **kwargs:
                        RuntimeDependencySnapshot(components=(RuntimeDependencyComponentState(
                            id=codex.COMPONENT_ID, title="Codex", group="code_tools", feature_gate="",
                            selected_source="local", effective_source="local", status="valid",
                            local_status="valid", global_status="missing", version=codex.VERSION, path=str(executable),
                        ),)))
    notifications = []
    subscription = get_runtime_dependency_subscription_hub().subscribe(
        lambda snapshot: notifications.append(threading.get_ident()))
    try:
        card = CodexRuntimeCard(settings)
        qtbot.addWidget(card)
        card.install_button.click()
        qtbot.waitUntil(lambda: not card.controller.jobs.is_running)
        assert codex.selected_executable(settings) == executable
        assert card.source.currentData() == "local"
        assert notifications == [threading.get_ident()]
        assert card.install_button.isEnabled()
    finally:
        subscription.unsubscribe()


def test_global_codex_check_does_not_install_and_install_failure_is_visible(qtbot, tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    from runtime.dependencies.codex_widget import CodexRuntimeCard
    from runtime.dependencies.service import RuntimeDependencyService
    from runtime.dependencies.state_store import RuntimeDependencyComponentState, RuntimeDependencySnapshot
    from runtime.dependencies.codex_discovery import CodexDiscovery, CodexInstallation

    settings = Settings()
    policy = RuntimeDependencyService(settings_manager=settings)
    policy.set_component_source(codex.COMPONENT_ID, "global")
    policy.set_component_enabled(codex.COMPONENT_ID, True)
    executable = tmp_path / "existing/codex.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"fixture")
    monkeypatch.setattr(codex.shutil, "which", lambda name: str(executable))
    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes", lambda: None)
    checked, installed, alerts = [], [], []
    monkeypatch.setattr(codex, "probe", lambda path: checked.append(path) or codex.VERSION)
    monkeypatch.setattr("runtime.dependencies.codex_widget.discover_installation", lambda *args, **kwargs:
                        CodexDiscovery(CodexInstallation(str(executable), codex.VERSION, "global")))
    monkeypatch.setattr(RuntimeDependencyService, "refresh_status", lambda *args, **kwargs:
        RuntimeDependencySnapshot(components=(RuntimeDependencyComponentState(
            id=codex.COMPONENT_ID, title="Codex", group="code_tools", feature_gate="",
            selected_source="global", effective_source="global", status="valid",
            local_status="missing", global_status="valid", version=codex.VERSION, path=str(executable),
        ),)))

    def fail_install(**kwargs):
        installed.append(True)
        raise codex.CodexRuntimeError("Fixture download failed.")

    monkeypatch.setattr(codex, "install", fail_install)
    monkeypatch.setattr(notifications, "warning", lambda parent, title, text: alerts.append(text))
    card = CodexRuntimeCard(settings)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: card.controller.discovery is not None and not card.controller.jobs.is_running)
    qtbot.mouseClick(card.advanced_toggle, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(card.check_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card.controller.jobs.is_running)
    assert checked == [executable] and not installed and not alerts
    assert codex.VERSION in card.status.text()
    assert card.path.text() == str(executable.resolve())
    qtbot.mouseClick(card.install_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(alerts))
    assert alerts == ["Fixture download failed."]
    assert card.status.text() == alerts[0]
    assert policy.load_policy()[codex.COMPONENT_ID]["selected_source"] == "global"


@pytest.mark.parametrize("relative_path", [
    ".codex/packages/standalone/current/bin/codex.exe",
    "AppData/Local/Programs/OpenAI/Codex/bin/codex.exe",
    ".vscode/extensions/openai.chatgpt-26.9-win32-x64/bin/windows-x86_64/codex.exe",
    "AppData/Roaming/npm/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/codex/codex.exe",
])
def test_discovery_finds_standard_install_without_mutating_settings(tmp_path, monkeypatch, relative_path):
    from runtime.dependencies.codex_discovery import activate_installation, discover_installation

    settings = Settings()
    executable = tmp_path / relative_path
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"fixture")
    incompatible = tmp_path / "other-tool/codex.exe"
    incompatible.parent.mkdir()
    incompatible.write_bytes(b"other tool")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData/Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData/Roaming"))
    monkeypatch.setattr(codex, "managed_executable", lambda: tmp_path / "missing/codex.exe")
    monkeypatch.setattr(codex.shutil, "which", lambda name: str(incompatible) if name == "codex.exe" else None)
    probes = []
    class VersionProcess:
        error_code = None

        def __init__(self, command, **kwargs):
            probes.append(command)
            assert command[1:] == ["--version"]
            self.command = command

        def run(self):
            output = b"another-cli 0.999.0" if self.command[0] == str(incompatible) else b"codex-cli 0.159.2"
            return InstallProcessResult(0, output, b"", False, None, True)

    monkeypatch.setattr(codex, "InstallProcess", VersionProcess)
    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes", lambda: None)
    result = discover_installation(settings)
    assert result.installation.executable == str(executable)
    assert result.installation.source == "custom" and result.installation.version == codex.VERSION
    assert settings.data == {}  # Discovery does not enable a runtime or change the user's source.
    activate_installation(settings, result.installation)
    assert codex.selected_executable(settings) == executable
    assert len(probes) == 3  # Invalid PATH tool, discovered version, then revalidation on connect.


def test_ide_tab_exposes_codex_without_codegen_runtime(qtbot, monkeypatch):
    from gui import ide_interaction_tab
    from gui import base_tab
    from PySide6.QtCore import QObject, Signal
    from llm.core.chatgpt import close_chatgpt_services
    class Translator(QObject):
        language_changed = Signal()
    translator = Translator()
    monkeypatch.setattr(base_tab, "get_translation_manager", lambda _settings: translator)
    monkeypatch.setattr(ide_interaction_tab, "is_codegen_mode_available", lambda: False)
    settings = Settings()
    settings.set_setting("code.mode", "codex_cli")
    settings.set_setting("ide.selected_ide", "codex_cli")
    tab = ide_interaction_tab.IdeInteractionTab(settings)
    qtbot.addWidget(tab)
    assert tab.code_mode_combo.findData("codex_cli") >= 0
    assert tab.ide_combo.findData("codex_cli") >= 0
    assert not tab.codex_cli_group.isHidden()
    tab.retranslate_ui()
    close_chatgpt_services()


def test_codex_remove_target_is_the_managed_runtime_not_selected_custom_path(tmp_path, monkeypatch):
    from runtime.dependencies.installer import RuntimeDependencyInstaller, RuntimeDependencyInstallTarget
    from runtime.dependencies.artifacts import RuntimeArtifactRequirement
    monkeypatch.setattr(codex, "runtime_root", lambda: tmp_path / "runtime")
    installer = RuntimeDependencyInstaller()
    monkeypatch.setattr(installer, "_assert_runtime_owned_path", lambda path: None)
    target = RuntimeDependencyInstallTarget(component_id=codex.COMPONENT_ID, title="Codex", status="valid",
        requirement=RuntimeArtifactRequirement(component_id=codex.COMPONENT_ID), target_path="C:/custom/codex.exe")
    assert installer._remove_paths_for_target(target) == (tmp_path / "runtime",)


def test_cached_dependency_snapshot_exposes_new_codex_without_probing(tmp_path, monkeypatch):
    from dataclasses import replace
    from runtime.dependencies.service import RuntimeDependencyService
    from runtime.dependencies.state_store import RuntimeDependencyStateStore
    service = RuntimeDependencyService(settings_manager=Settings(),
        state_store=RuntimeDependencyStateStore(tmp_path / "state.json"))
    current = service.load_snapshot()
    service.state_store.save(replace(current, components=tuple(
        item for item in current.components if item.id != codex.COMPONENT_ID)))
    monkeypatch.setattr(codex, "probe", lambda path: pytest.fail("cached snapshot must not probe"))
    snapshot = service.load_snapshot()
    component = next(item for item in snapshot.components if item.id == codex.COMPONENT_ID)
    assert not component.enabled and component.status == "skipped"
    assert component.local_status == "unknown"
