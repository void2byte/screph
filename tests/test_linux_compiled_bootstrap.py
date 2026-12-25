"""Native self-reentry must never masquerade as a Python interpreter."""
import builtins
import sys

import pytest

from utils import runtime_detection


@pytest.fixture(params=["linux", "win32"])
def executable(tmp_path, monkeypatch, request):
    path = tmp_path / ("screph.exe" if request.param == "win32" else "screph")
    path.write_bytes(b"\x7fELFfixture")
    path.chmod(0o755)
    monkeypatch.setattr(sys, "platform", request.param)
    monkeypatch.setattr(sys, "executable", "/bundle/python")
    monkeypatch.setattr(sys, "_base_executable", "/builder/python", raising=False)
    monkeypatch.delattr(sys, "__compiled__", raising=False)
    monkeypatch.setattr(builtins, "__nuitka_binary_exe", str(path), raising=False)
    return path


def test_compiled_runtime_uses_trusted_binary_before_child_launch(executable, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["/untrusted/argv0"])
    runtime_detection.configure_compiled_executable(module_globals={"__compiled__": object()})
    assert sys.executable == str(executable)
    assert sys._base_executable == str(executable)


def test_test_lab_reentry_uses_native_binary_after_bootstrap(executable, monkeypatch):
    from pathlib import Path
    from application_test_lab import runtime_commands

    runtime_detection.configure_compiled_executable(module_globals={"__compiled__": object()})
    monkeypatch.setattr(runtime_commands, "packaged", lambda: True)
    arguments = ["--application-test-session", "isolated"]
    assert runtime_commands.application_command(executable.parent, Path(sys.executable), arguments) == [str(executable), *arguments]
    assert runtime_commands.helper_command("encode", ["receipt.json"])[0] == str(executable)


def test_source_python_is_not_rewritten(executable):
    runtime_detection.configure_compiled_executable(module_globals={})
    assert sys.executable == "/bundle/python"
    assert sys._base_executable == "/builder/python"


def test_other_frozen_tools_are_not_treated_as_nuitka(executable, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    runtime_detection.configure_compiled_executable(module_globals={})
    assert sys.executable == "/bundle/python"


def test_unsupported_platform_bootstrap_is_unchanged(executable, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    runtime_detection.configure_compiled_executable(module_globals={"__compiled__": object()})
    assert sys.executable == "/bundle/python"


@pytest.mark.parametrize("value", [None, 123, "relative/screph", "/absent/screph"])
def test_invalid_native_path_fails_before_spawning(executable, monkeypatch, value):
    monkeypatch.setattr(builtins, "__nuitka_binary_exe", value)
    with pytest.raises(RuntimeError, match="native self-reentry"):
        runtime_detection.configure_compiled_executable(module_globals={"__compiled__": object()})
    assert sys.executable == "/bundle/python"


def test_non_executable_native_path_is_rejected(executable, monkeypatch):
    # NTFS chmod does not model POSIX execute permissions in cross-host tests.
    monkeypatch.setattr(runtime_detection.os, "access", lambda path, mode: False)
    with pytest.raises(RuntimeError, match="native self-reentry"):
        runtime_detection.configure_compiled_executable(module_globals={"__compiled__": object()})
