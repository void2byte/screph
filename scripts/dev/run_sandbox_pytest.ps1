Param(
    [switch]$InSandbox,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$SandboxTempRoot = Join-Path $ProjectRoot ".tmp\codex_sandbox_pytest"
$SandboxTemp = Join-Path $SandboxTempRoot "temp"
$SandboxBaseTempParent = Join-Path $SandboxTempRoot "b"
# Keep pytest's owned temp path short enough for legacy Win32/.NET APIs even
# when the machine-wide LongPathsEnabled policy is unavailable.
$RunId = "r$([guid]::NewGuid().ToString('N').Substring(0, 8))"
$SandboxBaseTemp = Join-Path $SandboxBaseTempParent $RunId
$SandboxCache = Join-Path $SandboxTempRoot "cache"
$SandboxPycache = Join-Path $SandboxTempRoot "pycache"
$SiteCustomizeDir = Join-Path $PSScriptRoot "sandbox_pytest_sitecustomize"

function Test-HasBasetempArg {
    Param([string[]]$ArgsToCheck)

    for ($i = 0; $i -lt $ArgsToCheck.Count; $i++) {
        $arg = $ArgsToCheck[$i]
        if ($arg -eq "--basetemp") {
            return $true
        }
        if ($arg -like "--basetemp=*") {
            return $true
        }
    }
    return $false
}

if (-not $InSandbox) {
    $codex = Get-Command codex -ErrorAction SilentlyContinue
    if (-not $codex -or -not $codex.Source) {
        throw "Codex CLI not found in PATH. Expected `codex sandbox windows --full-auto`."
    }

    $forwardArgs = @(
        "sandbox",
        "windows",
        "--full-auto",
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        $PSCommandPath,
        "-InSandbox"
    )
    $forwardArgs += $PytestArgs

    & $codex.Source @forwardArgs
    exit $LASTEXITCODE
}

Set-Location $ProjectRoot

if (-not (Test-Path -LiteralPath $PythonExe)) {
    throw "Project .venv Python not found: $PythonExe"
}

New-Item -ItemType Directory -Force -Path $SandboxTemp | Out-Null
New-Item -ItemType Directory -Force -Path $SandboxBaseTempParent | Out-Null
New-Item -ItemType Directory -Force -Path $SandboxBaseTemp | Out-Null
New-Item -ItemType Directory -Force -Path $SandboxCache | Out-Null
New-Item -ItemType Directory -Force -Path $SandboxPycache | Out-Null

$env:SCREPH_CODEX_SANDBOX_PYTEST = "1"
$env:TEMP = $SandboxTemp
$env:TMP = $SandboxTemp
$env:TMPDIR = $SandboxTemp
$env:PYTEST_DEBUG_TEMPROOT = $SandboxTemp
$env:PYTHONPYCACHEPREFIX = $SandboxPycache

if ($env:PYTHONPATH) {
    $env:PYTHONPATH = "$SiteCustomizeDir;$env:PYTHONPATH"
} else {
    $env:PYTHONPATH = $SiteCustomizeDir
}

$hasBasetempArg = Test-HasBasetempArg -ArgsToCheck $PytestArgs
if ($hasBasetempArg -and $env:SCREPH_ALLOW_PYTEST_BASETEMP_OVERRIDE -ne "1") {
    throw "Do not pass --basetemp to run_sandbox_pytest.ps1 under Codex. The wrapper owns pytest temp dirs. Set SCREPH_ALLOW_PYTEST_BASETEMP_OVERRIDE=1 only for an emergency."
}

$effectiveArgs = @("-o", "cache_dir=$SandboxCache", "--basetemp", $SandboxBaseTemp)
$effectiveArgs += $PytestArgs

& $PythonExe -m pytest @effectiveArgs
exit $LASTEXITCODE
