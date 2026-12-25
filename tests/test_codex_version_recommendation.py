"""Codex version advice does not replace executable and protocol validation."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from runtime.dependencies import codex, codex_discovery
from runtime.dependencies.install_process import InstallProcessResult


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    executable = tmp_path / "codex.exe"
    executable.write_bytes(b"fixture")
    state = SimpleNamespace(executable=executable, output=b"codex-cli 0.160.0\n", returncode=0)
    monkeypatch.setattr(codex.platform_support, "current_platform", lambda: "windows")

    class VersionProcess:
        error_code = None

        def __init__(self, command, **kwargs):
            assert command == [str(executable), "--version"]

        def run(self):
            return InstallProcessResult(state.returncode, state.output, b"", False, None, True)

    monkeypatch.setattr(codex, "InstallProcess", VersionProcess)
    return state


@pytest.mark.parametrize("version", [
    "0.158.0", "0.159.2", "0.159.3", "0.160.0", "1.0.0",
    "0.160.0-alpha.2", "0.160.0+build.7", "1.0.0-beta.2+sha.abc123",
])
def test_native_versions_remain_runnable_with_exact_recommendation(runtime, version):
    runtime.output = f"codex-cli {version}\n".encode()
    assert codex.probe(runtime.executable) == version
    assert codex.is_recommended_version(version) is (version == codex.VERSION)


@pytest.mark.parametrize("output", [
    b"", b"another-cli 0.160.0", b"codex-cli unknown", b"codex-cli 0.160",
    b"codex-cli 01.160.0", b"codex-cli 0.160.0-01", b"codex-cli 0.160.0-alpha..2",
    b"codex-cli 0.160.0+", b"codex-cli 0.160.0\nextra output",
])
def test_malformed_version_is_still_rejected(runtime, output):
    runtime.output = output
    with pytest.raises(codex.CodexRuntimeError) as error:
        codex.probe(runtime.executable)
    assert error.value.code == "runtime_incompatible"


def test_nonzero_version_command_is_still_rejected(runtime):
    runtime.returncode = 1
    with pytest.raises(codex.CodexRuntimeError):
        codex.probe(runtime.executable)


def test_selected_other_version_is_discovered_and_activated_without_replacement(runtime, monkeypatch):
    class Settings:
        def __init__(self):
            self.values = {}

        def get_setting(self, key, default=None, **kwargs):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value
            return True

    settings = Settings()
    codex.choose_source(settings, custom_path=str(runtime.executable))
    monkeypatch.setattr(codex.shutil, "which", lambda _: pytest.fail("replaced the selected runtime"))
    result = codex_discovery.discover_installation(settings)
    assert result.error_code == ""
    assert result.installation == codex_discovery.CodexInstallation(
        str(runtime.executable), "0.160.0", "custom"
    )
    codex_discovery.activate_installation(settings, result.installation)
    assert codex.selected_executable(settings) == runtime.executable


@pytest.mark.parametrize("protocol_fails", [False, True])
def test_shared_host_admits_other_version_but_preserves_protocol_failure(runtime, monkeypatch, tmp_path, protocol_fails):
    from runtime.agent_hosts.codex import service
    from runtime.agent_hosts.codex.errors import CodexError

    monkeypatch.setattr(service, "_hosts", {})
    monkeypatch.setattr(service, "_publications", {})
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)

    class Rpc:
        running = True
        pid = 42

        def __init__(self):
            self.requests = []

        def observe(self, callback):
            self.observer = callback

        def request(self, method, params=None, **kwargs):
            self.requests.append(method)
            if protocol_fails:
                raise CodexError("Initialize is not supported", code="protocol_error")
            return {}

        def notify(self, method, params=None):
            self.requests.append(method)

        def close(self):
            self.running = False
            return True

    rpc = Rpc()

    def factory(command, **kwargs):
        assert command[0] == str(runtime.executable)
        return rpc

    try:
        if protocol_fails:
            with pytest.raises(CodexError) as error:
                service.get_host(executable=runtime.executable, home=tmp_path / "home", client_factory=factory)
            assert error.value.code == "protocol_error"
            assert not rpc.running and not service._hosts
        else:
            host = service.get_host(executable=runtime.executable, home=tmp_path / "home", client_factory=factory)
            assert host.running and rpc.requests == ["initialize", "initialized"]
    finally:
        service.shutdown_all()
    assert not rpc.running
