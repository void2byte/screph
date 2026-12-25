[CmdletBinding()]
param(
    [switch]$RuntimeOnly,
    [switch]$Run,
    [switch]$DryRun,
    [switch]$SkipGlobalTools,
    [switch]$InstallOCR,
    [switch]$WithWebsite,
    [switch]$SkipVSCodeExtensions,
    [switch]$RecreateVenv,
    [string]$Python
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$localPythonRoot = Join-Path $projectRoot ".python"
$localPython = Join-Path $localPythonRoot "python.exe"
$venvRoot = Join-Path $projectRoot ".venv"
$venvPython = Join-Path $venvRoot "Scripts\python.exe"
# Exact versions with the SHA-256 of every file. See requirements\README.md.
$locksRoot = Join-Path $projectRoot "requirements\locks"
$toolsLock = Join-Path $locksRoot "packaging_tools.lock.txt"
$runtimeLock = Join-Path $locksRoot "windows.lock.txt"
$gitLock = Join-Path $locksRoot "windows_git.lock.txt"
$developmentLock = Join-Path $locksRoot "windows_development.lock.txt"
$pythonPackageId = "Python.Python.3.12"
$pythonVersion = "3.12.10"
$gitPackageId = "Git.Git"
$pwshPackageId = "Microsoft.PowerShell"
$sevenZipPackageId = "7zip.7zip"
$tesseractPackageId = "UB-Mannheim.TesseractOCR"
# The build tooling is not part of the open source copy; without this script only the
# source environment is prepared.
$buildToolsScript = Join-Path $PSScriptRoot "setup_build_tools.ps1"
$withBuildTools = -not $RuntimeOnly -and (Test-Path -LiteralPath $buildToolsScript -PathType Leaf)

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Invoke-Checked {
    param(
        [Parameter(Mandatory)] [string]$Executable,
        [Parameter(Mandatory)] [string[]]$Arguments
    )

    Write-Host ("> " + $Executable + " " + ($Arguments -join " ")) -ForegroundColor DarkGray
    if ($DryRun) { return }

    & $Executable @Arguments | Out-Host
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "Command failed with exit code ${exitCode}: $Executable"
    }
}

function Refresh-ProcessPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = (($machinePath, $userPath) | Where-Object { $_ }) -join ";"
}

function Get-Application([string]$Name) {
    return Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
}

function Install-WingetPackage(
    [string]$Id,
    [string]$Version = ""
) {
    $winget = Get-Application "winget.exe"
    if (-not $winget) {
        throw "winget is required to install '$Id'. Install App Installer and rerun setup."
    }

    Write-Step "Installing global tool: $Id"
    $arguments = @(
        "install", "--exact", "--id", $Id,
        "--accept-package-agreements", "--accept-source-agreements",
        "--disable-interactivity"
    )
    if (-not [string]::IsNullOrWhiteSpace($Version)) {
        $arguments += @("--version", $Version)
    }
    Invoke-Checked $winget.Source $arguments
    if (-not $DryRun) { Refresh-ProcessPath }
}

function Get-PythonVersion([string]$Executable) {
    $version = & $Executable -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"
    if ($LASTEXITCODE -ne 0) { return $null }
    return $version.Trim()
}

function Find-Python312 {
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($candidate in @(
        (Join-Path $env:LocalAppData "Programs\Python\Python312\python.exe"),
        (Join-Path $env:ProgramFiles "Python312\python.exe")
    )) {
        $candidates.Add($candidate)
    }

    $command = Get-Application "python.exe"
    if ($command -and $command.Source -notlike "*\Microsoft\WindowsApps\python.exe") {
        $candidates.Add($command.Source)
    }

    foreach ($candidate in $candidates | Select-Object -Unique) {
        if ((Test-Path -LiteralPath $candidate -PathType Leaf) -and
            (Get-PythonVersion $candidate) -eq $pythonVersion) {
            return [System.IO.Path]::GetFullPath($candidate)
        }
    }
    return $null
}

function Resolve-BasePython {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
            throw "Python executable not found: $Python"
        }
        $resolved = (Resolve-Path -LiteralPath $Python).Path
        if ((Get-PythonVersion $resolved) -ne $pythonVersion) {
            throw "Screph requires Python ${pythonVersion}: $resolved"
        }
        return $resolved
    }

    $found = Find-Python312
    if ($found) { return $found }
    if ($SkipGlobalTools) {
        throw "Global Python $pythonVersion is missing. Rerun without -SkipGlobalTools or pass -Python."
    }

    Install-WingetPackage $pythonPackageId $pythonVersion
    if ($DryRun) {
        return (Join-Path $env:LocalAppData "Programs\Python\Python312\python.exe")
    }

    $found = Find-Python312
    if (-not $found) {
        throw "Python $pythonVersion installation completed, but python.exe was not found. Open a new terminal and rerun setup."
    }
    return $found
}

function Ensure-GlobalTools {
    Write-Step "Checking global development tools"

    # Needed by a copy without Git history too: pip installs one package from a Git repository.
    if (-not (Get-Application "git.exe")) {
        if ($SkipGlobalTools) {
            throw "Git is missing. Rerun without -SkipGlobalTools."
        }
        Install-WingetPackage $gitPackageId
    }

    if (-not (Get-Application "pwsh.exe")) {
        if ($SkipGlobalTools) {
            throw "PowerShell 7 (pwsh) is missing. Rerun without -SkipGlobalTools."
        }
        Install-WingetPackage $pwshPackageId
    }

    $sevenZip = Get-Application "7z.exe"
    $knownSevenZip = Join-Path $env:ProgramFiles "7-Zip\7z.exe"
    if (-not $sevenZip -and -not (Test-Path -LiteralPath $knownSevenZip -PathType Leaf)) {
        if ($SkipGlobalTools) {
            throw "7-Zip is missing. Rerun without -SkipGlobalTools."
        }
        Install-WingetPackage $sevenZipPackageId
    }

    if ($withBuildTools) { Install-BuildTools }

    $tesseract = Get-Application "tesseract.exe"
    $knownTesseract = Join-Path $env:ProgramFiles "Tesseract-OCR\tesseract.exe"
    if (-not $tesseract -and -not (Test-Path -LiteralPath $knownTesseract -PathType Leaf)) {
        if ($InstallOCR -and -not $SkipGlobalTools) {
            Install-WingetPackage $tesseractPackageId
        }
        else {
            Write-Warning "Tesseract OCR is not installed. OCR features need a separate rerun with -InstallOCR (the installer may request elevation)."
        }
    }
}

function Configure-Repository {
    # An unpacked archive has no repository of its own; Git would look for one in the parent folders.
    if (-not (Test-Path -LiteralPath (Join-Path $projectRoot ".git"))) {
        Write-Host "Git repository settings: skipped (this copy has no .git)"
        return
    }
    Write-Step "Configuring repository for Windows development"
    Invoke-Checked "git.exe" @("config", "--local", "core.longpaths", "true")
}

function Configure-WindowsLongPaths {
    Write-Step "Enabling Windows long paths (Windows may request administrator approval)"
    $powershellExe = Join-Path ([Environment]::GetFolderPath('System')) 'WindowsPowerShell\v1.0\powershell.exe'
    $longPathsHelper = Join-Path $projectRoot 'runtime\filesystem\enable_long_paths.ps1'
    try {
        Invoke-Checked $powershellExe @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $longPathsHelper)
    }
    catch {
        # In a short folder every path fits the usual limit, so a refusal must not stop the setup.
        Write-Warning ("Windows long paths were not enabled: the request was declined or failed. Setup continues. " +
            "Keep Screph in a short folder such as C:\screph, otherwise files with long paths may fail to install or open. " +
            "To enable long paths later, rerun setup and approve the request.")
        return
    }
    if (-not $DryRun) {
        Write-Host "Restart applications and terminals that were open before Windows long paths were enabled." -ForegroundColor DarkGray
    }
}

function Initialize-Submodules {
    $hasSubmodules = Test-Path -LiteralPath (Join-Path $projectRoot ".gitmodules") -PathType Leaf
    if (-not $WithWebsite) {
        if ($hasSubmodules) {
            Write-Host "Optional WebSite/dev-server submodule: skipped (use -WithWebsite to install)"
        }
        return
    }
    if (-not $hasSubmodules) {
        throw "This copy has no WebSite submodule (.gitmodules is missing). Rerun without -WithWebsite."
    }

    Write-Step "Initializing Git submodules"
    Invoke-Checked "git.exe" @("submodule", "update", "--init", "--recursive")
    if (-not $DryRun) {
        $devServerScript = Join-Path $projectRoot "WebSite\local_dev\start_https.ps1"
        if (-not (Test-Path -LiteralPath $devServerScript -PathType Leaf)) {
            throw "WebSite submodule is incomplete; required dev-server script is missing: $devServerScript"
        }
    }
}

function Ensure-VirtualEnvironment([string]$BasePython) {
    if ($RecreateVenv -and (Test-Path -LiteralPath $venvRoot)) {
        Write-Step "Recreating .venv"
        if ($DryRun) {
            Write-Host "> Remove-Item $venvRoot -Recurse -Force" -ForegroundColor DarkGray
        }
        else {
            $resolvedVenv = [System.IO.Path]::GetFullPath($venvRoot)
            if (-not $resolvedVenv.StartsWith($projectRoot + [System.IO.Path]::DirectorySeparatorChar)) {
                throw "Refusing to remove venv outside the repository: $resolvedVenv"
            }
            Remove-Item -LiteralPath $resolvedVenv -Recurse -Force
        }
    }

    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        Write-Step "Creating project virtual environment"
        Invoke-Checked $BasePython @("-m", "venv", $venvRoot)
    }
    elseif ((Get-PythonVersion $venvPython) -ne $pythonVersion) {
        throw "Existing .venv does not use Python $pythonVersion. Rerun with -RecreateVenv."
    }
    else {
        Write-Step "Using existing Python $pythonVersion virtual environment"
    }
}

function Ensure-LocalBuildPython([string]$BasePython) {
    if (Test-Path -LiteralPath $localPython -PathType Leaf) {
        if ((Get-PythonVersion $localPython) -ne $pythonVersion) {
            throw "Existing .python does not use Python ${pythonVersion}: $localPython"
        }
        Write-Step "Using existing local Python $pythonVersion build runtime"
        return
    }

    $sourceRoot = Split-Path -Parent $BasePython
    # A dry run only names the place where Python would be installed.
    if (-not $DryRun -and -not (Test-Path -LiteralPath $sourceRoot -PathType Container)) {
        throw "Global Python installation root is unavailable: $sourceRoot"
    }

    Write-Step "Creating local Python $pythonVersion build runtime"
    Write-Host "> Copy Python runtime: $sourceRoot -> $localPythonRoot" -ForegroundColor DarkGray
    if ($DryRun) { return }

    New-Item -ItemType Directory -Path $localPythonRoot -Force | Out-Null
    foreach ($entry in Get-ChildItem -LiteralPath $sourceRoot -Force) {
        Copy-Item -LiteralPath $entry.FullName -Destination $localPythonRoot -Recurse -Force
    }
    if (-not (Test-Path -LiteralPath $localPython -PathType Leaf)) {
        throw "Local Python copy is incomplete: $localPython"
    }
    Invoke-Checked $localPython @(
        "-c",
        "import ensurepip, venv; print('local build Python: OK')"
    )
}

function Install-LockedPackages([string]$Lock) {
    # pip chooses nothing itself: it refuses a package that is not listed or has another hash.
    # Without isolation a listed source archive is built with the locked setuptools; otherwise
    # pip would download an unchecked one for the build.
    Invoke-Checked $venvPython @(
        "-m", "pip", "install", "--require-hashes", "--no-deps", "--only-binary", ":all:",
        "--no-build-isolation", "-r", $Lock
    )
}

function Install-ProjectDependencies {
    Write-Step "Installing Python packaging tools"
    Install-LockedPackages $toolsLock

    Write-Step "Installing Screph desktop dependencies"
    Install-LockedPackages $runtimeLock
    # pip has no hash for a package from Git; the full commit in this list takes its place.
    Invoke-Checked $venvPython @("-m", "pip", "install", "--no-deps", "--no-build-isolation", "-r", $gitLock)

    if (-not $RuntimeOnly) {
        # The private build tools are not locked, so the list after them has the last word.
        if ($withBuildTools) { Install-BuildDependencies }

        Write-Step "Installing development and Screph Code dependencies"
        Install-LockedPackages $developmentLock

        Write-Step "Installing Screph as an editable package"
        Invoke-Checked $venvPython @("-m", "pip", "install", "--no-deps", "--no-build-isolation", "-e", $projectRoot)
    }
}

function Build-ScrephCodeEditor {
    if ($RuntimeOnly) { return }
    $editorRoot = Join-Path $projectRoot "ide_interaction\codegen\editor_host"
    $frontend = Join-Path $editorRoot "monaco_frontend"
    $built = Get-Item -LiteralPath (Join-Path $editorRoot "monaco_assets\index.html") -ErrorAction SilentlyContinue
    if ($built) {
        # After an update the editor sources can be newer than the last build.
        $sources = @(Get-ChildItem -LiteralPath $frontend -File) + @(Get-ChildItem -LiteralPath (Join-Path $frontend "src") -File -Recurse)
        if (-not ($sources | Where-Object { $_.LastWriteTimeUtc -gt $built.LastWriteTimeUtc })) { return }
    }

    $npm = Get-Application "npm.cmd"
    if (-not $npm -or -not (Get-Application "node.exe")) {
        Write-Warning "The Screph Code editor is not built: Node.js 20.19+ or 22.12+ with npm was not found. The rest of Screph works without it; install Node.js and rerun setup to build the editor."
        return
    }

    Write-Step "Building the Screph Code editor"
    Push-Location $frontend
    try {
        Invoke-Checked $npm.Source @("ci", "--ignore-scripts", "--no-audit", "--no-fund")
        Invoke-Checked $npm.Source @("run", "build")
    }
    catch {
        Write-Warning "The Screph Code editor was not built: $($_.Exception.Message). The rest of Screph works without it. The build needs Node.js 20.19+ or 22.12+; rerun setup to try again."
    }
    finally {
        Pop-Location
    }
}

function Install-VSCodeExtensions {
    if ($SkipVSCodeExtensions) { return }
    $code = Get-Application "code.cmd"
    if (-not $code) {
        Write-Warning "VS Code CLI was not found. Workspace recommendations will offer the required extensions when the project is opened."
        return
    }

    Write-Step "Installing VS Code development extensions"
    foreach ($extension in @("ms-vscode.powershell", "ms-python.python", "ms-python.vscode-pylance")) {
        try { Invoke-Checked $code.Source @("--install-extension", $extension) }
        catch { Write-Warning "VS Code extension $extension was not installed: $($_.Exception.Message)" }
    }
}

function Test-ProjectEnvironment {
    Write-Step "Verifying the project environment"
    Invoke-Checked $venvPython @("-m", "pip", "check")
    Invoke-Checked $venvPython @(
        "-c",
        "import PySide6, cv2, numpy, torch, defusedxml; print('imports: OK')"
    )
    Invoke-Checked $venvPython @(
        "-c",
        "from screen_selector.cv.providers.registry import build_default_temporal_provider_registry; build_default_temporal_provider_registry(); print('temporal registry: OK')"
    )
    if (-not $RuntimeOnly) {
        Invoke-Checked $venvPython @(
            "-c",
            "import openhands, pytest, pytestqt, main; print('development imports: OK')"
        )
        if ($withBuildTools) { Test-BuildDependencies }
    }
}

if ($withBuildTools) { . $buildToolsScript }

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
    throw "The automated bootstrap currently supports Windows only."
}
if (-not (Test-Path -LiteralPath $runtimeLock -PathType Leaf)) {
    throw "Run this script from a complete copy of the Screph sources; requirements\locks is missing."
}

Push-Location $projectRoot
try {
    Write-Host "Screph post-clone bootstrap" -ForegroundColor Green
    Write-Host "Repository: $projectRoot"

    Configure-WindowsLongPaths
    Ensure-GlobalTools
    Configure-Repository
    Initialize-Submodules

    Write-Step "Resolving global Python $pythonVersion"
    $basePython = Resolve-BasePython
    Write-Host "Python: $basePython"

    Ensure-LocalBuildPython $basePython
    Ensure-VirtualEnvironment $basePython
    Install-ProjectDependencies
    Build-ScrephCodeEditor
    Install-VSCodeExtensions
    Test-ProjectEnvironment

    if ($DryRun) {
        Write-Host "`nDry run complete; no repository or environment changes were made." -ForegroundColor Green
    }
    else {
        $environmentName = if ($RuntimeOnly) { "runtime" } else { "development" }
        Write-Host "`nScreph $environmentName environment is ready." -ForegroundColor Green
        Write-Host "Open:  screph.code-workspace"
        Write-Host "Run:   .\.venv\Scripts\python.exe main.py"
        Write-Host "Shell: new VS Code terminals start in pwsh with .venv activated"
        if (-not (Get-Application "tesseract.exe") -and
            -not (Test-Path -LiteralPath (Join-Path $env:ProgramFiles "Tesseract-OCR\tesseract.exe"))) {
            Write-Host "OCR:   optional system dependency is not installed; rerun with -InstallOCR"
        }
    }

    if ($Run) {
        Write-Step "Starting Screph"
        Invoke-Checked $venvPython @((Join-Path $projectRoot "main.py"))
    }
}
finally {
    Pop-Location
}
