$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$basePython = Join-Path $repoRoot ".python\python.exe"
$venvPython = Join-Path $repoRoot ".venv\Scripts\python.exe"
$venvPip = Join-Path $repoRoot ".venv\Scripts\pip.exe"

if (-not (Test-Path -LiteralPath $basePython)) {
    throw "Local base Python not found: $basePython"
}
if (-not (Test-Path -LiteralPath $venvPython)) {
    throw "Project .venv Python not found: $venvPython"
}
if (-not (Test-Path -LiteralPath $venvPip)) {
    throw "Project .venv pip not found: $venvPip"
}

& $basePython --version
& $venvPython --version
& $venvPip --version
& $venvPython -c "import sys, PySide6, numpy, defusedxml; print(sys.executable); print(sys.version.split()[0]); print(PySide6.__version__); print(numpy.__version__); print(defusedxml.__file__)"
