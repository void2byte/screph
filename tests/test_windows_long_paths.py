"""Windows prerequisite repair tests; never elevate or mutate the real registry."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from runtime.filesystem import windows

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows prerequisite")
HELPER = Path("runtime/filesystem/enable_long_paths.ps1").resolve()


def _run_ps(tmp_path, body):
    script = tmp_path / "setup test.ps1"
    script.write_text(body, encoding="utf-8-sig")
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(script)],
        capture_output=True, text=True, timeout=30,
    )


@pytest.mark.parametrize("value,kind,expected", [
    (1, 4, windows.LongPathsStatus.ENABLED),
    (0, 4, windows.LongPathsStatus.DISABLED),
    (1, 1, windows.LongPathsStatus.DISABLED),
])
def test_registry_read_requires_enabled_dword(monkeypatch, value, kind, expected):
    import winreg

    monkeypatch.setattr(winreg, "OpenKey", MagicMock())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda *_: (value, kind))
    assert windows.read_long_paths_status() is expected


@pytest.mark.parametrize("error,expected", [
    (FileNotFoundError(), windows.LongPathsStatus.DISABLED),
    (PermissionError(), windows.LongPathsStatus.UNAVAILABLE),
])
def test_registry_read_preserves_unknown_state(monkeypatch, error, expected):
    import winreg

    monkeypatch.setattr(winreg, "OpenKey", MagicMock(side_effect=error))
    assert windows.read_long_paths_status() is expected


def test_helper_resolves_source_and_packaged_resource_without_cwd_search(monkeypatch, tmp_path):
    from utils import app_paths

    program, args = windows.long_paths_enable_command()
    assert Path(program).is_absolute() and Path(program).name == "powershell.exe"
    assert Path(args[-1]) == HELPER
    install = tmp_path / "installed Screph"
    packaged = install / "runtime/filesystem/enable_long_paths.ps1"
    packaged.parent.mkdir(parents=True)
    packaged.write_text("# packaged helper", encoding="utf-8")
    monkeypatch.setattr(app_paths, "get_resource_root", lambda: install)
    assert windows.long_paths_enable_command()[1][-1] == str(packaged)
    packaged.unlink()
    with pytest.raises(FileNotFoundError):
        windows.long_paths_enable_command()


@pytest.mark.parametrize("enabled,dry_run", [(True, False), (False, True)])
def test_no_elevation_when_already_enabled_or_dry_run(tmp_path, enabled, dry_run):
    result = _run_ps(tmp_path, f"""
. '{str(HELPER).replace("'", "''")}'
function Get-ScrephLongPathsEnabled {{ return ${str(enabled).lower()} }}
function Start-Process {{ throw 'unexpected elevation' }}
Enable-ScrephLongPaths -DryRun:${str(dry_run).lower()} | ConvertTo-Json -Compress
""")
    assert result.returncode == 0, result.stderr
    status = json.loads(result.stdout)
    assert status["enabled"] is enabled and not status["changed"]


@pytest.mark.parametrize("outcome", ["success", "readback_failed", "process_failed", "timeout"])
def test_fixed_elevated_command_and_verified_result(tmp_path, outcome):
    result = _run_ps(tmp_path, rf"""
. '{str(HELPER).replace("'", "''")}'
$script:reads = 0
$script:disposed = $false
function Get-ScrephLongPathsEnabled {{
    $script:reads += 1
    return $script:reads -gt 1 -and '{outcome}' -eq 'success'
}}
function Start-Process {{
    param($FilePath, $ArgumentList, $Verb, $WindowStyle, [switch]$PassThru, $ErrorAction)
    if ($FilePath -ne (Join-Path ([Environment]::GetFolderPath('System')) 'reg.exe')) {{ throw 'wrong executable' }}
    if (($ArgumentList -join '|') -ne 'add|HKLM\SYSTEM\CurrentControlSet\Control\FileSystem|/v|LongPathsEnabled|/t|REG_DWORD|/d|1|/f') {{ throw 'wrong arguments' }}
    if ($Verb -ne 'RunAs' -or $WindowStyle -ne 'Hidden' -or -not $PassThru) {{ throw 'wrong launch mode' }}
    $process = [pscustomobject]@{{ ExitCode = $(if ('{outcome}' -eq 'process_failed') {{ 1 }} else {{ 0 }}) }}
    $process | Add-Member ScriptMethod WaitForExit {{ param($delay) return '{outcome}' -ne 'timeout' }}
    $process | Add-Member ScriptMethod Refresh {{ }}
    $process | Add-Member ScriptMethod Dispose {{ $script:disposed = $true }}
    return $process
}}
try {{ $result = Enable-ScrephLongPaths }}
catch {{ $result = @{{ error = $_.Exception.Message }} }}
if (-not $script:disposed) {{ throw 'process handle leaked' }}
$result | ConvertTo-Json -Compress
""")
    assert result.returncode == 0, result.stderr
    status = json.loads(result.stdout)
    if outcome == "success":
        assert status == {"enabled": True, "changed": True, "restart_required": True}
    else:
        assert status == {"error": {
            "readback_failed": "long_paths_readback_failed",
            "process_failed": "long_paths_helper_failed",
            "timeout": "long_paths_helper_timeout",
        }[outcome]}


@pytest.mark.parametrize("exception,expected", [
    ("[System.ComponentModel.Win32Exception]::new(1223)", "uac_cancelled"),
    ("[System.InvalidOperationException]::new('error')", "long_paths_enable_failed"),
])
def test_standalone_error_json_survives_strict_mode(tmp_path, exception, expected):
    result = _run_ps(tmp_path, f"""
$helper = '{str(HELPER).replace("'", "''")}'
. $helper
function Enable-ScrephLongPaths {{ throw {exception} }}
$ast = [System.Management.Automation.Language.Parser]::ParseFile($helper, [ref]$null, [ref]$null)
& ([scriptblock]::Create($ast.EndBlock.Statements[-1].Extent.Text))
exit $LASTEXITCODE
""")
    assert result.returncode == 1, result.stderr
    assert json.loads(result.stdout)["error"] == expected


SETUP = Path("scripts/setup_project.ps1").resolve()


def _run_setup_functions(tmp_path, body, *, project_root=SETUP.parents[1], dry_run=False):
    """Run ``body`` with the functions of the setup script, without the setup itself."""
    quoted = [str(path).replace("'", "''") for path in (SETUP, project_root)]
    return _run_ps(tmp_path, f"""
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{quoted[0]}', [ref]$null, [ref]$null)
foreach ($statement in $ast.EndBlock.Statements) {{
    if ($statement -is [System.Management.Automation.Language.FunctionDefinitionAst]) {{
        . ([scriptblock]::Create($statement.Extent.Text))
    }}
}}
$projectRoot = '{quoted[1]}'
$DryRun = ${str(dry_run).lower()}
$RuntimeOnly = $false
function Write-Step {{ }}
{body}
""")


def test_bootstrap_uses_shared_helper_before_dependency_setup(tmp_path):
    result = _run_setup_functions(tmp_path, """
function Invoke-Checked { param($Executable, $Arguments)
    @{ executable = $Executable; arguments = $Arguments } | ConvertTo-Json -Compress
}
Configure-WindowsLongPaths
""", dry_run=True)
    assert result.returncode == 0, result.stderr
    command = json.loads(result.stdout)
    assert Path(command["arguments"][-1]) == HELPER
    source = SETUP.read_text(encoding="utf-8").split("Screph post-clone bootstrap", 1)[1]
    assert source.index("Configure-WindowsLongPaths") < source.index("Ensure-GlobalTools")
    assert source.index("Configure-WindowsLongPaths") < source.index("Install-ProjectDependencies")


def test_bootstrap_continues_when_long_paths_are_declined(tmp_path):
    result = _run_setup_functions(tmp_path, """
function Invoke-Checked { throw 'declined' }
Configure-WindowsLongPaths 3>$null
'continued'
""")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "continued"


def test_bootstrap_skips_git_settings_in_an_unpacked_archive(tmp_path):
    copy = tmp_path / "unpacked"
    copy.mkdir()
    body = "function Invoke-Checked { 'git config' }\nConfigure-Repository 6>$null"
    assert _run_setup_functions(tmp_path, body, project_root=copy).stdout.strip() == ""
    (copy / ".git").mkdir()
    assert _run_setup_functions(tmp_path, body, project_root=copy).stdout.strip() == "git config"


def test_bootstrap_builds_a_missing_or_outdated_editor_and_survives_a_failure(tmp_path):
    editor = tmp_path / "unpacked/ide_interaction/codegen/editor_host"
    (editor / "monaco_frontend/src").mkdir(parents=True)
    (editor / "monaco_assets").mkdir()
    source, built = editor / "monaco_frontend/src/main.js", editor / "monaco_assets/index.html"
    source.write_text("")
    body = """
function Get-Application { @{ Source = 'npm.cmd' } }
function Invoke-Checked { param($Executable, $Arguments) $Arguments -join ' ' }
Build-ScrephCodeEditor
"""
    commands = ["ci --ignore-scripts --no-audit --no-fund", "run build"]

    def run(text=body):
        result = _run_setup_functions(tmp_path, text, project_root=tmp_path / "unpacked")
        assert result.returncode == 0, result.stderr
        return result.stdout.split("\n")[:-1]

    assert run() == commands
    built.write_text("")
    os.utime(source, (1_000, 1_000))
    assert run() == []
    os.utime(built, (500, 500))
    assert run() == commands
    failing = body.replace("$Arguments -join ' '", "throw 'no network'")
    assert run(failing.replace("Build-ScrephCodeEditor", "Build-ScrephCodeEditor 3>$null\n'continued'")) == ["continued"]
