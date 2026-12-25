import os
import subprocess
import venv
from pathlib import Path

import pytest


def _ps_quote(value: Path) -> str:
    return str(value).replace("'", "''")


def test_bootstrap_pins_python():
    setup_script = Path("scripts/setup_project.ps1").read_text(encoding="utf-8")

    assert '$pythonVersion = "3.12.10"' in setup_script
    assert "Install-WingetPackage $pythonPackageId $pythonVersion" in setup_script
    assert "sys.version_info.micro" in setup_script


@pytest.mark.build_tooling
def test_bootstrap_pins_verified_qt_ifw_411_online_installer():
    setup_script = Path("scripts/setup_build_tools.ps1").read_text(encoding="utf-8")

    assert '$qtIfwVersion = "4.11.0"' in setup_script
    assert '$qtIfwPackageId = "qt.tools.ifw.411"' in setup_script
    assert "download.qt.io/archive/online_installers/4.11/" in setup_script
    assert "58051784L" in setup_script
    assert "AE919BC9B224B8CCDADA69EC787A9F69330001F227F3FCBFB4A11A4ADB3786F6" in setup_script
    assert '$qtIfwOnlineInstallerPublisher = "The QT Company Oy"' in setup_script
    assert "Get-AuthenticodeSignature" in setup_script
    assert "QT_INSTALLER_JWT_TOKEN" in setup_script
    assert "--online-only" in setup_script
    assert "--hybrid" not in setup_script


@pytest.mark.build_tooling
def test_ifw_resolver_rejects_stale_requested_version(tmp_path):
    stale_bin = tmp_path / "QtIFW-4.8.1" / "bin"
    stale_bin.mkdir(parents=True)
    (stale_bin / "binarycreator.exe").touch()
    (stale_bin / "repogen.exe").touch()

    common_script = Path("scripts/build_common.ps1").resolve()
    command = (
        f". '{_ps_quote(common_script)}'; "
        "try { "
        "Resolve-QtInstallerFrameworkBin "
        "-RequiredTools @('binarycreator.exe', 'repogen.exe') "
        f"-RequestedBin '{_ps_quote(stale_bin)}' | Out-Null; "
        "throw 'stale IFW was accepted' "
        "} catch { "
        "if ($_.Exception.Message -eq 'stale IFW was accepted') { throw }; "
        "if ($_.Exception.Message -notmatch '4.11 or newer') { throw } "
        "}; exit 0"
    )
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            command,
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr


def test_dry_run_works_before_python_is_installed(tmp_path):
    setup_script = Path("scripts/setup_project.ps1").resolve()
    command = (
        "$ErrorActionPreference = 'Stop'; "
        f"$ast = [Management.Automation.Language.Parser]::ParseFile('{_ps_quote(setup_script)}', [ref]$null, [ref]$null); "
        "$ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $true) | "
        "Where-Object Name -in 'Write-Step', 'Ensure-LocalBuildPython' | "
        "ForEach-Object { Invoke-Expression $_.Extent.Text }; "
        "$DryRun = $true; $pythonVersion = '3.12.10'; "
        f"$localPythonRoot = '{_ps_quote(tmp_path / 'local')}'; $localPython = \"$localPythonRoot\\python.exe\"; "
        f"Ensure-LocalBuildPython '{_ps_quote(tmp_path / 'absent' / 'python.exe')}'"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    assert "Copy Python runtime" in completed.stdout
    assert not (tmp_path / "local").exists()


def _installed_by_setup(setup_script: Path, *, runtime_only: bool, build_tools: bool = False) -> list[str]:
    """Run the real functions of the script with a recorder instead of the installer."""
    command = (
        "$ErrorActionPreference = 'Stop'; "
        f"$ast = [Management.Automation.Language.Parser]::ParseFile('{_ps_quote(setup_script)}', [ref]$null, [ref]$null); "
        "$projectRoot = 'ROOT'; $venvPython = 'PYTHON'; "
        "$ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.AssignmentStatementAst] "
        "-and $_.Left.Extent.Text -in '$locksRoot', '$toolsLock', '$runtimeLock', '$gitLock', '$developmentLock' } | "
        "ForEach-Object { Invoke-Expression $_.Extent.Text }; "
        "$ast.FindAll({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] }, $true) | "
        "Where-Object Name -in 'Install-LockedPackages', 'Install-ProjectDependencies' | "
        "ForEach-Object { Invoke-Expression $_.Extent.Text }; "
        "function Write-Step([string]$Message) {}; "
        "function Install-BuildDependencies { 'BUILD TOOLS' }; "
        "function Invoke-Checked([string]$Command, [string[]]$Arguments) { \"$Command $($Arguments -join ' ')\" }; "
        f"$RuntimeOnly = ${str(runtime_only).lower()}; $withBuildTools = ${str(build_tools).lower()}; "
        "Install-ProjectDependencies"
    )
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.splitlines()


def test_setup_installs_only_locked_packages():
    setup_script = Path("scripts/setup_project.ps1").resolve()
    locked = "PYTHON -m pip install --require-hashes --no-deps --only-binary :all: --no-build-isolation -r ROOT\\requirements\\locks\\"
    # pip has no hash for a package from Git, the list names its commit; the last one is this copy itself.
    from_git = "PYTHON -m pip install --no-deps --no-build-isolation -r ROOT\\requirements\\locks\\windows_git.lock.txt"
    runtime = [f"{locked}packaging_tools.lock.txt", f"{locked}windows.lock.txt", from_git]
    development = [f"{locked}windows_development.lock.txt",
                   "PYTHON -m pip install --no-deps --no-build-isolation -e ROOT"]

    assert _installed_by_setup(setup_script, runtime_only=True) == runtime
    assert _installed_by_setup(setup_script, runtime_only=False) == [*runtime, *development]
    assert _installed_by_setup(setup_script, runtime_only=False, build_tools=True) == [
        *runtime, "BUILD TOOLS", *development]


def test_the_production_starter_uses_the_python_of_its_copy(tmp_path):
    folder = tmp_path / "copy"
    (folder / "scripts").mkdir(parents=True)
    starter = folder / "scripts" / "run_prod.bat"
    starter.write_bytes(Path("scripts/run_prod.bat").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    (folder / "main.py").write_text(
        "import os, sys\nprint(sys.executable, os.getcwd(), *sys.argv[1:])\nraise SystemExit(7)\n", encoding="utf-8")

    def start() -> subprocess.CompletedProcess:
        return subprocess.run(["cmd.exe", "/c", str(starter), "--extra"], cwd=tmp_path, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60, env={**os.environ, "PATH": ""})

    missing = start()
    assert missing.returncode == 1
    assert "setup.cmd" in missing.stdout

    venv.create(folder / ".venv", with_pip=False)
    started = start()
    assert started.returncode == 7, started.stdout + started.stderr
    assert str(folder / ".venv" / "Scripts" / "python.exe").casefold() in started.stdout.casefold()
    assert f"{folder} --mode prod --extra".casefold() in started.stdout.casefold()
