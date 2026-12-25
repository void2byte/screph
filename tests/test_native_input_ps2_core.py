"""Compile and exercise the actual PS/2 command/queue core without a kernel."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "screph_input/windows_native/native_driver"
HARNESS = ROOT / "tests/native_input_ps2"


def _compiler() -> tuple[str, dict[str, str]]:
    env = os.environ.copy()
    if os.name != "nt":
        compiler = shutil.which("cc") or shutil.which("clang")
        if not compiler:
            pytest.skip("Host C compiler is unavailable")
        return compiler, env
    program_files = Path(env.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
    vswhere = program_files / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.exists():
        pytest.skip("Visual Studio C toolchain is unavailable")
    result = subprocess.run(
        [str(vswhere), "-latest", "-products", "*", "-requires",
         "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
        capture_output=True, text=True, check=True,
    )
    if not result.stdout.strip():
        pytest.skip("Visual Studio C toolchain is unavailable")
    installation = Path(result.stdout.strip())
    tools = sorted((installation / "VC/Tools/MSVC").iterdir())[-1]
    sdk = program_files / "Windows Kits/10"
    versions = sorted(path for path in (sdk / "Include").iterdir() if (path / "ucrt").is_dir())
    if not versions:
        pytest.skip("Windows SDK/UCRT is unavailable")
    version = versions[-1].name
    binary = tools / "bin/Hostx64/x64"
    env["PATH"] = str(binary) + os.pathsep + env.get("PATH", "")
    env["INCLUDE"] = os.pathsep.join(map(str, [tools / "include", sdk / "Include" / version / "ucrt"]))
    env["LIB"] = os.pathsep.join(map(str, [tools / "lib/x64", sdk / "Lib" / version / "ucrt/x64", sdk / "Lib" / version / "um/x64"]))
    return str(binary / "cl.exe"), env


@pytest.mark.parametrize("keyboard", [0, 1], ids=["mouse", "keyboard"])
def test_ps2_production_core(tmp_path: Path, keyboard: int) -> None:
    compiler, env = _compiler()
    output = tmp_path / ("ps2_core.exe" if os.name == "nt" else "ps2_core")
    includes = [HARNESS, DRIVER, DRIVER / "ps2_filter"]
    if Path(compiler).name.lower() == "cl.exe":
        args = [compiler, "/nologo", "/W4", "/WX", "/std:c17",
                f"/DSCREPH_PS2_KEYBOARD={keyboard}", *(f"/I{path}" for path in includes),
                str(HARNESS / "ps2_core_harness.c"), f"/Fe:{output}", f"/Fo:{tmp_path / 'ps2.obj'}"]
    else:
        args = [compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                f"-DSCREPH_PS2_KEYBOARD={keyboard}", *(f"-I{path}" for path in includes),
                str(HARNESS / "ps2_core_harness.c"), "-o", str(output)]
    compiled = subprocess.run(args, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=60)
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    executed = subprocess.run([str(output)], cwd=tmp_path, env=env, text=True, capture_output=True, timeout=15)
    assert executed.returncode == 0, executed.stdout + executed.stderr
    assert "partial/wrap passed" in executed.stdout
