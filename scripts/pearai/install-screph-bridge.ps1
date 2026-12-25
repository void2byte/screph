param(
    [string]$SourceRoot = ""
)

function Resolve-SourceDir {
    if ($SourceRoot) {
        if (-not (Test-Path -LiteralPath $SourceRoot -PathType Container)) {
            throw "Extension source directory does not exist: $SourceRoot"
        }
        return (Resolve-Path -LiteralPath $SourceRoot).Path
    }
    $root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
    $candidate = Join-Path $root "ide_interaction\pearai\screph_bridge_extension"
    if (Test-Path $candidate) {
        return (Resolve-Path $candidate).Path
    }
    return $null
}

$sourceDir = Resolve-SourceDir
if (-not $sourceDir) { exit 1 }

$manifestPath = Join-Path $sourceDir "package.json"
if (-not (Test-Path $manifestPath)) { exit 1 }

$manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
$name = [string]$manifest.name
$publisher = [string]$manifest.publisher
$version = [string]$manifest.version
if ([string]::IsNullOrWhiteSpace($name) -or [string]::IsNullOrWhiteSpace($publisher) -or [string]::IsNullOrWhiteSpace($version)) { exit 1 }

$builtEntry = Join-Path $sourceDir "out\extension.js"
if (-not (Test-Path $builtEntry)) { exit 1 }

$extensionsDir = Join-Path $HOME ".pearai\extensions"
$targetDir = Join-Path $extensionsDir "$publisher.$name-$version"

if (Test-Path $targetDir) { exit 0 }

New-Item -ItemType Directory -Path $extensionsDir -Force | Out-Null
Copy-Item -Path $sourceDir -Destination $targetDir -Recurse -Force
