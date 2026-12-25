"""Contract checks for the Linux/macOS source setup boundary."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
import pytest


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "screph_portable_source", ROOT / "scripts" / "portable_source.py"
)
assert SPEC and SPEC.loader
portable = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = portable
SPEC.loader.exec_module(portable)


def test_windows_requirements_are_platform_guarded_in_both_install_paths() -> None:
    windows = [
        Requirement(line)
        for line in (ROOT / "requirements" / "windows.txt").read_text("utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    assert windows
    for requirement in windows:
        assert requirement.marker is not None
        assert requirement.marker.evaluate({"sys_platform": "win32"})
        assert not requirement.marker.evaluate({"sys_platform": "linux"})
        assert not requirement.marker.evaluate({"sys_platform": "darwin"})

    root_requirements = (ROOT / "requirements.txt").read_text("utf-8")
    assert "-r requirements/windows.txt" in root_requirements
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    assert "requirements/windows.txt" in metadata["tool"]["setuptools"]["dynamic"]["dependencies"]["file"]
    codegen = (ROOT / "requirements" / "private_codegen.txt").read_text("utf-8")
    pywinpty = next(Requirement(line) for line in codegen.splitlines() if line.startswith("pywinpty"))
    assert pywinpty.marker is not None
    assert pywinpty.marker.evaluate({"sys_platform": "win32"})
    assert not pywinpty.marker.evaluate({"sys_platform": "linux"})
    assert not pywinpty.marker.evaluate({"sys_platform": "darwin"})


def test_portable_profile_excludes_ml_and_windows_native_stacks() -> None:
    lines = (ROOT / "requirements" / "portable.txt").read_text("utf-8").splitlines()
    includes = [line.strip() for line in lines if line.strip().startswith("-r ")]
    assert includes == ["-r base.txt"]
    names = {
        Requirement(line).name.lower()
        for line in lines
        if line.strip() and not line.lstrip().startswith(("#", "-r "))
    }
    assert {"opencv-python", "mss", "psutil"} <= names
    assert names.isdisjoint({"pywin32", "comtypes", "dxcam", "windows-capture", "torch", "ultralytics", "hidapi"})


def test_full_linux_dependencies_are_selected_in_pip_and_project_metadata() -> None:
    requirements = [Requirement(line) for line in (ROOT / "requirements/linux.txt").read_text("utf-8").splitlines()
                    if line.strip() and not line.startswith("#")]
    assert {requirement.name for requirement in requirements} == {"mss", "psutil", "hidapi"}
    for requirement in requirements:
        assert requirement.marker.evaluate({"sys_platform": "linux"})
        assert not requirement.marker.evaluate({"sys_platform": "win32"})
        assert not requirement.marker.evaluate({"sys_platform": "darwin"})
    assert "-r requirements/linux.txt" in (ROOT / "requirements.txt").read_text("utf-8")
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    assert "requirements/linux.txt" in metadata["tool"]["setuptools"]["dynamic"]["dependencies"]["file"]


def test_plan_uses_native_venv_layout_and_source_requirements(tmp_path: Path) -> None:
    for target in ("linux", "macos"):
        plan = portable.source_plan(target, venv=tmp_path / target)
        assert plan["target"] == target
        assert plan["native_bundle"] is False
        create, tools, packages, preflight, start = plan["commands"]
        assert create[:3] == ["python3.12", "-m", "venv"]
        python = (tmp_path / target / "bin" / "python").as_posix()
        assert tools[-1] == "requirements/locks/packaging_tools.lock.txt"
        assert packages[-1] == "requirements/locks/portable.lock.txt"
        for command in (tools, packages):
            assert command[:4] == [python, "-m", "pip", "install"]
            assert {"--require-hashes", "--no-deps", "--only-binary", "--no-build-isolation"} <= set(command)
        assert preflight[-1] == "preflight"
        assert start == [python, "main.py", "--mode", "prod"]
        assert plan["check_copy"] == [python, "-m", "runtime.program_changes", "check"]


def test_setup_installs_both_lists_and_stops_at_a_refused_package(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(portable, "check_host", lambda: "linux")
    started: list[str] = []

    def run(command, **options):
        started.append(command[-1])
        assert options["check"] and options["cwd"] == ROOT
        if command[-1] == refused:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(portable.subprocess, "run", run)
    lists = ["requirements/locks/packaging_tools.lock.txt", "requirements/locks/portable.lock.txt"]
    venv = tmp_path / "venv"
    refused = ""
    assert portable.main(["setup", "--venv", str(venv)]) == 0
    assert started == [venv.as_posix(), *lists]
    started.clear()
    refused = lists[0]
    assert portable.main(["setup", "--venv", str(venv)]) != 0
    assert started == [venv.as_posix(), lists[0]]


def test_a_mac_with_an_intel_processor_is_refused_with_the_reason(monkeypatch) -> None:
    monkeypatch.setattr(portable.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(portable.sys, "version_info", (3, 12, 10))
    monkeypatch.setattr(portable.platform, "machine", lambda: "arm64")
    assert portable.check_host() == "macos"
    monkeypatch.setattr(portable.platform, "machine", lambda: "x86_64")
    with pytest.raises(ValueError, match="Intel"):
        portable.check_host()


def test_setup_dry_run_never_creates_environment(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.setattr(portable, "check_host", lambda: "linux")
    monkeypatch.setattr(portable.subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("executed")))
    venv = tmp_path / "venv"
    assert portable.main(["setup", "--venv", str(venv), "--dry-run"]) == 0
    assert not venv.exists()
    assert json.loads(capsys.readouterr().out)["venv"] == venv.as_posix()


def test_setup_refuses_existing_nonvenv_and_wrong_python(tmp_path: Path) -> None:
    portable.validate_venv_target(tmp_path / "new-venv")
    for unsafe in (ROOT, ROOT.parent):
        try:
            portable.validate_venv_target(unsafe)
        except ValueError as exc:
            assert "repository root or its parent" in str(exc)
        else:
            raise AssertionError(f"accepted unsafe venv path: {unsafe}")

    existing = tmp_path / "existing"
    existing.mkdir()
    try:
        portable.validate_venv_target(existing)
    except ValueError as exc:
        assert "not a Linux/macOS virtual environment" in str(exc)
    else:
        raise AssertionError("accepted an unrelated directory")

    (existing / "pyvenv.cfg").write_text("version = 3.11.9\n", encoding="utf-8")
    interpreter = existing / "bin" / "python"
    interpreter.parent.mkdir()
    interpreter.touch()
    try:
        portable.validate_venv_target(existing)
    except ValueError as exc:
        assert "does not use Python 3.12" in str(exc)
    else:
        raise AssertionError("accepted a Python 3.11 environment")


def test_isolated_script_preflight_finds_checkout_modules(tmp_path: Path) -> None:
    code = (
        "import platform,runpy,sys; from pathlib import Path; "
        "root=Path.cwd().resolve(); "
        "sys.path=[p for p in sys.path if Path(p).resolve()!=root]; "
        "assert str(root) not in sys.path; "
        "platform.system=lambda:'Linux'; "
        "sys.argv=['scripts/portable_source.py','preflight']; "
        "runpy.run_path('scripts/portable_source.py',run_name='__main__')"
    )
    completed = subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=ROOT, text=True, capture_output=True,
        timeout=60, env={**os.environ, "SCREPH_CONFIG_DIR": str(tmp_path / "runtime")},
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert '"ok": true' in completed.stdout


def test_preflight_reports_failed_imports(monkeypatch) -> None:
    monkeypatch.setattr(portable, "check_host", lambda: "macos")
    monkeypatch.setattr(portable, "PROBE_MODULES", ("working", "missing"))

    def import_module(name: str) -> None:
        if name == "missing":
            raise ImportError("missing optional library")

    monkeypatch.setattr(portable.importlib, "import_module", import_module)
    result = portable.preflight()
    assert result["ok"] is False
    assert "missing optional library" in result["failures"]["missing"]
    assert "working" not in result["failures"]
