from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ide_interaction.agent_handoff_v2.errors import InvalidContractError
from ide_interaction.agent_handoff_v2.verification import (
    HostVerificationExecutor,
    PYTHON_SYNTAX_CHECK_SCRIPT,
    VerificationCommandResolver,
)


@pytest.mark.parametrize("broken", [False, True])
def test_explicit_project_environment_owns_verification_without_fallback(tmp_path, monkeypatch, broken):
    interpreter = tmp_path / "python.exe"
    interpreter.write_bytes(b"interpreter")
    def project_environment(_path):
        if broken:
            raise ValueError("Project environment integrity failed")
        return [str(interpreter)]
    monkeypatch.setattr("screen_selector.selector.persistence.project_python_environment_adapter.project_python_command_for_path", project_environment)
    def forbidden(*args, **kwargs):
        raise AssertionError("A declared project environment must not fall back to script.runtime")
    monkeypatch.setattr("runtime.dependencies.RuntimeDependencyService.python_command_for_component", forbidden)
    result = VerificationCommandResolver().resolve(language="python", primary_file="main.py", workspace=tmp_path)
    assert result.available is not broken
    if not broken:
        assert result.contract["argv"][0] == str(interpreter)


def test_verification_resolver_uses_configured_script_runtime(
    monkeypatch,
    tmp_path,
):
    executable = tmp_path / "managed-python.exe"
    executable.write_bytes(b"runtime")

    monkeypatch.setattr(
        "runtime.dependencies.RuntimeDependencyService.python_command_for_component",
        lambda self, component_id: [str(executable)],
    )

    result = VerificationCommandResolver(settings_manager=object()).resolve(
        language="python",
        primary_file="main.py",
        workspace=tmp_path,
    )

    assert result.available is True
    assert result.contract == {
        "kind": "command",
        "purpose": "python_syntax_compile",
        "argv": [
            str(executable.resolve()),
            "-I",
            "-S",
            "-B",
            "-c",
            PYTHON_SYNTAX_CHECK_SCRIPT,
            "main.py",
        ],
        "cwd": "workspace://",
        "timeout_seconds": 60,
        "required": True,
    }


def test_verification_resolver_rejects_windowsapps_stub(
    monkeypatch,
    tmp_path,
):
    stub = tmp_path / "Microsoft" / "WindowsApps" / "python.exe"
    stub.parent.mkdir(parents=True)
    stub.write_bytes(b"stub")
    monkeypatch.setattr(
        "runtime.dependencies.RuntimeDependencyService.python_command_for_component",
        lambda self, component_id: [str(stub)],
    )

    result = VerificationCommandResolver().resolve(
        language="python",
        primary_file="main.py",
        workspace=tmp_path,
    )

    assert result.available is False
    assert result.contract["code"] == "verification_unavailable"
    assert result.contract["required"] is False


def test_host_verification_executor_uses_exact_argv_and_cwd(
    monkeypatch,
    tmp_path,
):
    executable = tmp_path / "python.exe"
    executable.write_bytes(b"runtime")
    (tmp_path / "main.py").write_text("value = 1\n", encoding="utf-8")
    captured = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    monkeypatch.setattr(
        "ide_interaction.agent_handoff_v2.verification.subprocess.run",
        fake_run,
    )
    monkeypatch.setattr(
        "runtime.dependencies.RuntimeDependencyService.python_command_for_component",
        lambda self, component_id: [str(executable)],
    )
    result = HostVerificationExecutor(
        workspace=tmp_path,
        settings_manager=object(),
    ).execute(
        task_target={"primary_file": "main.py"},
        verification=[
            {
                "kind": "command",
                "purpose": "python_syntax_compile",
                "argv": [
                    str(executable.resolve()),
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    PYTHON_SYNTAX_CHECK_SCRIPT,
                    "main.py",
                ],
                "cwd": "workspace://",
                "timeout_seconds": 60,
                "required": True,
            }
        ],
    )

    assert captured["argv"][1:] == [
        "-I",
        "-S",
        "-B",
        "-c",
        PYTHON_SYNTAX_CHECK_SCRIPT,
        "main.py",
    ]
    assert captured["cwd"] == str(tmp_path.resolve())
    assert captured["shell"] is False
    assert result[0]["passed"] is True


def test_host_verification_executor_rejects_arbitrary_command(tmp_path):
    executable = tmp_path / "tool.exe"
    executable.write_bytes(b"tool")

    with pytest.raises(InvalidContractError):
        HostVerificationExecutor(workspace=tmp_path).execute(
            task_target={"primary_file": "main.py"},
            verification=[
                {
                    "kind": "command",
                    "purpose": "python_syntax_compile",
                    "argv": [str(executable), "-c", "unsafe", "main.py"],
                    "cwd": "workspace://",
                    "timeout_seconds": 60,
                    "required": True,
                }
            ],
        )
