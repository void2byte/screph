"""Compile real driver report logic; no driver install or desktop input."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _compile(tmp_path: Path) -> Path:
    source = ROOT / "tests/native_input_vhf_reports.c"
    output = tmp_path / ("vhf_reports.exe" if os.name == "nt" else "vhf_reports")
    compiler = shutil.which("cl")
    if os.name == "nt" and compiler is None:
        vswhere = Path(os.environ.get("ProgramFiles(x86)", "")) / (
            "Microsoft Visual Studio/Installer/vswhere.exe"
        )
        if vswhere.is_file():
            found = subprocess.run(
                [str(vswhere), "-latest", "-products", "*", "-requires",
                 "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-find",
                 r"VC\Tools\MSVC\*\bin\Hostx64\x64\cl.exe"],
                capture_output=True, text=True, check=True,
            ).stdout.strip().splitlines()
            compiler = found[-1] if found else None
    if compiler:
        # vcvars supplies the Windows SDK/UCRT include and library paths.
        vcvars = Path(compiler).parents[6] / "Auxiliary/Build/vcvars64.bat"
        assert vcvars.is_file(), f"MSVC environment setup was not found: {vcvars}"
        # Only the fixed environment setup runs under cmd. Pass paths to cl as argv.
        setup = subprocess.run(
            [str(Path(os.environ["SystemRoot"]) / "System32/cmd.exe"), "/d", "/u", "/c",
             "call vcvars64.bat >nul && set"],
            cwd=vcvars.parent, stdout=subprocess.PIPE, encoding="utf-16-le", check=True,
        )
        env = dict(line.split("=", 1) for line in setup.stdout.splitlines()
                   if "=" in line and not line.startswith("="))
        result = subprocess.run(
            [compiler, "/nologo", "/W4", "/WX", "/TC", f"/Fe:{output}",
             f"/Fo:{tmp_path / 'vhf_reports.obj'}", str(source)],
            cwd=tmp_path, env=env, capture_output=True, text=True,
        )
    else:
        compiler = shutil.which("cc")
        if not compiler:
            pytest.skip("A C compiler is required for native VHF report checks")
        result = subprocess.run(
            [compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", str(source),
             "-o", str(output)], cwd=tmp_path, capture_output=True, text=True,
        )
    assert result.returncode == 0, result.stdout + result.stderr
    return output


def test_production_reports_and_hid_descriptor(tmp_path: Path) -> None:
    executable = _compile(tmp_path)
    result = subprocess.run([str(executable)], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "VHF report/state host checks passed" in result.stdout
    descriptor = bytes.fromhex(result.stdout.splitlines()[0])
    # Independent HID short-item walk: verify report lengths, relative axes,
    # collection balance and horizontal wheel usage in the production bytes.
    position = depth = report_id = report_size = report_count = 0
    inputs: dict[int, int] = {}
    pages: set[int] = set()
    relative_inputs = 0
    while position < len(descriptor):
        prefix = descriptor[position]
        assert prefix != 0xFE, "Unexpected HID long item"
        size = (0, 1, 2, 4)[prefix & 3]
        data = descriptor[position + 1:position + 1 + size]
        assert len(data) == size
        value = int.from_bytes(data, "little")
        tag = prefix & 0xFC
        if tag == 0x84:
            report_id = value
        elif tag == 0x74:
            report_size = value
        elif tag == 0x94:
            report_count = value
        elif tag == 0x04:
            pages.add(value)
        elif tag == 0xA0:
            depth += 1
        elif tag == 0xC0:
            depth -= 1
            assert depth >= 0
        elif tag == 0x80:
            inputs[report_id] = inputs.get(report_id, 0) + report_size * report_count
            if value & 4:
                relative_inputs += 1
        position += size + 1
    assert depth == 0
    assert inputs == {1: 64, 2: 56}  # report ID is a separate leading byte
    assert pages == {1, 7, 9, 12}
    assert relative_inputs == 3  # X/Y, wheel, AC Pan
    assert bytes.fromhex("050c0a3802") in descriptor
