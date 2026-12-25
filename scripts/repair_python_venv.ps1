$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$targetPython = Join-Path $repoRoot ".python\python.exe"
$venvRoot = Join-Path $repoRoot ".venv"
$venvPython = Join-Path $venvRoot "Scripts\python.exe"

if (-not (Test-Path -LiteralPath $targetPython)) {
    throw "Local base Python not found: $targetPython"
}

if (Test-Path -LiteralPath $venvRoot) {
    Write-Host "Removing existing .venv at $venvRoot"
    Remove-Item -LiteralPath $venvRoot -Recurse -Force
}

Write-Host "Creating .venv from local Python at $targetPython"
& $targetPython -m venv $venvRoot

if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "Failed to recreate .venv Python at $venvPython"
}

Write-Host ".venv restored at $venvRoot"
